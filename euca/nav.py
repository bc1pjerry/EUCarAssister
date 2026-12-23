"""Read-only ETS2 mobile map service. No input bridge or screen capture."""
import argparse
import ctypes as c
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import math
from pathlib import Path
import secrets
import socket
import struct
import threading

import segno
from PySide6.QtNetwork import QNetworkInterface as Net

from .windows import game_windows, open_filemap, view_filemap, close_handle, unmap

ROOT = Path(__file__).resolve().parents[1]
PACKET = struct.Struct("<IIQ5f")
ticks = c.windll.kernel32.GetTickCount64
ticks.restype = c.c_ulonglong


def decode(raw, seq, now):
    first, valid, stamp, x, z, heading, speed, limit = PACKET.unpack(raw)
    if (first != seq or seq & 1 or not valid & 1 or not 0 <= now - stamp <= 500
            or not all(map(math.isfinite, (x, z, heading)))):
        return None
    return [x, z, -heading * math.tau,
            round(abs(speed) * 3.6) if valid & 2 and math.isfinite(speed) else None,
            round(limit * 3.6) if valid & 4 and math.isfinite(limit) and limit > 0 else None]


def position(target=None):
    games = game_windows()
    if len(games) != 1 or (target is not None and games[0] != target) or not games[0].focused():
        return None
    handle = open_filemap(4, False, rf"Local\EUCarAssister.Nav1.{games[0].pid}")
    if not handle:
        return None
    try:
        ptr = view_filemap(handle, 4, 0, 0, PACKET.size)
        if ptr:
            try:
                return decode(c.string_at(ptr, PACKET.size), c.c_uint.from_address(ptr).value, ticks())
            finally:
                unmap(ptr)
    finally:
        close_handle(handle)


class Handler(BaseHTTPRequestHandler):
    timeout = 5
    server_version = "EUCarAssister"
    sys_version = ""

    def handle(self):
        try:
            super().handle()
        except (ConnectionError, TimeoutError):
            pass

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.server.stopped.is_set() or self.headers.get("Host") != "%s:%s" % self.server.server_address:
            return self.send_error(403)
        if self.path in self.server.assets:
            body, kind = self.server.assets[self.path]
        elif not secrets.compare_digest(self.headers.get("Authorization", "").encode(),
                                         self.server.auth):
            return self.send_error(403)
        elif self.path == "/map":
            body, kind = self.server.data, "application/json"
        elif self.path == "/fix":
            body = json.dumps(position(self.server.target), allow_nan=False).encode()
            kind = "application/json"
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        if self.path == "/map":
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        if self.path == "/fix":
            self.server.paired.set()


def addresses():
    return list(dict.fromkeys(
        a.ip().toString() for i in Net.allInterfaces()
        if i.flags() & Net.IsRunning and i.type() in (Net.Wifi, Net.Ethernet)
        and not i.humanReadableName().startswith("vEthernet")
        for a in i.addressEntries() if a.ip().toIPv4Address() and a.ip().isPrivateUse()
    ))


class Navigation(ThreadingHTTPServer):
    """One private adapter and one game per SR session. No writes to the game."""
    allow_reuse_address = False
    timeout = .08

    def __init__(self, host, target=None, port=8765):
        if not any(ipaddress.ip_address(host) in ipaddress.ip_network(net)
                   for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.1/32")):
            raise ValueError("请选择本机局域网 IPv4")
        self.target = target
        self.stopped = threading.Event()
        self.paired = threading.Event()
        self.slots = threading.BoundedSemaphore(12)
        self.assets = {}
        for filename, kind in (("nav.html", "text/html"), ("nav.css", "text/css"),
                               ("nav.js", "text/javascript")):
            path = "/" if filename == "nav.html" else "/" + filename
            self.assets[path] = (Path(__file__).with_name(filename).read_bytes(), kind + "; charset=utf-8")
        self.data = (ROOT / ".cache/europe.json.gz").read_bytes()
        token = secrets.token_urlsafe(24)
        self.auth = ("Bearer " + token).encode()
        super().__init__((host, port), Handler)
        self.url = f"http://{host}:{self.server_port}/#{token}"
        self.thread = threading.Thread(target=self._listen, daemon=True)

    def server_bind(self):
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # No reverse DNS lookup on the SR UI thread.
        self.socket.bind(self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = self.server_address

    def verify_request(self, request, client_address):
        return not self.stopped.is_set() and ipaddress.ip_address(client_address[0]).is_private

    def process_request(self, request, client_address):
        # Don't let slow LAN clients create unbounded threads in the SR process.
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def _listen(self):
        while not self.stopped.is_set():
            self.handle_request()

    def stop(self):
        self.stopped.set()
        if self.thread.is_alive():
            self.thread.join()
        self.server_close()


def serve(host):
    with Navigation(host) as server:
        print("仅在可信 Wi-Fi 使用，手机扫码连接。Ctrl+C 停止共享。")
        segno.make(server.url, error="L").terminal(compact=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--host")
    args = cli.parse_args()
    host = args.host
    if not host:
        hosts = addresses()
        if len(hosts) == 1:
            host = hosts[0]
        else:
            print("本机候选地址", *hosts)
            host = input("输入与手机同网段的本机 IPv4 地址：").strip()
    serve(host)
