"""Unit tests for the framed TCP JSON protocol and BlenderSocketClient."""

from __future__ import annotations

import socket
import threading
from typing import Any

import pytest

from blender_mcp.client import (
    BlenderCommandError,
    BlenderConnectionError,
    BlenderSocketClient,
)
from blender_mcp.protocol import (
    ProtocolError,
    encode_message,
    receive_message,
    send_message,
)


def _start_mock_server(handler):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    port = srv.getsockname()[1]
    srv.listen(5)
    stop_event = threading.Event()

    def loop():
        srv.settimeout(0.2)
        while not stop_event.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(2.0)
                while not stop_event.is_set():
                    try:
                        req = receive_message(conn)
                    except (ProtocolError, OSError):
                        break
                    resp = handler(req)
                    if resp is None:
                        break
                    send_message(conn, resp)

    t = threading.Thread(target=loop, daemon=True)
    t.start()
    return srv, port, stop_event, t


def test_encode_and_socket_roundtrip_unicode_and_large_payload():
    left, right = socket.socketpair()
    try:
        payload: dict[str, Any] = {
            "type": "test",
            "vietnamese": "Xin chào Blender 5.3",
            "blob": "A" * (512 * 1024),
        }
        send_message(left, payload)
        decoded = receive_message(right)
        assert decoded == payload
    finally:
        left.close()
        right.close()


def test_receive_truncated_frame_raises():
    left, right = socket.socketpair()
    try:
        frame = encode_message({"hello": "world"})
        left.sendall(frame[:6])
        left.close()
        with pytest.raises(ProtocolError):
            receive_message(right)
    finally:
        right.close()


def test_client_success_and_error_responses():
    def handler(req: dict[str, Any]) -> dict[str, Any]:
        if req["type"] == "ping":
            return {"status": "success", "result": {"pong": True}}
        if req["type"] == "boom":
            return {
                "status": "error",
                "message": "Object not found",
                "traceback": "Traceback: line 1",
            }
        return {"status": "error", "message": "unknown"}

    srv, port, stop_event, thread = _start_mock_server(handler)
    client = BlenderSocketClient(host="127.0.0.1", port=port, timeout=3.0)
    try:
        assert client.send_command("ping") == {"pong": True}
        with pytest.raises(BlenderCommandError, match="Object not found"):
            client.send_command("boom")
    finally:
        client.close()
        stop_event.set()
        srv.close()
        thread.join(timeout=2.0)


def test_client_auto_reconnects_after_server_drops_connection():
    calls = {"count": 0}

    def handler(req: dict[str, Any]) -> dict[str, Any] | None:
        calls["count"] += 1
        if calls["count"] == 2:
            # Drop the connection on the 2nd request to force reconnect
            return None
        return {"status": "success", "result": {"call": calls["count"]}}

    srv, port, stop_event, thread = _start_mock_server(handler)
    client = BlenderSocketClient(host="127.0.0.1", port=port, timeout=3.0)
    try:
        assert client.send_command("ping") == {"call": 1}
        # 2nd attempt drops, client reconnects and gets call 3
        assert client.send_command("ping") == {"call": 3}
    finally:
        client.close()
        stop_event.set()
        srv.close()
        thread.join(timeout=2.0)


def test_client_connection_refused_has_helpful_message():
    # Pick an unused ephemeral port
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    unused_port = s.getsockname()[1]
    s.close()

    client = BlenderSocketClient(host="127.0.0.1", port=unused_port, timeout=1.0)
    with pytest.raises(BlenderConnectionError, match="Start Server"):
        client.send_command("ping")
