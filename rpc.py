from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)


JsonDict = dict[str, Any]
Handler = Callable[[JsonDict], Awaitable[Any]]


@dataclass(frozen=True)
class RpcServer:
    host: str
    port: int
    handlers: dict[str, Handler]

    async def start(self) -> asyncio.AbstractServer:
        return await asyncio.start_server(self._handle_client, self.host, self.port)

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        peer = writer.get_extra_info("peername")
        try:
            while not reader.at_eof():
                line = await reader.readline()
                if not line:
                    break
                try:
                    request = json.loads(line.decode("utf-8"))
                except Exception:
                    await self._write(writer, {"id": None, "result": None, "error": "bad_json"})
                    continue

                req_id = request.get("id")
                method = request.get("method")
                params = request.get("params") or {}
                handler = self.handlers.get(method)
                if not handler:
                    await self._write(
                        writer, {"id": req_id, "result": None, "error": f"unknown_method:{method}"}
                    )
                    continue

                try:
                    result = await handler(params)
                    await self._write(writer, {"id": req_id, "result": result, "error": None})
                except Exception as e:
                    logger.exception("rpc_error method=%s peer=%s", method, peer)
                    await self._write(writer, {"id": req_id, "result": None, "error": str(e)})
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    async def _write(self, writer: asyncio.StreamWriter, message: JsonDict) -> None:
        writer.write((json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8"))
        await writer.drain()


async def rpc_call(host: str, port: int, method: str, params: JsonDict | None = None) -> Any:
    reader, writer = await asyncio.open_connection(host, port)
    try:
        req_id = str(uuid.uuid4())
        request = {"id": req_id, "method": method, "params": params or {}}
        writer.write((json.dumps(request, separators=(",", ":")) + "\n").encode("utf-8"))
        await writer.drain()
        line = await reader.readline()
        if not line:
            raise RuntimeError("rpc_no_response")
        response = json.loads(line.decode("utf-8"))
        if response.get("id") != req_id:
            raise RuntimeError("rpc_mismatched_id")
        if response.get("error"):
            raise RuntimeError(str(response["error"]))
        return response.get("result")
    finally:
        writer.close()
        await writer.wait_closed()

