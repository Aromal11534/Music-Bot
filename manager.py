from __future__ import annotations

import argparse
import asyncio
import logging
import os
import pathlib
import signal
import sys
from dataclasses import dataclass
from typing import Any

from config import ManagerConfig, load_config
from logging_setup import configure_logging
from rpc import RpcServer

logger = logging.getLogger(__name__)


@dataclass
class BotProcess:
    name: str
    rpc_host: str
    rpc_port: int
    process: asyncio.subprocess.Process


class Manager:
    def __init__(self, cfg: ManagerConfig, config_path: str) -> None:
        self.cfg = cfg
        self.config_path = config_path
        self.bots: dict[str, BotProcess] = {}
        self._server: RpcServer | None = None
        self._stop_event = asyncio.Event()

    async def start(self) -> None:
        await self._spawn_all()
        await self._start_rpc()
        await self._wait_for_stop()

    async def stop(self) -> None:
        self._stop_event.set()
        await asyncio.gather(
            *(self._stop_bot(name) for name in list(self.bots.keys())), return_exceptions=True
        )

    async def _spawn_all(self) -> None:
        for bot in self.cfg.bots:
            await self._spawn_bot(bot.name)

    async def _spawn_bot(self, name: str) -> None:
        bot = next(b for b in self.cfg.bots if b.name == name)
        python = self.cfg.python_executable
        script_path = str(pathlib.Path(__file__).resolve().with_name("bot_process.py"))
        try:
            proc = await asyncio.create_subprocess_exec(
                python,
                script_path,
                "--name",
                bot.name,
                "--config",
                self.config_path,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(pathlib.Path(__file__).resolve().parent),
            )
        except FileNotFoundError:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                script_path,
                "--name",
                bot.name,
                "--config",
                self.config_path,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(pathlib.Path(__file__).resolve().parent),
            )
        self.bots[name] = BotProcess(name=name, rpc_host=bot.rpc_host, rpc_port=bot.rpc_port, process=proc)
        asyncio.create_task(self._pipe_logs(name, proc))
        logger.info("bot_spawned name=%s pid=%s", name, proc.pid)

    async def _stop_bot(self, name: str) -> None:
        bot = self.bots.get(name)
        if not bot:
            return
        proc = bot.process
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=10)
            except TimeoutError:
                proc.kill()
                await proc.wait()
        self.bots.pop(name, None)

    async def _restart_bot(self, name: str) -> None:
        await self._stop_bot(name)
        await self._spawn_bot(name)

    async def _pipe_logs(self, name: str, proc: asyncio.subprocess.Process) -> None:
        async def _read(stream: asyncio.StreamReader | None, prefix: str) -> None:
            if not stream:
                return
            while True:
                line = await stream.readline()
                if not line:
                    return
                text = line.decode("utf-8", errors="replace").rstrip()
                if text:
                    logger.info("%s %s", prefix, text)

        await asyncio.gather(
            _read(proc.stdout, f"[{name} stdout]"),
            _read(proc.stderr, f"[{name} stderr]"),
        )

    async def _start_rpc(self) -> None:
        async def list_bots(_: dict) -> list[dict[str, Any]]:
            result: list[dict[str, Any]] = []
            for name, bot in self.bots.items():
                result.append(
                    {
                        "name": name,
                        "pid": bot.process.pid,
                        "rpc_host": bot.rpc_host,
                        "rpc_port": bot.rpc_port,
                        "running": bot.process.returncode is None,
                    }
                )
            return result

        async def restart_bot(params: dict) -> dict:
            name = str(params["name"])
            if name not in self.bots:
                raise RuntimeError("bot_not_found")
            await self._restart_bot(name)
            return {"ok": True}

        async def stop_bot(params: dict) -> dict:
            name = str(params["name"])
            if name not in self.bots:
                raise RuntimeError("bot_not_found")
            await self._stop_bot(name)
            return {"ok": True}

        async def shutdown(_: dict) -> dict:
            await self.stop()
            return {"ok": True}

        self._server = RpcServer(
            host=self.cfg.host,
            port=self.cfg.port,
            handlers={
                "list_bots": list_bots,
                "restart_bot": restart_bot,
                "stop_bot": stop_bot,
                "shutdown": shutdown,
            },
        )
        server = await self._server.start()
        addr = ", ".join(str(s.getsockname()) for s in server.sockets or [])
        logger.info("manager_listening addr=%s", addr)

    async def _wait_for_stop(self) -> None:
        await self._stop_event.wait()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=os.environ.get("MUSICBOT_CONFIG", "config.toml"))
    parser.add_argument("--log-level", default=os.environ.get("LOG_LEVEL", "INFO"))
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    configure_logging(args.log_level)
    cfg = load_config(args.config, require_tokens=False)
    manager = Manager(cfg=cfg, config_path=args.config)

    async def _run() -> None:
        loop = asyncio.get_running_loop()
        stop_event = asyncio.Event()

        def _signal_handler() -> None:
            stop_event.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, _signal_handler)
            except NotImplementedError:
                pass

        run_task = asyncio.create_task(manager.start())
        await stop_event.wait()
        await manager.stop()
        run_task.cancel()

    asyncio.run(_run())


if __name__ == "__main__":
    main()
