from __future__ import annotations

import pathlib
from dataclasses import dataclass
from typing import Any

import yt_dlp


@dataclass(frozen=True)
class Track:
    title: str
    webpage_url: str
    duration: int | None
    extractor: str | None
    id: str | None


def _normalize_info(info: dict[str, Any]) -> Track:
    return Track(
        title=str(info.get("title") or "unknown"),
        webpage_url=str(info.get("webpage_url") or info.get("original_url") or ""),
        duration=int(info["duration"]) if info.get("duration") is not None else None,
        extractor=str(info["extractor"]) if info.get("extractor") is not None else None,
        id=str(info["id"]) if info.get("id") is not None else None,
    )


def resolve(query_or_url: str) -> Track:
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "default_search": "ytsearch",
        "skip_download": True,
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(query_or_url, download=False)
        if isinstance(info, dict) and info.get("entries"):
            entry = info["entries"][0]
            if not entry:
                raise RuntimeError("no_results")
            return _normalize_info(entry)
        if not isinstance(info, dict):
            raise RuntimeError("bad_info")
        return _normalize_info(info)


def search(query: str, *, limit: int = 5) -> list[Track]:
    if limit <= 0:
        return []
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "default_search": "ytsearch",
        "skip_download": True,
    }
    search_query = f"ytsearch{limit}:{query}"
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(search_query, download=False)
        if not isinstance(info, dict):
            raise RuntimeError("bad_info")
        entries = info.get("entries") or []
        tracks: list[Track] = []
        for entry in entries:
            if not entry:
                continue
            tracks.append(_normalize_info(entry))
        return tracks


def download(track: Track, dest_dir: str) -> pathlib.Path:
    directory = pathlib.Path(dest_dir)
    directory.mkdir(parents=True, exist_ok=True)

    outtmpl = str(directory / "%(id)s.%(ext)s")
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "outtmpl": outtmpl,
        "format": "bestaudio/best",
        "paths": {"home": str(directory)},
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(track.webpage_url, download=True)
        if not isinstance(info, dict):
            raise RuntimeError("download_failed")
        filename = ydl.prepare_filename(info)
        return pathlib.Path(filename)

