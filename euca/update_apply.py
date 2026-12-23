"""Windows player updater. Run from a verified, separate copy of embedded Python."""
from __future__ import annotations

import ctypes as c
from ctypes import wintypes as wt
from contextlib import contextmanager, suppress
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile

from . import distribution, installer, plugin
from .assets import NETWORKS, ROOT, ensure_models
from .distribution import RUNTIME, digest, install_packages
from .navindex import index_path, lane_path

UPDATES = RUNTIME / "updates"
APP = "EUCarAssister"
PYTHON = Path("payload/python/python.exe")
PYTHONW = PYTHON.with_name("pythonw.exe")
MANIFEST = Path("payload/checksums.json")
RECEIPT = Path(".runtime/install.json")
SITE = Path(".runtime/site")
ATLAS = Path(".cache/europe.json.gz")
FLAGS = ("-B", "-E", "-s")
JOB = re.compile(r"stage-[a-z0-9_]{8,32}")
LOCK = Path(os.environ["LOCALAPPDATA"]) / APP / "dashboard.lock"
MAINTENANCE = r"Local\EuroGo.Maintenance"
_scheduled = False


def _version(root):
    source = (root / "euca/version.py").read_text("utf-8-sig")
    match = re.search(r"""^VERSION\s*=\s*['"](\d+\.\d+\.\d+)['"]""", source, re.M)
    if not match:
        raise ValueError("无法核实更新版本")
    return tuple(map(int, match[1].split(".")))


def _member(name):
    parts = name.split("/")
    if any(not p or p.rstrip(" .") != p or ":" in p or "\\" in p or Path(p).is_reserved() for p in parts):
        raise ValueError("更新包路径不合法")
    if (len(parts) > 1 and parts[0] not in ("build", "payload", "euca", "native")) or parts[0].startswith("."):
        raise ValueError("更新包包含非程序文件")
    return Path(*parts)


def _index(root):
    installer.local(root / MANIFEST)
    hashes = json.loads((root / MANIFEST).read_bytes())
    files = {_member(name): value for name, value in hashes.items()}
    if len(files) != len(hashes) or MANIFEST in files or not {PYTHON, PYTHONW, Path("euca/update_apply.py")} <= files.keys():
        raise ValueError("发布包文件清单无效")
    files[MANIFEST] = digest(root / MANIFEST)
    for name, expected in files.items():
        installer.local(root / name)
        if digest(root / name) != expected:
            raise ValueError("程序文件已修改，请先修复或重新获取官方 Windows 版")
    return files


def _extract(archive, sha256, dest):
    # Hash the same open handle that will be read by ZipFile.
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != sha256:
            raise ValueError("更新包校验失败")
        stream.seek(0)
        with ZipFile(stream) as bundle:
            if len(bundle.infolist()) > 4096 or sum(m.file_size for m in bundle.infolist()) > 512 << 20:
                raise ValueError("更新包大小异常")
            for item in bundle.infolist():
                prefix, _, name = item.filename.partition("/")
                if prefix != APP or item.is_dir():
                    raise ValueError("更新包目录结构异常")
                target = dest / _member(name)
                target.parent.mkdir(parents=True, exist_ok=True)
                with bundle.open(item) as src, target.open("xb") as out:
                    shutil.copyfileobj(src, out)
    if _index(dest).keys() != {p.relative_to(dest) for p in dest.rglob("*") if p.is_file()}:
        raise ValueError("更新包中有清单外文件")


def _spawn(root, *args):
    return subprocess.Popen([root / PYTHONW, *FLAGS, "-m", *args], cwd=root,
                            creationflags=subprocess.CREATE_NO_WINDOW,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def launch(archive: Path, sha256: str):
    """Only called after verification by the release client. Caller closes after success."""
    global _scheduled
    if _scheduled:
        raise RuntimeError("请等待上一次更新完成")
    archive = Path(archive)
    if not installer.PORTABLE or not installer.COMPLETE.is_file() or not installer.RECEIPT.is_file():
        raise RuntimeError("请先启动 Windows 版欧卡助手并完成首次准备，再进行应用内更新。")
    if plugin.running():
        raise RuntimeError("请完全退出欧卡 2 后再更新")
    if archive.parent != UPDATES:
        raise ValueError("更新文件位置异常")
    for path in (RUNTIME, UPDATES, archive, ROOT / RECEIPT):
        installer.local(path)
    _index(ROOT)
    job = Path(tempfile.mkdtemp(prefix="stage-", dir=UPDATES))
    try:
        stage = job / APP
        _extract(archive, sha256, stage)
        if _version(stage) <= _version(ROOT):
            raise ValueError("更新版本必须高于当前版本")
        _spawn(stage, "euca.update_apply", "--apply", str(os.getpid()))
    except BaseException:
        shutil.rmtree(job, ignore_errors=True)
        raise
    _scheduled = True
    with suppress(OSError):
        archive.unlink(missing_ok=True)


def _wait(pid):
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel.OpenProcess.restype = wt.HANDLE
    kernel.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    handle = kernel.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE only
    if not handle:
        if c.get_last_error() == 87:  # PID already gone
            return
        raise RuntimeError("无法等待助手退出")
    try:
        if kernel.WaitForSingleObject(handle, 60000) != 0:
            raise RuntimeError("等待助手退出超时")
    finally:
        kernel.CloseHandle(handle)


def _smoke(root, site):
    check = ("import sys; sys.path.append(sys.argv[1]); import segno; "
             "from euca.gui import Window; from euca.windows import library; library()")
    subprocess.run([root / PYTHON, *FLAGS, "-c", check, site], cwd=root, check=True,
                   timeout=90, creationflags=subprocess.CREATE_NO_WINDOW)


def _dependencies(old, exe, record):
    """Prepare changed dependencies before touching the live application or its plugins."""
    RUNTIME.mkdir()
    for name in (SITE, SITE / "ready", Path("models")):
        installer.local(old / name)
    ready = old / SITE / "ready"
    replace_site = not ready.is_file() or ready.read_text() != digest(ROOT / "wheels.lock.json")
    if replace_site:
        install_packages()
    _smoke(ROOT, (ROOT if replace_site else old) / SITE)
    for name in NETWORKS:
        source = old / "models" / name
        installer.local(source)
        if source.is_file():
            (ROOT / "models").mkdir(exist_ok=True)
            shutil.copyfile(source, ROOT / "models" / name)
    ensure_models(download=True)
    if exe is None:
        return replace_site
    for name in (ATLAS, index_path(ATLAS), lane_path(ATLAS)):
        installer.local(old / name)
        if (old / name).is_file():
            (ROOT / name).parent.mkdir(exist_ok=True)
            shutil.copyfile(old / name, ROOT / name)
    # npm's workspace junctions are absolute. Keep its temporary tree shallow,
    # off the nested update path, and never move it over the live tools.
    with tempfile.TemporaryDirectory(dir=old / ".runtime") as temp:
        previous = distribution.RUNTIME, distribution.TOOLS
        try:
            distribution.RUNTIME = Path(temp)
            distribution.TOOLS = Path(temp) / "t"
            installer.rebuild(exe, record, False)
        finally:
            distribution.RUNTIME, distribution.TOOLS = previous
    return replace_site


def _publish(src, target, previous):
    """Atomic replacement also when the game resides on another volume."""
    target.parent.mkdir(exist_ok=True, parents=True)
    temp = None
    try:
        if src is not None:
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False, suffix=".tmp") as out:
                temp = Path(out.name)
                with src.open("rb") as stream:
                    shutil.copyfileobj(stream, out)
            if digest(temp) != digest(src):
                raise OSError("更新写入校验失败")
        installer.local(target)
        if previous is None:
            temp.rename(target)  # Windows refuses to overwrite a concurrent addition
        elif digest(target) != previous:
            raise RuntimeError("更新期间文件已被其他程序修改")
        elif src is None:
            target.unlink()
        else:
            temp.replace(target)
    finally:
        if temp:
            temp.unlink(missing_ok=True)


def _switch(old, changes, replace_site, restart):
    backup = ROOT.parent / "rollback"
    backup.mkdir()
    done = []
    old_site = old / SITE
    try:
        if replace_site:
            if old_site.exists():
                old_site.rename(backup / "site")
            (ROOT / SITE).rename(old_site)
        for target, src, previous in changes:
            installer.stopped()
            save = None
            if previous is not None:
                save = backup / str(len(done))
                shutil.copyfile(target, save)
            _publish(src, target, previous)
            done.append((target, save, digest(src) if src else None))
        _smoke(old, old_site)
        installer.stopped()
        restart(old)
    except BaseException:
        for target, save, current in reversed(done):
            if not target.is_relative_to(old) and plugin.running():
                raise RuntimeError("游戏重新启动，已保留恢复文件")
            _publish(save, target, current)
        if replace_site:
            if not (ROOT / SITE).exists():
                old_site.rename(ROOT / SITE)
            if (backup / "site").exists():
                (backup / "site").rename(old_site)
        shutil.rmtree(backup)
        raise
    shutil.rmtree(backup, ignore_errors=True)


@contextmanager
def _maintenance(wait=5000):
    """Share the launcher's session mutex through validation, swap and restart."""
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
    kernel.CreateMutexW.restype = wt.HANDLE
    kernel.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    kernel.WaitForSingleObject.restype = wt.DWORD
    kernel.ReleaseMutex.argtypes = kernel.CloseHandle.argtypes = [wt.HANDLE]
    handle = kernel.CreateMutexW(None, False, MAINTENANCE)
    if not handle:
        raise c.WinError(c.get_last_error())
    try:
        result = kernel.WaitForSingleObject(handle, wait)
        if result == 0xFFFFFFFF:
            raise c.WinError(c.get_last_error())
        if result not in (0, 0x80):  # WAIT_OBJECT_0 or WAIT_ABANDONED
            raise RuntimeError("欧卡助手正在启动或维护中，请稍后重试。")
        try:
            yield
        finally:
            kernel.ReleaseMutex(handle)
    finally:
        kernel.CloseHandle(handle)


@_maintenance()
def _apply(old, restart):
    installer.stopped()
    for path in (old, old / ".runtime", old / RECEIPT, old / ".runtime/setup.lock"):
        installer.local(path)
    # Windows may briefly retain a just-exited process image. Still refuse to
    # touch the installation while an independent navigation process uses it.
    for attempt in range(6):
        try:
            with (old / PYTHON).open("r+b"):
                break
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(.2)
    with (old / ".runtime/setup.lock").open("a+b") as handle:
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        before, after = _index(old), _index(ROOT)
        receipt = digest(old / RECEIPT)
        record = json.loads((old / RECEIPT).read_bytes())
        if record["format"] != installer.FORMAT or _version(ROOT) <= _version(old):
            raise RuntimeError("版本不兼容")
        # The standalone EXE can be used before the user has selected a game.
        # Never silently drop an old game's association or its plugin ownership.
        if "exe" in record:
            exe = installer.validate_game(record["exe"])
        elif record.get("portable") is True and record.get("plugins") == {}:
            exe = None
        else:
            raise RuntimeError("缺少已关联的游戏目录，请先修复游戏配置")
        changes, plugins = [], []
        for name in sorted(before.keys() | after.keys()):
            if before.get(name) != after.get(name):
                installer.local(old / name)
                if name not in before and (old / name).exists():
                    raise RuntimeError("发布文件与本地文件冲突")
                changes.append((old / name, ROOT / name if name in after else None, before.get(name)))
        for name in (installer.PLUGINS if exe is not None else ()):
            file = plugin.destination(exe, name)
            if not file.exists():
                record["plugins"].pop(name, None)  # Respect manually disabled plugins.
                continue
            current, new = digest(file), after[Path("build") / name]
            if current == new:
                continue
            if record["plugins"].get(name) != current:
                raise RuntimeError("检测到非本安装包管理的插件")
            plugins.append((file, ROOT / "build" / name, current))
            record["plugins"][name] = new
        owned = record["files"].copy()
        replace_site = _dependencies(old, exe, record)
        assets = [Path("models") / f for f in NETWORKS]
        if exe is not None:
            assets.extend((index_path(ATLAS), lane_path(ATLAS), ATLAS))
        for name in assets:
            target, src = old / name, ROOT / name
            current = digest(target) if target.is_file() else None
            new = digest(src)
            if current != new:
                if current and owned.get(name.name) != current:
                    raise RuntimeError("检测到本地自定义地图或模型")
                changes.append((target, src, current))
                record["files"][name.name] = new
        installer.save(record)
        _switch(old, changes + plugins + [(old / RECEIPT, ROOT / RECEIPT, receipt)], replace_site, restart)


def _restart(root):
    process = _spawn(root, "euca")
    for _ in range(200):
        if process.poll() is not None:
            raise RuntimeError("新版本启动失败")
        with suppress(OSError):
            with LOCK.open("rb") as stream:
                if stream.readline(32).strip() == str(process.pid).encode():
                    return
        time.sleep(.1)
    # Only stop the child we just created and only before its UI is ready.
    process.terminate()
    process.wait(timeout=10)
    raise RuntimeError("新版本启动超时")


def main():
    mode, pid, *extra = sys.argv[1:]
    if mode == "--clean" and len(extra) == 1 and JOB.fullmatch(extra[0]):
        _wait(int(pid))
        job = UPDATES / extra[0]
        installer.local(job)
        if not (job / "rollback").exists() and (job / APP / MANIFEST).is_file():
            shutil.rmtree(job, ignore_errors=True)
        return
    job, old = ROOT.parent, ROOT.parents[3]
    if (mode != "--apply" or not JOB.fullmatch(job.name) or ROOT.name != APP
            or job.parent != old / ".runtime/updates"):
        raise ValueError("更新工作区非法")
    exited = False
    try:
        _wait(int(pid))
        exited = True
        _apply(old, _restart)
    except Exception:
        failed = (job / "rollback").exists()
        message = "更新未完成，恢复文件已保留，请退出游戏后修复。" if failed else "更新未完成，已保留原版本。"
        message += "\n请关闭游戏和独立导航，检查目录权限、网络及插件版本后重试。"
        c.windll.user32.MessageBoxW(None, message, "欧卡助手", 0x30)
        if exited and not failed:
            with suppress(OSError, RuntimeError), _maintenance(0):
                if not LOCK.exists():
                    _spawn(old, "euca")
    finally:
        if not (job / "rollback").exists():
            _spawn(old, "euca.update_apply", "--clean", str(os.getpid()), job.name)


if __name__ == "__main__":
    main()
