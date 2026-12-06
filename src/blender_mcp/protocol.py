"""Length-prefixed JSON over TCP protocol shared between MCP server and Blender add-on.

Frame format:
    [4-byte unsigned big-endian integer: payload length][UTF-8 JSON payload bytes]

This framing guarantees complete message delivery even for large payloads such as
base64-encoded viewport screenshots or large scene graphs.
"""

from __future__ import annotations

import json
import socket
import struct
from typing import Any

HEADER_FORMAT = "!I"
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)
MAX_MESSAGE_SIZE = 64 * 1024 * 1024  # 64 MB safety cap

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9876


class ProtocolError(Exception):
    """Raised when a framed TCP JSON message cannot be encoded or decoded."""


def encode_message(payload: dict[str, Any]) -> bytes:
    """Serialize a dictionary into a length-prefixed UTF-8 JSON frame."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    if len(body) > MAX_MESSAGE_SIZE:
        raise ProtocolError(
            f"Message size {len(body)} exceeds max allowed {MAX_MESSAGE_SIZE} bytes."
        )
    header = struct.pack(HEADER_FORMAT, len(body))
    return header + body


def recv_exact(sock: socket.socket, num_bytes: int) -> bytes:
    """Read exactly `num_bytes` from a socket or raise ProtocolError on EOF."""
    chunks: list[bytes] = []
    remaining = num_bytes
    while remaining > 0:
        chunk = sock.recv(min(remaining, 65536))
        if not chunk:
            raise ProtocolError("Connection closed before full message was received.")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def send_message(sock: socket.socket, payload: dict[str, Any]) -> None:
    """Send a framed JSON message over a connected TCP socket."""
    frame = encode_message(payload)
    sock.sendall(frame)


def receive_message(sock: socket.socket) -> dict[str, Any]:
    """Receive and decode a framed JSON message from a connected TCP socket."""
    header = recv_exact(sock, HEADER_SIZE)
    (length,) = struct.unpack(HEADER_FORMAT, header)
    if length == 0:
        raise ProtocolError("Received empty frame (length 0).")
    if length > MAX_MESSAGE_SIZE:
        raise ProtocolError(
            f"Incoming frame size {length} exceeds max allowed {MAX_MESSAGE_SIZE} bytes."
        )
    body = recv_exact(sock, length)
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError(f"Invalid JSON payload: {exc}") from exc
    if not isinstance(data, dict):
        raise ProtocolError("Expected JSON object at top level of message.")
    return data
