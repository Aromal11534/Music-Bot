from __future__ import annotations

import asyncio
import logging
import os
import pathlib
import time
from collections import deque
from dataclasses import dataclass

import discord

from yt import Track, download

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class QueueItem:
    track: Track


class TrackQueue:
    def __init__(self) -> None:
        self._items: deque[QueueItem] = deque()
        self._event = asyncio.Event()
        self._lock = asyncio.Lock()

    async def put(self, item: QueueItem) -> None:
        async with self._lock:
            self._items.append(item)
            self._event.set()

    async def put_front(self, item: QueueItem) -> None:
        async with self._lock:
            self._items.appendleft(item)
            self._event.set()

    async def get(self) -> QueueItem:
        while True:
            async with self._lock:
                if self._items:
                    return self._items.popleft()
                self._event.clear()
            await self._event.wait()

    async def snapshot(self) -> list[QueueItem]:
        async with self._lock:
            return list(self._items)

    async def remove_at(self, index: int) -> QueueItem:
        async with self._lock:
            if index < 0 or index >= len(self._items):
                raise IndexError(index)
            items = list(self._items)
            item = items.pop(index)
            self._items = deque(items)
            if not self._items:
                self._event.clear()
            return item

    async def clear(self) -> None:
        async with self._lock:
            self._items.clear()
            self._event.clear()


class GuildPlayer:
    def __init__(self, guild_id: int, download_dir: str, retention_minutes: int) -> None:
        self.guild_id = guild_id
        self.download_dir = download_dir
        self.retention_minutes = retention_minutes
        self.queue = TrackQueue()
        self.voice: discord.VoiceClient | None = None
        self.current: Track | None = None
        self._play_task: asyncio.Task[None] | None = None
        self._cleanup_task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._voice_ready = asyncio.Event()

    def start(self) -> None:
        if not self._play_task:
            self._play_task = asyncio.create_task(self._run())
        if not self._cleanup_task:
            self._cleanup_task = asyncio.create_task(self._cleanup_loop())

    async def stop(self) -> None:
        self._stop_event.set()
        await self.queue.clear()
        if self.voice and self.voice.is_connected():
            try:
                await self.voice.disconnect(force=True)
            except Exception:
                pass
        if self._play_task:
            self._play_task.cancel()
        if self._cleanup_task:
            self._cleanup_task.cancel()

    async def join(self, channel: discord.VoiceChannel) -> None:
        if self.voice and self.voice.is_connected():
            if self.voice.channel and self.voice.channel.id == channel.id:
                return
            await self.voice.move_to(channel)
            self._voice_ready.set()
            return
        self.voice = await channel.connect()
        self._voice_ready.set()
        self.start()

    async def leave(self) -> None:
        if self.voice and self.voice.is_connected():
            await self.voice.disconnect(force=True)
        self.voice = None
        self._voice_ready.clear()

    async def enqueue(self, track: Track) -> None:
        await self.queue.put(QueueItem(track=track))

    async def pause(self) -> None:
        if self.voice and self.voice.is_playing():
            self.voice.pause()

    async def resume(self) -> None:
        if self.voice and self.voice.is_paused():
            self.voice.resume()

    async def skip(self) -> None:
        if self.voice and (self.voice.is_playing() or self.voice.is_paused()):
            self.voice.stop()

    async def stop_playback(self) -> None:
        await self.queue.clear()
        await self.skip()

    async def _run(self) -> None:
        while not self._stop_event.is_set():
            item = await self.queue.get()
            if self._stop_event.is_set():
                break
            if not self.voice or not self.voice.is_connected():
                await self.queue.put_front(item)
                await self._voice_ready.wait()
                continue
            await self._play_item(item)

    async def _play_item(self, item: QueueItem) -> None:
        self.current = item.track
        loop = asyncio.get_running_loop()
        file_path = await loop.run_in_executor(None, download, item.track, self.download_dir)

        done = asyncio.Event()

        def _after_playback(error: Exception | None) -> None:
            if error:
                logger.warning("playback_error guild=%s error=%s", self.guild_id, error)
            try:
                os.remove(file_path)
            except Exception:
                pass
            loop.call_soon_threadsafe(done.set)

        source = discord.FFmpegPCMAudio(str(file_path))
        self.voice.play(source, after=_after_playback)
        await done.wait()
        self.current = None

    async def _cleanup_loop(self) -> None:
        directory = pathlib.Path(self.download_dir)
        retention_seconds = self.retention_minutes * 60
        while True:
            await asyncio.sleep(30)
            now = time.time()
            try:
                for path in directory.glob("*"):
                    try:
                        if not path.is_file():
                            continue
                        age = now - path.stat().st_mtime
                        if age >= retention_seconds:
                            path.unlink(missing_ok=True)
                    except Exception:
                        continue
            except Exception:
                continue

