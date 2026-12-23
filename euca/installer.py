"""Local installer for the portable Windows distribution and developer checkout."""
from __future__ import annotations

import argparse
import ctypes as c
import hashlib
import json
import msvcrt
import os
import re
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

from . import plugin
from .assets import MODELS, NATIVE, NETWORKS, ROOT, ensure_models, verified
from .distribution import (PAYLOAD, RUNTIME, SITE, TOOLS, clear_owned, digest,
                           ensure_tools, generate_map, install_packages)
from .laneindex import game_key, read_lanes
from .navindex import index_path, lane_path, load_index

PLUGINS = (plugin.PLUGIN, plugin.SCREEN, plugin.NAV)
# The last pre-receipt navigation plugin. Never adopt other untracked DLLs.
LEGACY_NAV = "9164dad34756e47b26ffed41efc5e83d80760dbad1c7b9479f07fb8405930e02"
ATLAS = ROOT / ".cache/europe.json.gz"
RECEIPT = RUNTIME / "install.json"
COMPLETE = RUNTIME / "complete"
PORTABLE = (PAYLOAD / "python/python.exe").is_file()
FORMAT = "EUCarAssister-win64-v1"


def save(record):
    with tempfile.NamedTemporaryFile(dir=RUNTIME, delete=False) as temp:
        tmp = Path(temp.name)
        temp.write(json.dumps(record, indent=2).encode())
    try:
        tmp.replace(RECEIPT)
    finally:
        tmp.unlink(missing_ok=True)


def load():
    if not RECEIPT.exists():
        if any(p.name != "setup.lock" for p in RUNTIME.iterdir()):
            raise RuntimeError("发现无安装记录的 .runtime，请先移走该目录。")
        return {"format": FORMAT, "plugins": {}, "files": {}}
    record = json.loads(RECEIPT.read_bytes())
    if not isinstance(record, dict) or record.get("format") != FORMAT:
        raise RuntimeError("无法识别安装记录，已停止。")
    return record


def local(path):
    if path.is_symlink() or path.is_junction() or path.resolve() != path:
        raise RuntimeError(f"安装目录不支持链接或重定向路径：{path.name}")


def validate_game(path):
    path = Path(path)
    if str(path).startswith("\\\\"):
        raise ValueError("不支持网络游戏目录")
    exe = (path / "bin/win_x64" / plugin.EXE if path.is_dir() else path).resolve(strict=True)
    plugin.destination(exe)
    data = ("base.scs", "base_map.scs", "def.scs")
    if (len(exe.parents) < 3 or exe.parent.parent.name.lower() != "bin"
            or not all((exe.parents[2] / file).is_file() for file in data)):
        raise ValueError("请选择完整的 ETS2 安装目录，不能选择存档目录")
    with exe.open("rb") as stream:
        if stream.read(2) != b"MZ":
            raise ValueError("游戏程序格式异常")
        stream.seek(60)
        pointer = stream.read(4)
        if len(pointer) != 4:
            raise ValueError("游戏程序格式异常")
        stream.seek(struct.unpack("<I", pointer)[0])
        if stream.read(6) != b"PE\0\0d\x86":
            raise ValueError("仅支持 x64 欧卡 2")
    return exe


def candidates(paths):
    games = []
    for path in paths:
        try:
            path = Path(path)
            if path.is_absolute() and not str(path).startswith("\\\\") and path.is_file():
                exe = validate_game(path)
                if exe not in games:
                    games.append(exe)
        except (OSError, RuntimeError, TypeError, ValueError):
            continue
    return games


def detect():
    """Read-only discovery for the Windows launcher, including during gameplay."""
    try:
        local(RUNTIME)
        local(RECEIPT)
        if RECEIPT.is_file():
            record = load()
            if record.get("exe"):
                installed = candidates([record["exe"]])
                if installed or record.get("plugins"):
                    return installed
        return candidates(plugin.game_candidates())
    except (OSError, RuntimeError, ValueError, TypeError):
        return []


def locate(value, record):
    if value:
        exe = validate_game(value)
    elif record.get("exe"):
        exe = validate_game(record["exe"])
    else:
        games = candidates(plugin.game_candidates())
        if len(games) == 1:
            return games[0]
        if sys.stdin is None or sys.stdin.closed or not sys.stdin.isatty():
            raise ValueError("未找到唯一的欧卡 2 安装目录，请在欧卡助手中选择游戏目录后重试。")
        for i, item in enumerate(games, 1):
            print(i, item)
        entry = input("未找到唯一游戏，请输入序号或拖入 ETS2 安装目录并回车：").strip().strip('"')
        if entry.isdecimal() and 1 <= int(entry) <= len(games):
            return games[int(entry) - 1]
        if not entry:
            raise ValueError("已取消")
        exe = validate_game(entry)
    if record["plugins"] and Path(record["exe"]) != exe:
        raise RuntimeError("该目录已关联其他游戏，请先从原游戏卸载。")
    return exe


def dashboard_active(lock):
    """A crashed dashboard may leave a Qt lock. Never remove it from maintenance."""
    if not lock.exists():
        return False
    local(lock)
    with lock.open("rb") as stream:
        raw = stream.readline(32).strip()
    if not raw.isdigit() or not 0 < int(raw) < 2**32:
        return True
    kernel = c.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [c.c_ulong, c.c_int, c.c_ulong]
    kernel.OpenProcess.restype = c.c_void_p
    kernel.CloseHandle.argtypes = [c.c_void_p]
    handle = kernel.OpenProcess(0x100000, False, int(raw))  # SYNCHRONIZE only
    if not handle:
        return c.get_last_error() != 87  # Only ERROR_INVALID_PARAMETER confirms no PID.
    kernel.CloseHandle(handle)
    return True


def stopped():
    if plugin.running():
        raise RuntimeError("请完全退出欧卡 2，再运行安装或卸载。")
    lock = Path(os.environ.get("LOCALAPPDATA", "")) / "EUCarAssister/dashboard.lock"
    if dashboard_active(lock):
        raise RuntimeError("请先关闭欧卡助手，包括最小化的 SR 窗口。")


def verify_payload():
    if not PORTABLE:
        return
    hashes = json.loads((PAYLOAD / "checksums.json").read_bytes())
    required = {f"build/{name}" for name in (*PLUGINS, "euca_capture.dll")}
    required.update({"payload/cityhash.node", "payload/gdeflate.node", "wheels.lock.json"})
    if not required.issubset(hashes):
        raise RuntimeError("安装包校验清单不完整")
    for name, expected in hashes.items():
        file = ROOT / name
        if not file.resolve().is_relative_to(ROOT) or not file.is_file() or digest(file) != expected:
            raise RuntimeError(f"发布文件缺失或已改变，请重新解压原包：{name}")


def build_native():
    from . import bootstrap, build_screen
    bootstrap.headers()
    bootstrap.build("capture", "euca_capture.dll", ["session.h", "client.cpp", "capture.cpp"])
    bootstrap.build("plugin", plugin.PLUGIN, ["session.h", "bridge.cpp", "bridge.def"])
    bootstrap.build("nav", plugin.NAV, ["nav.cpp", "nav.def", "gps.h"])
    screen = NATIVE / plugin.SCREEN
    if not screen.is_file() or any((ROOT / "native" / f).stat().st_mtime > screen.stat().st_mtime
                                   for f in ("screen.cpp", "screen.def", "screen_wire.h", "build_screen.cmd")):
        build_screen.build()


def preflight(exe, record=None, *, allow_legacy=True):
    previous = None
    for module in PLUGINS:
        target = plugin.destination(exe, module)
        if not (NATIVE / module).is_file():
            raise RuntimeError(f"缺少 {module}")
        if not target.exists():
            continue
        current = digest(target)
        if current == digest(NATIVE / module):
            continue
        if module == plugin.NAV:
            tracked = record["plugins"].get(module) if record else None
            if ((tracked == current and Path(record["exe"]) == exe)
                    or (allow_legacy and tracked is None and current == LEGACY_NAV)):
                previous = current
                continue
        raise RuntimeError(f"已有不同版本的 {module}，请先用旧版卸载或手动备份并移走，未覆盖。")
    return previous


def _replace_nav(exe, previous, data, expected):
    target = plugin.destination(exe, plugin.NAV)
    out = tempfile.NamedTemporaryFile(dir=target.parent, delete=False, suffix=".tmp")
    temp = Path(out.name)
    try:
        with out:
            out.write(data)
        if digest(temp) != expected or plugin.running():
            raise RuntimeError("游戏已启动或导航插件校验失败，未替换。")
        if plugin.destination(exe, plugin.NAV) != target or digest(target) != previous:
            raise RuntimeError("导航插件已被其他程序修改，未替换。")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def put_plugins(exe, record, *, first_run=False):
    if first_run:
        # The current GUI owns dashboard.lock. Never waive the game process guard.
        if plugin.running():
            raise RuntimeError("游戏已启动，未写入插件。")
    else:
        stopped()
    migrating = first_run and COMPLETE.is_file()
    previous = preflight(exe, record, allow_legacy=not migrating)
    original = record["plugins"].copy()
    added = []
    try:
        for module in PLUGINS:
            target = plugin.destination(exe, module)
            expected = digest(NATIVE / module)
            backup = None
            if module == plugin.NAV and previous:
                backup = target.read_bytes()
                if hashlib.sha256(backup).hexdigest() != previous:
                    raise RuntimeError("导航插件已被其他程序修改，未替换。")
                _replace_nav(exe, previous, (NATIVE / module).read_bytes(), expected)
            elif target.exists():
                if digest(target) != expected:
                    raise RuntimeError("插件已被其他程序修改，未覆盖。")
                print("保留已存在的相同插件", module)
                continue
            elif migrating:
                # Respect manual removal and drop the stale version on migration.
                if record["plugins"].pop(module, None) is not None:
                    save(record)
                continue
            else:
                plugin.install(exe, module=module)
            added.append((module, expected, backup))
            record["plugins"][module] = expected
            save(record)
            if digest(target) != expected:
                raise RuntimeError("插件写入校验失败")
            print("已安装", module)
    except BaseException:
        for module, expected, backup in reversed(added):
            target = plugin.destination(exe, module)
            if not plugin.running() and target.is_file() and digest(target) == expected:
                if backup is None:
                    target.unlink()
                else:
                    _replace_nav(exe, expected, backup, previous)
                if module in original:
                    record["plugins"][module] = original[module]
                else:
                    record["plugins"].pop(module, None)
        save(record)
        raise


def fingerprint(game):
    info = [(f.name, f.stat().st_size, f.stat().st_mtime_ns) for f in sorted(game.glob("*.scs"))]
    builders = ("navmap.py", "navlocale.js", "navbuildings.py", "navindex.py", "laneindex.py")
    stamp = repr(info) + "".join(digest(ROOT / "euca" / file) for file in builders)
    return hashlib.sha256(stamp.encode()).hexdigest()


def rebuild(exe, record, force, *, report=None, cancelled=None):
    game = exe.parents[2]
    signature = fingerprint(game)
    files = (ATLAS, index_path(ATLAS), lane_path(ATLAS))
    for path in files:
        local(path)
    if (not force and record.get("scs") == signature and ATLAS.is_file()
            and digest(ATLAS) == record.get("atlas") and load_index(ATLAS) is not None
            and read_lanes(ATLAS, game_key(game), check_only=True)):
        print("游戏和 DLC 未变化，复用已校验地图。")
        return
    print("准备地图解析器，首次配置会从 npm 下载依赖。", flush=True)
    if report:
        report("正在准备地图解析组件，请保持联网")
    ensure_tools(cancelled=cancelled)
    owned = {path for path in files
             if not path.exists() or record["files"].get(path.name) == digest(path)}
    print("正在读取本机游戏并生成路网，请勿关闭窗口。", flush=True)
    if report:
        report("正在生成导航地图和 SR 车道数据，完成前请保持游戏关闭")
    version = generate_map(game, ATLAS, cancelled=cancelled)
    record.update(scs=signature, atlas=digest(ATLAS), version=version)
    for path in files:
        if path in owned:
            record["files"][path.name] = digest(path)
        else:
            record["files"].pop(path.name, None)
    save(record)


def portable_pending():
    if not PORTABLE or not (ROOT / ".eurogo-portable").is_file():
        return False
    if not COMPLETE.is_file():
        return True
    # An upgraded EXE may inherit an otherwise complete pre-index cache.
    for path in (RUNTIME, RECEIPT, ATLAS, index_path(ATLAS), lane_path(ATLAS)):
        local(path)
    record = load()
    if not record.get("exe") or record.get("portable") is not True:
        return False
    nav = record["plugins"].get(plugin.NAV)
    game = Path(record["exe"])
    return (load_index(ATLAS) is None or not lane_path(ATLAS).is_file()
            or (game.is_file() and (record.get("scs") != fingerprint(game.parents[2])
                                    or not read_lanes(ATLAS, game_key(game.parents[2]), check_only=True)))
            or (nav is not None and nav != digest(NATIVE / plugin.NAV)))


def _models(record, report=None, cancelled=None):
    missing = [name for name in NETWORKS if not (MODELS / name).exists()]
    try:
        ensure_models(download=True, report=report, cancelled=cancelled)
    finally:
        for name in missing:
            if verified(MODELS / name):
                record["files"][name] = NETWORKS[name][0]
        save(record)


def _configure_game(record, report, cancelled):
    if plugin.running():
        return "游戏正在运行，已跳过地图和插件配置。"
    games = detect()
    if len(games) != 1:
        return "找到多份欧卡 2，请手动选择。" if games else "未找到唯一可用的欧卡 2 游戏目录。"
    exe = locate(games[0], record)
    preflight(exe, record, allow_legacy=not COMPLETE.is_file())
    if COMPLETE.is_file():
        for path in (ATLAS, index_path(ATLAS), lane_path(ATLAS)):
            if path.exists() and record["files"].get(path.name) != digest(path):
                raise RuntimeError("检测到本地自定义地图，已跳过自动配置。")
    if cancelled():
        raise InterruptedError("已停止准备")
    rebuild(exe, record, False, report=report, cancelled=cancelled)
    if cancelled():
        raise InterruptedError("已停止准备")
    report("正在配置并校验游戏插件")
    record["exe"] = str(exe)
    save(record)
    put_plugins(exe, record, first_run=True)
    return ""


def prepare_portable(report, cancelled):
    """Complete the self-contained runtime in the GUI worker. Never enable driving."""
    if not portable_pending():
        return ""
    lock = RUNTIME / "setup.lock"
    for path in (RUNTIME, RECEIPT, COMPLETE, SITE, TOOLS, MODELS, NATIVE, ROOT / ".cache", PAYLOAD, lock):
        local(path)
    with lock.open("a+b") as stream:
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        record = load()
        if record.get("portable") is not True:
            raise RuntimeError("无法验证免安装版缓存，请检查本地文件。")
        report("正在校验运行组件")
        verify_payload()
        try:
            _models(record, report, cancelled)
        except InterruptedError:
            raise
        except Exception as exc:
            raise RuntimeError("无法获取或校验视觉模型，请检查网络及可用空间后重试。") from exc
        try:
            note = _configure_game(record, report, cancelled)
        except InterruptedError:
            raise
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            note = str(exc) if isinstance(exc, (ValueError, RuntimeError)) else "请检查网络及游戏目录写入权限。"
            if not COMPLETE.is_file() and not record["plugins"]:
                record.pop("exe", None)
                save(record)
        if cancelled():
            raise InterruptedError("已停止准备")
        COMPLETE.write_text(FORMAT, encoding="ascii")
        return note


def install(args, record):
    verify_payload()
    exe = locate(args.game, record)
    print("已识别游戏", exe.parents[2], flush=True)
    record["exe"] = str(exe)
    save(record)
    if args.action == "map":
        rebuild(exe, record, True)
        print("地图重建完成。")
        return
    print("[1/4] 准备独立运行环境", flush=True)
    if PORTABLE:
        preflight(exe, record)
        install_packages()
    else:
        build_native()
        preflight(exe, record)
    check = [sys.executable, "-B", "-E", "-s", "-c",
             "from euca.gui import Window; import segno; from euca.windows import library; library()"]
    if subprocess.run(check, cwd=ROOT).returncode:
        if PORTABLE:
            (SITE / "ready").unlink(missing_ok=True)
        raise RuntimeError("运行库自检失败。请检查 Windows x64 运行库并重试安装。")
    print("[2/4] 校验并补齐三个模型", flush=True)
    _models(record)
    print("[3/4] 生成手机导航地图", flush=True)
    rebuild(exe, record, False)
    print("[4/4] 安装并校验三个插件", flush=True)
    put_plugins(exe, record)
    COMPLETE.write_text(FORMAT, encoding="ascii")
    print("配置完成。进入游戏后运行 EuroGo.exe 启动欧卡助手。")


def uninstall(record):
    updates = RUNTIME / "updates"
    local(updates)
    if updates.is_dir():
        # Never remove an in-progress update or its recovery files.
        for file in updates.iterdir():
            if not re.fullmatch(r"EUCarAssister-[0-9]+\.[0-9]+\.[0-9]+-win-x64\.zip", file.name):
                raise RuntimeError("更新目录仍有任务或恢复文件，请先完成更新并保留恢复文件。")
            local(file)
            file.unlink()
        updates.rmdir()
    if record["plugins"]:
        exe = Path(record["exe"])
        if not exe.is_file() and not (exe.parent / "plugins").exists():
            print("原游戏目录和插件目录均已移除，仅清理本地安装。")
            record["plugins"].clear()
        else:
            exe = validate_game(exe)
        for module in PLUGINS:
            if module not in record["plugins"]:
                continue
            target = plugin.destination(exe, module)
            if target.exists():
                if digest(target) != record["plugins"][module]:
                    print("保留其他版本或已修改的插件", module)
                else:
                    stopped()
                    target.unlink()
                    print("已卸载", module)
            del record["plugins"][module]
            save(record)
    for file in (ATLAS, index_path(ATLAS), lane_path(ATLAS), *(MODELS / name for name in NETWORKS)):
        expected = record["files"].get(file.name)
        if expected and file.is_file() and digest(file) == expected:
            file.unlink()
    for directory in (TOOLS, SITE):
        clear_owned(directory)
    COMPLETE.unlink(missing_ok=True)
    RECEIPT.unlink(missing_ok=True)
    print("已清理本次安装内容。已保留程序包、原有文件、个人设置和录制。")


def main():
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf8", line_buffering=True)
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["install", "uninstall", "map", "detect"])
    parser.add_argument("game", nargs="?")
    args = parser.parse_args()
    if args.action == "detect":
        print(json.dumps([str(exe.parents[2]) for exe in detect()], ensure_ascii=False))
        return 0
    try:
        for path in (RUNTIME, RECEIPT, COMPLETE, SITE, TOOLS, MODELS, NATIVE, ROOT / ".cache", PAYLOAD):
            local(path)
        stopped()
        if args.action == "uninstall" and not RECEIPT.exists():
            print("无可用配置记录，未删除任何插件或文件。")
            return 0
        RUNTIME.mkdir(exist_ok=True)
        lock = RUNTIME / "setup.lock"
        local(lock)
        with lock.open("a+b") as stream:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            record = load()
            if args.action == "uninstall":
                uninstall(record)
            else:
                install(args, record)
        if args.action == "uninstall":
            lock.unlink(missing_ok=True)
            if not any(RUNTIME.iterdir()):
                RUNTIME.rmdir()
        return 0
    except (Exception, KeyboardInterrupt) as exc:
        print("操作未完成：", exc)
        if isinstance(exc, PermissionError):
            print("请关闭正在使用这些文件的程序，确认当前用户对项目和游戏插件目录有写入权限。")
        return 1


if __name__ == "__main__":
    sys.exit(main())
