"""Authenticated, framed session over an established TLS stream (asyncio)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable

from netbridge.net.protocol import (
    KIND_DATA,
    FrameReader,
    Message,
    ProtocolError,
    decode_control,
    encode_data,
    encode_message,
)
from netbridge.security.guards import ReplayGuard

MessageHandler = Callable[["Session", Message], Awaitable[None]]
DataHandler = Callable[["Session", bytes], Awaitable[None]]


class SessionClosed(Exception):
    pass


class Session:
    def __init__(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer_fp: str, idle_timeout: float = 30.0
    ):
        self.reader, self.writer, self.peer_fp = reader, writer, peer_fp
        self.idle_timeout = idle_timeout
        self.peer_info: dict = {}
        self.version = 0
        self.rtt_ms: float | None = None
        self.on_rtt: Callable[[Session, float], None] | None = None
        self.last_rx = time.monotonic()
        self._frames = FrameReader()
        self._pending: list[tuple[int, bytes]] = []
        self._seq = 0
        self._replay = ReplayGuard()
        self._wlock = asyncio.Lock()
        self.closed = False

    async def send(self, type_: str, body: dict | None = None) -> None:
        if self.closed:
            raise SessionClosed("session closed")
        async with self._wlock:  # seq assignment and write must be atomic
            msg = Message(type_, body or {}, seq=self._seq)
            self._seq += 1
            self.writer.write(encode_message(msg))
            await self.writer.drain()

    async def send_data(self, chunk: bytes) -> None:
        if self.closed:
            raise SessionClosed("session closed")
        async with self._wlock:
            self.writer.write(encode_data(chunk))
            await self.writer.drain()

    async def recv(self, timeout: float | None = None) -> Message | bytes:
        """Next control Message (replay-checked) or raw data chunk."""
        timeout = self.idle_timeout if timeout is None else timeout
        while not self._pending:
            try:
                data = await asyncio.wait_for(self.reader.read(65536), timeout)
            except TimeoutError:
                raise SessionClosed("idle timeout") from None
            except (ConnectionError, OSError) as e:
                raise SessionClosed(str(e)) from e
            if not data:
                raise SessionClosed("peer closed connection")
            self.last_rx = time.monotonic()
            self._pending.extend(self._frames.feed(data))  # may raise ProtocolError
        kind, payload = self._pending.pop(0)
        if kind == KIND_DATA:
            return payload
        msg = decode_control(payload)
        self._replay.check(msg)
        return msg

    async def run(
        self, on_message: MessageHandler, on_data: DataHandler | None = None, heartbeat: float | None = 10.0
    ) -> str:
        """Read loop. Answers ping/pong itself. Returns the close reason."""
        hb = asyncio.create_task(self._heartbeat(heartbeat)) if heartbeat else None
        try:
            while True:
                item = await self.recv()
                if isinstance(item, bytes):
                    if on_data:
                        await on_data(self, item)
                    continue
                if item.type == "ping":
                    await self.send("pong", {"t": item.body.get("t")})
                elif item.type == "pong":
                    t = item.body.get("t")
                    if isinstance(t, int):
                        self.rtt_ms = (time.monotonic_ns() - t) / 1e6
                        if self.on_rtt is not None:
                            self.on_rtt(self, self.rtt_ms)
                else:
                    await on_message(self, item)
        except SessionClosed as e:
            return str(e)
        except ProtocolError as e:
            return f"protocol error: {e}"
        finally:
            if hb:
                hb.cancel()
            await self.close()

    async def send_ping(self) -> None:
        await self.send("ping", {"t": time.monotonic_ns()})

    async def _heartbeat(self, interval: float) -> None:
        try:
            while True:
                await asyncio.sleep(interval)
                await self.send("ping", {"t": time.monotonic_ns()})
        except (SessionClosed, ConnectionError, OSError, asyncio.CancelledError):
            return

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            self.writer.close()
            await self.writer.wait_closed()
        except Exception:
            pass
