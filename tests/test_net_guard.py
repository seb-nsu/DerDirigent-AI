"""Net guard: proxy that only lets the net targets of the envelope through (DI-41)."""

from __future__ import annotations

import socket
import socketserver
import threading

import pytest

from dirigent import net_guard


def test_allowed_only_named_targets():
    targets = ["api.anthropic.com", "*.example.org", "local:8443"]
    assert net_guard.allowed(targets, "api.anthropic.com", 443)
    assert net_guard.allowed(targets, "API.anthropic.com.", 443)
    assert net_guard.allowed(targets, "a.b.example.org", 443)
    assert net_guard.allowed(targets, "local", 8443)
    # Gegenproben
    assert not net_guard.allowed(targets, "api.anthropic.com", 80)
    assert not net_guard.allowed(targets, "example.org", 443)
    assert not net_guard.allowed(targets, "anthropic.com.evil.org", 443)
    assert not net_guard.allowed(targets, "local", 443)
    assert not net_guard.allowed([], "api.anthropic.com", 443)


class _Echo(socketserver.BaseRequestHandler):
    def handle(self):
        data = self.request.recv(1024)
        self.request.sendall(data)


@pytest.fixture
def server(tmp_path):
    echo = socketserver.TCPServer(("127.0.0.1", 0), _Echo)
    threading.Thread(target=echo.serve_forever, daemon=True).start()
    echo_port = echo.server_address[1]
    log = tmp_path / "rejected.jsonl"
    guard = net_guard.Guard(("127.0.0.1", 0), [f"127.0.0.1:{echo_port}"], str(log))
    threading.Thread(target=guard.serve_forever, daemon=True).start()
    yield guard.server_address[1], echo_port, log
    guard.shutdown()
    echo.shutdown()
    guard.server_close()
    echo.server_close()


def _request(port: int, line: str) -> tuple[str, socket.socket]:
    s = socket.create_connection(("127.0.0.1", port), timeout=10)
    s.sendall(line.encode() + b"\r\nHost: x\r\n\r\n")
    answer = b""
    while b"\r\n\r\n" not in answer:
        part = s.recv(1024)
        if not part:
            break
        answer += part
    return answer.decode("latin-1").split("\r\n")[0], s


def test_allowed_target_becomes_passed_through(server):
    port, echo_port, log = server
    status, s = _request(port, f"CONNECT 127.0.0.1:{echo_port} HTTP/1.1")
    assert " 200 " in status
    s.sendall(b"hallo")
    assert s.recv(1024) == b"hallo"
    s.close()
    assert net_guard.rejections(log) == []


def test_other_target_becomes_rejected_and_logged(server):
    port, echo_port, log = server
    status, s = _request(port, f"CONNECT 127.0.0.1:{echo_port + 1 if echo_port < 65535 else 1} HTTP/1.1")
    s.close()
    assert " 403 " in status
    status, s = _request(port, "GET http://example.org/ HTTP/1.1")
    s.close()
    assert " 405 " in status
    rejected = net_guard.rejections(log)
    assert [a["reason"] for a in rejected] == ["target not in net_targets", "only CONNECT allowed"]
    assert net_guard.rejections(log, 1)[0]["reason"] == "only CONNECT allowed"
    assert net_guard.lines(log) == 2
