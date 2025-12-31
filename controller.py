from __future__ import annotations

import argparse
import asyncio
import os
from typing import Any

from config import load_config
from rpc import rpc_call


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default=os.environ.get("MUSICBOT_CONFIG", "config.toml"))
    return parser.parse_args()


async def _choose(items: list[dict[str, Any]], label: str) -> dict[str, Any] | None:
    if not items:
        return None
    while True:
        print(f"\n{label}:")
        for idx, item in enumerate(items, start=1):
            name = item.get("name") or item.get("title") or item.get("id")
            print(f"{idx}. {name}")
        raw = input("Select number (or empty to cancel): ").strip()
        if not raw:
            return None
        try:
            n = int(raw)
        except ValueError:
            continue
        if 1 <= n <= len(items):
            return items[n - 1]


async def _bot_session(manager_host: str, manager_port: int) -> None:
    bots = await rpc_call(manager_host, manager_port, "list_bots", {})
    bot = await _choose(bots, "Bots")
    if not bot:
        return

    bot_host = bot["rpc_host"]
    bot_port = int(bot["rpc_port"])
    guilds = await rpc_call(bot_host, bot_port, "list_guilds", {})
    guild = await _choose(guilds, "Guilds")
    if not guild:
        return
    guild_id = int(guild["id"])

    while True:
        print(
            "\nCommands: join, leave, play, playnow, search, pause, resume, skip, stop, queue, clear, remove, restartbot, back, quit"
        )
        cmd = input("> ").strip().lower()
        if cmd in ("quit", "q"):
            raise SystemExit(0)
        if cmd in ("back", "b"):
            return
        if cmd == "restartbot":
            await rpc_call(manager_host, manager_port, "restart_bot", {"name": bot["name"]})
            return
        if cmd == "join":
            channels = await rpc_call(
                bot_host, bot_port, "list_voice_channels", {"guild_id": guild_id}
            )
            channel = await _choose(channels, "Voice Channels")
            if not channel:
                continue
            await rpc_call(
                bot_host,
                bot_port,
                "join_voice",
                {"guild_id": guild_id, "channel_id": int(channel["id"])},
            )
            print("ok")
            continue
        if cmd == "leave":
            await rpc_call(bot_host, bot_port, "leave_voice", {"guild_id": guild_id})
            print("ok")
            continue
        if cmd in ("play", "playnow"):
            query = input("URL or search: ").strip()
            if not query:
                continue
            method = "enqueue" if cmd == "play" else "play_now"
            result = await rpc_call(bot_host, bot_port, method, {"guild_id": guild_id, "query": query})
            print(result)
            continue
        if cmd == "search":
            query = input("Search: ").strip()
            if not query:
                continue
            result = await rpc_call(bot_host, bot_port, "search", {"query": query, "limit": 5})
            items = list(result.get("items") or [])
            choice = await _choose(items, "Results")
            if not choice:
                continue
            action = input("Action (play/now/cancel): ").strip().lower()
            if action in ("play", "p"):
                await rpc_call(
                    bot_host, bot_port, "enqueue", {"guild_id": guild_id, "query": str(choice["url"])}
                )
                print("ok")
            elif action in ("now", "n"):
                await rpc_call(
                    bot_host, bot_port, "play_now", {"guild_id": guild_id, "query": str(choice["url"])}
                )
                print("ok")
            continue
        if cmd in ("pause", "resume", "skip", "stop"):
            await rpc_call(bot_host, bot_port, cmd, {"guild_id": guild_id})
            print("ok")
            continue
        if cmd == "queue":
            result = await rpc_call(bot_host, bot_port, "queue", {"guild_id": guild_id})
            print(result)
            continue
        if cmd == "clear":
            await rpc_call(bot_host, bot_port, "clear_queue", {"guild_id": guild_id})
            print("ok")
            continue
        if cmd == "remove":
            result = await rpc_call(bot_host, bot_port, "queue", {"guild_id": guild_id})
            items = list(result.get("items") or [])
            if not items:
                print("empty")
                continue
            while True:
                raw = input("Index to remove (1..n): ").strip()
                try:
                    idx = int(raw) - 1
                except ValueError:
                    continue
                if 0 <= idx < len(items):
                    break
            removed = await rpc_call(
                bot_host, bot_port, "remove_queue_at", {"guild_id": guild_id, "index": idx}
            )
            print(removed)
            continue


def main() -> None:
    args = _parse_args()
    cfg = load_config(args.config, require_tokens=False)
    asyncio.run(_bot_session(cfg.host, cfg.port))


if __name__ == "__main__":
    main()

