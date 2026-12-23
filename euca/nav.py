"""Read-only ETS2 mobile map service. No input bridge or screen capture."""
import argparse
import ctypes as c
from ctypes import wintypes as wt
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import math
from pathlib import Path
import secrets
import socket
import struct
import threading
import time

import segno
from PySide6.QtNetwork import QNetworkInterface as Net

from .navindex import load_index
from .windows import api, kernel, game_windows, open_filemap, view_filemap, close_handle, unmap

ROOT = Path(__file__).resolve().parents[1]
PACKET = struct.Struct("<IIQ5f")
NAV2 = struct.Struct("<IIQ7fI" + "64s64s192s192s" * 2)
WINDOW = struct.Struct("<Q6I192Q")
NAV3_SIZE = NAV2.size + WINDOW.size
assert NAV3_SIZE == 2640
open_event = api(kernel, "OpenEventW", wt.HANDLE, wt.DWORD, wt.BOOL, wt.LPCWSTR)
signal_event = api(kernel, "SetEvent", wt.BOOL, wt.HANDLE)
ticks = c.windll.kernel32.GetTickCount64
ticks.restype = c.c_ulonglong


def _text(field):
    raw, end, padding = field.partition(b"\0")
    if not raw or not end or any(padding):
        return None
    try:
        value = raw.decode("utf8")
    except UnicodeDecodeError:
        return None
    return value if all(ord(ch) >= 32 and not 127 <= ord(ch) <= 159 for ch in value) else None


def _job(state, fields):
    # JobState in native/nav.cpp. Only the SDK's empty job configuration means no job.
    if state == 1:
        return False
    if state not in (2, 3, 4):
        return None
    names = ("cityId", "companyId", "city", "company",
             "sourceCityId", "sourceCompanyId", "sourceCity", "sourceCompany")
    job = dict(zip(names, map(_text, fields)))
    if not job["cityId"] and not job["city"]:
        return None
    job["loaded"] = None if state == 2 else state == 4
    return job


def _segment(raw, now, distance, index, pid, cached):
    """Resolve only this game's physical route window. Never substitute a path."""
    stamp, state, total, offset, count, cursor, reserved, *uids = WINDOW.unpack_from(raw, NAV2.size)
    if distance == 0:
        return {"state": "inactive"}
    if distance is None:
        return {"state": "unknown"}
    if not index:
        return {"state": "map"}
    if state == 0:
        return {"state": "unknown"}
    if not 0 <= now - stamp <= 500:
        return {"state": "stale"}
    if state == 1:
        return {"state": "unavailable"}
    if state == 2:
        return {"state": "inactive"}
    if (state != 3 or reserved or total > 1 << 20 or not 0 < count <= len(uids)
            or offset + count > total or cursor > count):
        return {"state": "unknown"}
    nodes = [index.get(uid) if uid else None for uid in uids[:count]]
    if not any(i is not None for i in nodes):
        return {"state": "map"}
    # Cursor and remaining time change during normal driving. Only replace the
    # cached block if its identity changes, including equal-length reroutes.
    key = struct.pack("<III", pid, total, offset) + struct.pack(f"<{count}Q", *uids[:count])
    revision = hashlib.blake2s(key, digest_size=16).hexdigest()
    part = dict(state="ok", revision=revision, offset=offset, total=total, cursor=cursor)
    if cached != revision:
        part["nodes"] = nodes
    return part


def decode(raw, seq, now, index=None, pid=0, cached=None):
    if len(raw) not in (PACKET.size, NAV2.size, NAV3_SIZE):
        return None
    first, valid, stamp, x, z, heading, speed, limit = PACKET.unpack_from(raw)
    if (first != seq or seq & 1 or not valid & 1 or not 0 <= now - stamp <= 500
            or not (abs(x) <= 10_000_000 and abs(z) <= 10_000_000 and 0 <= heading < 1)):
        return None
    route = None
    if len(raw) >= NAV2.size:
        distance, seconds, state, *fields = NAV2.unpack_from(raw)[8:]
        route = {
            "distance": distance if valid & 8 and 0 <= distance <= 100_000_000 else None,
            "seconds": seconds if valid & 16 and 0 <= seconds <= 31_536_000 else None,
            "job": _job(state, fields),
        }
        if len(raw) == NAV3_SIZE:
            route["gps"] = _segment(raw, now, route["distance"], index, pid, cached)
        else:
            route["legacy"] = True
    return [x, z, -heading * math.tau,
            round(abs(speed) * 3.6) if valid & 2 and abs(speed) <= 500 else None,
            round(limit * 3.6) if valid & 4 and 0 < limit <= 500 else None, route]


def _snapshot(handle, size, index, pid, cached, *, pose_only=False):
    try:
        ptr = view_filemap(handle, 4, 0, 0, size)
        if not ptr:
            return None
        try:
            # Windows x64: bracket the entire copy with aligned sequence reads.
            counter = c.c_uint32.from_address(ptr)
            for _ in range(3):
                before = counter.value
                if before & 1:
                    continue
                raw = c.string_at(ptr, size)
                if before == counter.value:
                    stamp = time.perf_counter()
                    now = ticks()
                    fix = decode(raw, before, now, index, pid, cached)
                    if fix is not None and pose_only:
                        age = now - PACKET.unpack_from(raw)[2]
                        return (*fix[:3], stamp - age * .001) if age < 120 else None
                    return fix
        finally:
            unmap(ptr)
    finally:
        close_handle(handle)
    return None


def sr_pose(target, frame_stamp):
    """Only the read-only SDK header of the captured instance. No GPS requests."""
    if not target.focused() or not 0 <= time.perf_counter() - frame_stamp < .12:
        return None
    for version in (3, 2, 1):
        handle = open_filemap(4, False, rf"Local\EUCarAssister.Nav{version}.{target.pid}")
        if handle:
            fix = _snapshot(handle, PACKET.size, None, target.pid, None, pose_only=True)
            return fix if fix and abs(fix[3] - frame_stamp) < .09 else None
        if c.get_last_error() != 2:
            break
    return None


def _trace(trace, pid):
    if not isinstance(trace, tuple) or len(trace) != 4:
        return None
    owner, stamp, points, source = trace
    now = time.perf_counter()
    if (type(owner) is not int or owner != pid
            or type(stamp) not in (int, float) or not now - .5 <= stamp <= now
            or source not in ("advisor", "cab")
            or not isinstance(points, list) or not 2 <= len(points) <= 64):
        return None
    path = []
    for point in points:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            return None
        x, y = point
        if (type(x) not in (int, float) or type(y) not in (int, float)
                or not (-100 <= x <= 100 and -100 <= y <= 0)):
            return None
        path.append([x, y])
    if not 2 <= len(path) <= 64 or path[0] != [0, 0]:
        return None
    return {"points": path, "source": source}


def _request_window(pid):
    handle = open_event(2, False, rf"Local\EUCarAssister.GpsRequest.{pid}")  # EVENT_MODIFY_STATE
    if handle:
        try:
            signal_event(handle)
        finally:
            close_handle(handle)


def position(target=None, trace=None, *, index=None, cached=None):
    games = game_windows()
    if len(games) != 1 or (target is not None and games[0] != target) or not games[0].focused():
        return None
    pid = games[0].pid
    for version, size in ((3, NAV3_SIZE), (2, NAV2.size), (1, PACKET.size)):
        handle = open_filemap(4, False, rf"Local\EUCarAssister.Nav{version}.{pid}")
        if handle:
            fix = _snapshot(handle, size, index, pid, cached)
            if fix is not None and version == 3:
                if index and fix[5]["distance"] and fix[5]["gps"]["state"] != "unavailable":
                    _request_window(pid)
                if fix[5]["gps"]["state"] in ("ok", "inactive"):
                    return fix
            if fix is not None and (fix[5] is None or fix[5]["distance"] != 0):
                found = _trace(trace, pid)
                if found:
                    if fix[5] is None:
                        fix[5] = {"job": None, "distance": None, "seconds": None, "legacy": True}
                    fix[5]["trace"] = found
            return fix
        if c.get_last_error() != 2:  # Only a missing mapping allows legacy fallback.
            break
    return None


class Handler(BaseHTTPRequestHandler):
    timeout = 5
    server_version = "EuroGo"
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
            fix = position(self.server.target, self.server.trace, index=self.server.index,
                           cached=self.headers.get("X-EuroGo-Segment"))
            route = (fix and fix[5]) or {}
            self.server.want_trace = bool(fix and route.get("distance") != 0 and (
                route.get("gps", {}).get("state") not in ("ok", "inactive")))
            body = json.dumps(fix, allow_nan=False).encode()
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
            if fix is not None:
                self.server.last_fix = time.perf_counter()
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
        self.trace = None  # Optional immutable handoff from this SR session's capture worker.
        self.want_trace = False
        self.last_fix = 0.0
        self.stopped = threading.Event()
        self.paired = threading.Event()
        self.slots = threading.BoundedSemaphore(12)
        self.assets = {}
        for filename, kind in (("nav.html", "text/html"), ("nav.css", "text/css"),
                               ("navlabels.js", "text/javascript"), ("navsync.js", "text/javascript"),
                               ("nav.js", "text/javascript")):
            path = "/" if filename == "nav.html" else "/" + filename
            self.assets[path] = (Path(__file__).with_name(filename).read_bytes(), kind + "; charset=utf-8")
        atlas = ROOT / ".cache/europe.json.gz"
        self.data = atlas.read_bytes()
        self.index = load_index(atlas, self.data)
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
