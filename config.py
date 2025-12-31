from __future__ import annotations

import os
import pathlib
import tomllib
from dataclasses import dataclass


@dataclass(frozen=True)
class BotConfig:
    name: str
    token_env: str
    token: str
    rpc_host: str
    rpc_port: int
    command_prefix: str


@dataclass(frozen=True)
class ManagerConfig:
    host: str
    port: int
    python_executable: str
    retention_minutes: int
    download_root: str
    bots: list[BotConfig]


def load_config(path: str | os.PathLike[str], *, require_tokens: bool = True) -> ManagerConfig:
    config_path = pathlib.Path(path)
    raw = tomllib.loads(config_path.read_text(encoding="utf-8"))

    manager_raw = raw.get("manager", {})
    host = str(manager_raw.get("host", "127.0.0.1"))
    port = int(manager_raw.get("port", 8765))
    python_executable = str(manager_raw.get("python_executable", "python3"))
    retention_minutes = int(manager_raw.get("retention_minutes", 15))
    download_root = str(manager_raw.get("download_root", "/tmp/musicbot"))

    bots: list[BotConfig] = []
    for bot_raw in raw.get("bots", []):
        name = str(bot_raw["name"])
        token_env = str(bot_raw["token_env"])
        token = os.environ.get(token_env, "")
        if require_tokens and not token:
            raise RuntimeError(f"Missing token env var: {token_env} (bot {name})")
        rpc_host = str(bot_raw.get("rpc_host", "127.0.0.1"))
        rpc_port = int(bot_raw["rpc_port"])
        command_prefix = str(bot_raw.get("command_prefix", "!"))
        bots.append(
            BotConfig(
                name=name,
                token_env=token_env,
                token=token,
                rpc_host=rpc_host,
                rpc_port=rpc_port,
                command_prefix=command_prefix,
            )
        )

    if not bots:
        raise RuntimeError("No bots configured")

    return ManagerConfig(
        host=host,
        port=port,
        python_executable=python_executable,
        retention_minutes=retention_minutes,
        download_root=download_root,
        bots=bots,
    )

