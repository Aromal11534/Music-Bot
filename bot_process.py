from __future__ import annotations

import argparse
import asyncio
import logging
import os
import pathlib
from functools import partial

import discord
from discord.ext import commands

from config import BotConfig, load_config
from logging_setup import configure_logging
from player import GuildPlayer
from rpc import RpcServer
from yt import Track, resolve, search

logger = logging.getLogger(__name__)


class MusicBot:
    def __init__(
        self, bot_cfg: BotConfig, token: str, download_root: str, retention_minutes: int
    ) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        intents.guilds = True
        intents.voice_states = True
        self.bot_cfg = bot_cfg
        self.token = token
        self.bot = commands.Bot(command_prefix=bot_cfg.command_prefix, intents=intents)
        self.download_root = download_root
        self.retention_minutes = retention_minutes
        self.players: dict[int, GuildPlayer] = {}
        self._rpc_server: RpcServer | None = None
        self._register_commands()

    def _player_for(self, guild_id: int) -> GuildPlayer:
        player = self.players.get(guild_id)
        if player:
            return player
        download_dir = str(pathlib.Path(self.download_root) / self.bot_cfg.name / str(guild_id))
        player = GuildPlayer(
            guild_id=guild_id, download_dir=download_dir, retention_minutes=self.retention_minutes
        )
        self.players[guild_id] = player
        return player

    def _register_commands(self) -> None:
        @self.bot.command(name="join")
        async def join(ctx: commands.Context) -> None:
            if not ctx.guild or not ctx.author:
                return
            if not isinstance(ctx.author, discord.Member):
                return
            channel = ctx.author.voice.channel if ctx.author.voice else None
            if not channel or not isinstance(channel, discord.VoiceChannel):
                await ctx.send("Join a voice channel first.")
                return
            player = self._player_for(ctx.guild.id)
            await player.join(channel)
            await ctx.send(f"Joined {channel.name}.")

        @self.bot.command(name="leave")
        async def leave(ctx: commands.Context) -> None:
            if not ctx.guild:
                return
            player = self._player_for(ctx.guild.id)
            await player.leave()
            await ctx.send("Left voice.")

        @self.bot.command(name="play")
        async def play(ctx: commands.Context, *, query: str) -> None:
            if not ctx.guild or not isinstance(ctx.author, discord.Member):
                return
            channel = ctx.author.voice.channel if ctx.author.voice else None
            if not channel or not isinstance(channel, discord.VoiceChannel):
                await ctx.send("Join a voice channel first.")
                return
            player = self._player_for(ctx.guild.id)
            await player.join(channel)
            track = await asyncio.get_running_loop().run_in_executor(None, resolve, query)
            await player.enqueue(track)
            await ctx.send(f"Queued: {track.title}")

        @self.bot.command(name="pause")
        async def pause(ctx: commands.Context) -> None:
            if not ctx.guild:
                return
            player = self._player_for(ctx.guild.id)
            await player.pause()
            await ctx.send("Paused.")

        @self.bot.command(name="resume")
        async def resume(ctx: commands.Context) -> None:
            if not ctx.guild:
                return
            player = self._player_for(ctx.guild.id)
            await player.resume()
            await ctx.send("Resumed.")

        @self.bot.command(name="skip")
        async def skip(ctx: commands.Context) -> None:
            if not ctx.guild:
                return
            player = self._player_for(ctx.guild.id)
            await player.skip()
            await ctx.send("Skipped.")

        @self.bot.command(name="stop")
        async def stop(ctx: commands.Context) -> None:
            if not ctx.guild:
                return
            player = self._player_for(ctx.guild.id)
            await player.stop_playback()
            await ctx.send("Stopped and cleared queue.")

        @self.bot.command(name="clear")
        async def clear(ctx: commands.Context) -> None:
            if not ctx.guild:
                return
            player = self._player_for(ctx.guild.id)
            await player.queue.clear()
            await ctx.send("Cleared queue.")

        @self.bot.command(name="remove")
        async def remove(ctx: commands.Context, index: int) -> None:
            if not ctx.guild:
                return
            player = self._player_for(ctx.guild.id)
            try:
                item = await player.queue.remove_at(index - 1)
            except Exception:
                await ctx.send("Bad index.")
                return
            await ctx.send(f"Removed: {item.track.title}")

        @self.bot.command(name="queue")
        async def queue(ctx: commands.Context) -> None:
            if not ctx.guild:
                return
            player = self._player_for(ctx.guild.id)
            items = await player.queue.snapshot()
            current = player.current.title if player.current else "nothing"
            if not items:
                await ctx.send(f"Now: {current}\nNext: (empty)")
                return
            lines = [f"Now: {current}", "Next:"]
            for i, item in enumerate(items[:10], start=1):
                lines.append(f"{i}. {item.track.title}")
            await ctx.send("\n".join(lines))

    async def start_rpc(self) -> None:
        async def status(_: dict) -> dict:
            return {
                "name": self.bot_cfg.name,
                "guild_count": len(self.bot.guilds),
            }

        async def list_guilds(_: dict) -> list[dict]:
            return [{"id": g.id, "name": g.name} for g in self.bot.guilds]

        async def list_voice_channels(params: dict) -> list[dict]:
            guild_id = int(params["guild_id"])
            guild = self.bot.get_guild(guild_id)
            if not guild:
                raise RuntimeError("guild_not_found")
            return [
                {"id": c.id, "name": c.name}
                for c in guild.voice_channels
                if isinstance(c, discord.VoiceChannel)
            ]

        async def join_voice(params: dict) -> dict:
            guild_id = int(params["guild_id"])
            channel_id = int(params["channel_id"])
            guild = self.bot.get_guild(guild_id)
            if not guild:
                raise RuntimeError("guild_not_found")
            channel = guild.get_channel(channel_id)
            if not isinstance(channel, discord.VoiceChannel):
                raise RuntimeError("channel_not_found")
            player = self._player_for(guild_id)
            await player.join(channel)
            return {"ok": True}

        async def leave_voice(params: dict) -> dict:
            guild_id = int(params["guild_id"])
            player = self._player_for(guild_id)
            await player.leave()
            return {"ok": True}

        async def enqueue(params: dict) -> dict:
            guild_id = int(params["guild_id"])
            query = str(params["query"])
            track: Track = await asyncio.get_running_loop().run_in_executor(None, resolve, query)
            player = self._player_for(guild_id)
            await player.enqueue(track)
            return {"title": track.title, "url": track.webpage_url}

        async def search_tracks(params: dict) -> dict:
            query = str(params["query"])
            limit = int(params.get("limit", 5))
            tracks = await asyncio.get_running_loop().run_in_executor(
                None, partial(search, query, limit=limit)
            )
            return {"items": [{"title": t.title, "url": t.webpage_url} for t in tracks]}

        async def play_now(params: dict) -> dict:
            guild_id = int(params["guild_id"])
            query = str(params["query"])
            track: Track = await asyncio.get_running_loop().run_in_executor(None, resolve, query)
            player = self._player_for(guild_id)
            await player.stop_playback()
            await player.enqueue(track)
            return {"title": track.title, "url": track.webpage_url}

        async def clear_queue(params: dict) -> dict:
            guild_id = int(params["guild_id"])
            player = self._player_for(guild_id)
            await player.queue.clear()
            return {"ok": True}

        async def remove_queue_at(params: dict) -> dict:
            guild_id = int(params["guild_id"])
            index = int(params["index"])
            player = self._player_for(guild_id)
            item = await player.queue.remove_at(index)
            return {"title": item.track.title, "url": item.track.webpage_url}

        async def pause_rpc(params: dict) -> dict:
            guild_id = int(params["guild_id"])
            await self._player_for(guild_id).pause()
            return {"ok": True}

        async def resume_rpc(params: dict) -> dict:
            guild_id = int(params["guild_id"])
            await self._player_for(guild_id).resume()
            return {"ok": True}

        async def skip_rpc(params: dict) -> dict:
            guild_id = int(params["guild_id"])
            await self._player_for(guild_id).skip()
            return {"ok": True}

        async def stop_rpc(params: dict) -> dict:
            guild_id = int(params["guild_id"])
            await self._player_for(guild_id).stop_playback()
            return {"ok": True}

        async def queue_rpc(params: dict) -> dict:
            guild_id = int(params["guild_id"])
            player = self._player_for(guild_id)
            items = await player.queue.snapshot()
            return {
                "current": player.current.title if player.current else None,
                "items": [{"title": i.track.title, "url": i.track.webpage_url} for i in items],
            }

        self._rpc_server = RpcServer(
            host=self.bot_cfg.rpc_host,
            port=self.bot_cfg.rpc_port,
            handlers={
                "status": status,
                "list_guilds": list_guilds,
                "list_voice_channels": list_voice_channels,
                "join_voice": join_voice,
                "leave_voice": leave_voice,
                "enqueue": enqueue,
                "search": search_tracks,
                "play_now": play_now,
                "clear_queue": clear_queue,
                "remove_queue_at": remove_queue_at,
                "pause": pause_rpc,
                "resume": resume_rpc,
                "skip": skip_rpc,
                "stop": stop_rpc,
                "queue": queue_rpc,
            },
        )
        server = await self._rpc_server.start()
        addr = ", ".join(str(s.getsockname()) for s in server.sockets or [])
        logger.info("rpc_listening bot=%s addr=%s", self.bot_cfg.name, addr)

    async def run(self) -> None:
        await self.start_rpc()
        await self.bot.start(self.token)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", required=True)
    parser.add_argument("--config", required=True)
    parser.add_argument("--log-level", default=os.environ.get("LOG_LEVEL", "INFO"))
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    configure_logging(args.log_level)
    cfg = load_config(args.config, require_tokens=False)
    bot_cfg = next((b for b in cfg.bots if b.name == args.name), None)
    if not bot_cfg:
        raise SystemExit(f"unknown bot: {args.name}")
    token = os.environ.get(bot_cfg.token_env, bot_cfg.token)
    if not token:
        raise SystemExit(f"missing token env var: {bot_cfg.token_env} (bot {bot_cfg.name})")
    bot = MusicBot(
        bot_cfg=bot_cfg,
        token=token,
        download_root=cfg.download_root,
        retention_minutes=cfg.retention_minutes,
    )
    asyncio.run(bot.run())


if __name__ == "__main__":
    main()

