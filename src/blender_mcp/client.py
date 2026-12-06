"""TCP socket client for communicating with the Antigravity Blender Add-on."""

from __future__ import annotations

import os
import socket
import threading
from typing import Any

from blender_mcp.protocol import (
    DEFAULT_HOST,
    DEFAULT_PORT,
    ProtocolError,
    receive_message,
    send_message,
)


class BlenderConnectionError(RuntimeError):
    """Raised when the MCP server cannot reach the Blender Add-on."""


class BlenderCommandError(RuntimeError):
    """Raised when Blender returns an error for an executed command."""


class BlenderSocketClient:
    """Thread-safe TCP client with automatic reconnect for Blender Add-on."""

    def __init__(
        self,
        host: str | None = None,
        port: int | None = None,
        timeout: float | None = None,
    ) -> None:
        self.host = host or os.environ.get("BLENDER_HOST", DEFAULT_HOST)
        self.port = int(port or os.environ.get("BLENDER_PORT", str(DEFAULT_PORT)))
        self.timeout = float(timeout or os.environ.get("BLENDER_TIMEOUT", "60.0"))
        self._sock: socket.socket | None = None
        self._lock = threading.Lock()

    def _connect(self) -> socket.socket:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            sock.connect((self.host, self.port))
        except OSError as exc:
            sock.close()
            raise BlenderConnectionError(
                f"Cannot connect to Blender Add-on at {self.host}:{self.port}. "
                "Please open Blender, enable 'Antigravity Blender MCP', and click "
                "'Start Server' in View3D > N-Panel > Antigravity MCP."
            ) from exc
        self._sock = sock
        return sock

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def send_command(
        self, command_type: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Send a command to Blender and return the `result` payload."""
        request = {"type": command_type, "params": params or {}}

        with self._lock:
            last_error: Exception | None = None
            for attempt in range(2):
                try:
                    sock = self._sock if self._sock is not None else self._connect()
                    send_message(sock, request)
                    response = receive_message(sock)
                    break
                except (OSError, ProtocolError) as exc:
                    self.close()
                    last_error = exc
                    if attempt == 1:
                        raise BlenderConnectionError(
                            f"Lost connection to Blender at {self.host}:{self.port}: {exc}"
                        ) from exc
            else:
                raise BlenderConnectionError(f"Connection failed: {last_error}")

        status = response.get("status")
        if status == "error":
            msg = response.get("message", "Unknown Blender error")
            tb = response.get("traceback")
            if tb:
                raise BlenderCommandError(f"{msg}\n\nBlender traceback:\n{tb}")
            raise BlenderCommandError(msg)

        if status != "success":
            raise BlenderCommandError(f"Unexpected response from Blender: {response}")

        return response.get("result", {})
