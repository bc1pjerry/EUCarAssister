"""Public GitHub Releases client. No credentials, arbitrary asset URLs or install commands."""
from __future__ import annotations

from base64 import b64decode
import ctypes as c
from dataclasses import dataclass
import hashlib
from http.client import HTTPException
import json
from pathlib import Path
import re
import tempfile
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request

from .distribution import RUNTIME, digest
from .version import VERSION

REPO = "bc1pjerry/EUCarAssister"
RELEASES = f"https://github.com/{REPO}/releases"
ASSET = "EUCarAssister-win-x64.zip"
MANIFEST = "EUCarAssister-update.json"
# Windows BCRYPT_ECCPUBLIC_BLOB, ECDSA P-256 public verification key.
PUBLIC = b64decode("RUNTMSAAAAAWaxb09qoSj8pM3d35O5H1CDMguFs/8puWnaEZ+XeOkmth4lPuQAuqB2t9VCM3+yYiZQ9frZ9yOhKi+K71wXUv")
CACHE = RUNTIME / "updates"
MAX_PACKAGE = 512 << 20
MAX_MANIFEST = 32 << 10


class UpdateError(RuntimeError):
    """Messages here can safely be shown in the desktop UI."""


def number(v):
    if not isinstance(v, str) or not re.fullmatch(r"(?:0|[1-9]\d{0,5})(?:\.(?:0|[1-9]\d{0,5})){2}", v, re.ASCII):
        raise ValueError("invalid version")
    return tuple(map(int, v.split(".")))


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    size: int
    sha256: str
    signature: str

    @property
    def url(self):
        return f"{RELEASES}/tag/v{self.version}"

    def message(self):
        data = dict(repo=REPO, version=self.version, asset=ASSET, notes=self.notes,
                    size=self.size, sha256=self.sha256)
        return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf8")

    def validate(self):
        try:
            number(self.version)
            if (type(self.size) is not int or not 0 < self.size <= MAX_PACKAGE
                    or not isinstance(self.notes, str) or len(self.notes) > 4096
                    or not re.fullmatch("[a-f0-9]{64}", self.sha256)):
                raise ValueError
            signature = b64decode(self.signature, validate=True)
            if len(signature) != 64 or not _verify(self.message(), signature):
                raise ValueError
        except (TypeError, ValueError, OSError):
            raise UpdateError("版本清单或发布签名无效，已阻止更新。") from None


def _verify(message, signature):
    """Verify the two fixed-width signature components with the Windows CNG provider."""
    lib = c.WinDLL("bcrypt.dll", winmode=0x800)
    handle, ptr, size = c.c_void_p, c.POINTER(c.c_void_p), c.c_ulong
    lib.BCryptOpenAlgorithmProvider.argtypes = [ptr, c.c_wchar_p, c.c_wchar_p, size]
    lib.BCryptImportKeyPair.argtypes = [handle, handle, c.c_wchar_p, ptr, c.c_char_p, size, size]
    lib.BCryptVerifySignature.argtypes = [handle, handle, c.c_char_p, size, c.c_char_p, size, size]
    lib.BCryptDestroyKey.argtypes = [handle]
    lib.BCryptCloseAlgorithmProvider.argtypes = [handle, size]
    algorithm, key = handle(), handle()
    if lib.BCryptOpenAlgorithmProvider(c.byref(algorithm), "ECDSA_P256", None, 0):
        return False
    try:
        if lib.BCryptImportKeyPair(algorithm, None, "ECCPUBLICBLOB", c.byref(key), PUBLIC, len(PUBLIC), 0):
            return False
        try:
            h = hashlib.sha256(message).digest()
            return lib.BCryptVerifySignature(key, None, h, len(h), signature, len(signature), 0) == 0
        finally:
            lib.BCryptDestroyKey(key)
    finally:
        lib.BCryptCloseAlgorithmProvider(algorithm, 0)


def _trusted(url):
    parsed = urlsplit(url)
    return parsed.scheme == "https" and parsed.netloc in {
        "github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com",
        "github-releases.githubusercontent.com",
    }


class _Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _trusted(newurl):
            raise UpdateError("拒绝非 GitHub 的更新跳转。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url, timeout):
    request = Request(url, headers={"User-Agent": f"EUCarAssister/{VERSION}", "Cache-Control": "no-cache"})
    try:
        return build_opener(_Redirect()).open(request, timeout=timeout)
    except HTTPError as exc:
        exc.close()
        raise UpdateError(f"GitHub 发布文件暂不可用（HTTP {exc.code}）。") from None
    except (OSError, HTTPException, ValueError):
        raise UpdateError("无法连接 GitHub，请检查网络后重试。") from None


def parse(raw):
    try:
        if len(raw) > MAX_MANIFEST:
            raise ValueError
        release = Release(**json.loads(raw))
        release.validate()
        return release
    except (TypeError, ValueError, RecursionError):
        raise UpdateError("无法读取更新清单，请稍后重试。") from None


def check():
    try:
        with _open(f"{RELEASES}/latest/download/{MANIFEST}", 10) as stream:
            release = parse(stream.read(MAX_MANIFEST + 1))
    except (OSError, HTTPException):
        raise UpdateError("读取更新清单中断，请稍后重试。") from None
    return release if number(release.version) > number(VERSION) else None


def can_install():
    from .installer import PORTABLE, COMPLETE, RECEIPT
    return PORTABLE and COMPLETE.is_file() and RECEIPT.is_file()


def _target(release):
    release.validate()
    if number(release.version) <= number(VERSION):
        raise UpdateError("不能安装相同或更低版本。")
    if not can_install():
        raise UpdateError("请先启动 Windows 版欧卡助手并完成首次准备，再进行应用内更新。")
    path = CACHE / f"EUCarAssister-{release.version}-win-x64.zip"
    for item in (RUNTIME, CACHE, path):
        if item.is_symlink() or item.is_junction() or item.resolve() != item:
            raise UpdateError("不安全的更新缓存路径。")
    return path


def download(release, progress, cancelled):
    try:
        target = _target(release)
        if cancelled():
            raise InterruptedError
        if target.is_file() and target.stat().st_size == release.size and digest(target) == release.sha256:
            progress(release.size, release.size)
            return target
        CACHE.mkdir(exist_ok=True)
        url = f"{RELEASES}/download/v{release.version}/{ASSET}"
        with tempfile.TemporaryDirectory(dir=CACHE) as scratch:
            tmp = Path(scratch) / "download"
            h = hashlib.sha256()
            with _open(url, 15) as stream, tmp.open("xb") as out:
                while block := stream.read(128 << 10):
                    if cancelled():
                        raise InterruptedError
                    if out.tell() + len(block) > release.size:
                        raise UpdateError("更新包大小异常，已停止下载。")
                    out.write(block)
                    h.update(block)
                    progress(out.tell(), release.size)
                if out.tell() != release.size or h.hexdigest() != release.sha256:
                    raise UpdateError("更新包不完整或校验失败，已丢弃。")
            if cancelled():
                raise InterruptedError
            tmp.replace(target)
        return target
    except InterruptedError:
        raise
    except (OSError, HTTPException):
        raise UpdateError("下载更新失败，请检查网络、磁盘空间和写入权限。") from None


def install(release, path):
    from . import plugin, update_apply
    try:
        target = _target(release)
        if target != path or not target.is_file() or digest(target) != release.sha256:
            raise UpdateError("更新包已改变，请重新下载。")
        if plugin.running():
            raise UpdateError("请完全退出欧卡 2 后再安装。")
        update_apply.launch(target, release.sha256)
    except UpdateError:
        raise
    except Exception:
        raise UpdateError("更新程序无法启动，请检查目录权限和可用空间。") from None
