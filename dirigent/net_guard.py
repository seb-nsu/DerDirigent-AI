"""Net guard: outgoing proxy that only lets through the net targets of the envelope (DI-41).

Isolated executors hang on an internal Docker network without a way
out. The only way out is this proxy, which runs in its own container
attached to both networks. It understands only ``CONNECT host:port`` (HTTPS) and lets
a target through only if it is in the list:

- ``api.anthropic.com`` allows this name on port 443,
- ``*.example.org`` allows all subdomains on port 443,
- ``host:8443`` allows exactly this port.

Every refusal is a JSON line in the log file; the Dirigent copies them
into the journal after every step. The file runs in the container with the Python
of the executor image and therefore needs only the standard library and no
other part of the Dirigent.

Start in the container::

    python3 /net_guard.py --targets api.anthropic.com,statsig.anthropic.com --log /log/rejected.jsonl
"""

from __future__ import annotations

import argparse
import json
import select
import socket
import socketserver
import threading
import time
from typing import Any

PORT = 3128
_BUFFER = 65536


def allowed(targets: list[str], host: str, port: int) -> bool:
    host = host.lower().rstrip(".")
    for target in targets:
        target = target.strip().lower()
        if not target:
            continue
        name, expected = target, 443
        if target.count(":") == 1 and target.rsplit(":", 1)[1].isdigit():
            name, target_port = target.rsplit(":", 1)
            expected = int(target_port)
        if port != expected:
            continue
        if name.startswith("*."):
            if host.endswith(name[1:]) and host != name[2:]:
                return True
        elif host == name:
            return True
    return False


class _Handling(socketserver.StreamRequestHandler):
    server: "Guard"

    def handle(self) -> None:
        try:
            line = self.rfile.readline(8192).decode("latin-1").strip()
            while True:  # skip header lines
                head = self.rfile.readline(8192)
                if head in (b"\r\n", b"\n", b""):
                    break
            parts = line.split()
            if len(parts) < 2 or parts[0].upper() != "CONNECT":
                self._reject("", 0, "only CONNECT allowed", 405)
                return
            host, _, port_text = parts[1].rpartition(":")
            port = int(port_text) if port_text.isdigit() else 0
            host = host.strip("[]")
            if not host or not allowed(self.server.targets, host, port):
                self._reject(host, port, "target not in net_targets", 403)
                return
            try:
                target = socket.create_connection((host, port), timeout=30)
            except OSError as error:
                self._reject(host, port, f"not reachable: {error}", 502, log=False)
                return
            self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            self.wfile.flush()
            self._forward(self.connection, target)
        except (OSError, ValueError):
            pass

    def _reject(self, host: str, port: int, reason: str, code: int, log: bool = True) -> None:
        if log:
            self.server.rejection(host, port, reason)
        text = {403: "Forbidden", 405: "Method Not Allowed", 502: "Bad Gateway"}.get(code, "Error")
        self.wfile.write(f"HTTP/1.1 {code} {text}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())

    @staticmethod
    def _forward(a: socket.socket, b: socket.socket) -> None:
        try:
            while True:
                ready, _, _ = select.select([a, b], [], [], 300)
                if not ready:
                    return
                for source in ready:
                    data = source.recv(_BUFFER)
                    if not data:
                        return
                    (b if source is a else a).sendall(data)
        finally:
            b.close()


class Guard(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], targets: list[str], log: str | None):
        super().__init__(address, _Handling)
        self.targets = [z for z in targets if z.strip()]
        self.log = log
        self._lock = threading.Lock()

    def rejection(self, host: str, port: int, reason: str) -> None:
        entry = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "target": f"{host}:{port}", "reason": reason}
        if not self.log:
            return
        with self._lock, open(self.log, "a", encoding="utf-8") as file:
            file.write(json.dumps(entry) + "\n")


def rejections(path: Any, from_line: int = 0) -> list[dict[str, Any]]:
    """Refused targets from a line of the log file on (for the Dirigent's journal)."""
    try:
        with open(path, encoding="utf-8") as file:
            lines = file.read().splitlines()
    except OSError:
        return []
    result = []
    for line in lines[from_line:]:
        try:
            result.append(json.loads(line))
        except ValueError:
            continue
    return result


def lines(path: Any) -> int:
    try:
        with open(path, encoding="utf-8") as file:
            return sum(1 for _ in file)
    except OSError:
        return 0


def main(argv: list[str] | None = None) -> int:
    parts = argparse.ArgumentParser(description="Outgoing proxy only for the net targets of the envelope")
    parts.add_argument("--targets", required=True, help="comma-separated: host, *.domain or host:port")
    parts.add_argument("--port", type=int, default=PORT)
    parts.add_argument("--log", default=None)
    a = parts.parse_args(argv)
    with Guard(("0.0.0.0", a.port), a.targets.split(","), a.log) as server:  # noqa: S104 - only in the internal network
        server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
