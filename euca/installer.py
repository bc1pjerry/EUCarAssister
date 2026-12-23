"""Local installer for the portable Windows distribution and developer checkout."""
from __future__ import annotations

import argparse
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

PLUGINS = (plugin.PLUGIN, plugin.SCREEN, plugin.NAV)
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
    if record.get("format") != FORMAT:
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
    root = exe.parents[2]
    if exe.parent.parent.name.lower() != "bin" or not all(
            (root / file).is_file() for file in ("base.scs", "base_map.scs", "def.scs")):
        raise ValueError("请选择完整的 ETS2 安装目录，不能选择存档目录")
    with exe.open("rb") as stream:
        if stream.read(2) != b"MZ":
            raise ValueError("游戏程序格式异常")
        stream.seek(60)
        stream.seek(struct.unpack("<I", stream.read(4))[0])
        if stream.read(6) != b"PE\0\0d\x86":
            raise ValueError("仅支持 x64 欧卡 2")
    return exe


def locate(value, record):
    if value:
        exe = validate_game(value)
    elif record.get("exe"):
        exe = validate_game(record["exe"])
    else:
        candidates = []
        for path in plugin.game_candidates():
            try:
                if path.is_absolute() and not str(path).startswith("\\\\") and path.is_file():
                    exe = validate_game(path)
                    if exe not in candidates:
                        candidates.append(exe)
            except (OSError, RuntimeError, ValueError):
                continue
        if len(candidates) == 1:
            return candidates[0]
        for i, item in enumerate(candidates, 1):
            print(i, item)
        entry = input("未找到唯一游戏，请输入序号或拖入 ETS2 安装目录并回车：").strip().strip('"')
        if entry.isdecimal() and 1 <= int(entry) <= len(candidates):
            return candidates[int(entry) - 1]
        if not entry:
            raise ValueError("已取消")
        exe = validate_game(entry)
    if record["plugins"] and Path(record["exe"]) != exe:
        raise RuntimeError("该目录已关联其他游戏，请先从原游戏卸载。")
    return exe


def stopped():
    if plugin.running():
        raise RuntimeError("请完全退出欧卡 2，再运行安装或卸载。")
    lock = Path(os.environ.get("LOCALAPPDATA", "")) / "EUCarAssister/dashboard.lock"
    if lock.is_file():
        raise RuntimeError("请先关闭 EUCarAssister，包括最小化的 SR 窗口。")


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
    bootstrap.build("nav", plugin.NAV, ["nav.cpp", "nav.def"])
    screen = NATIVE / plugin.SCREEN
    if not screen.is_file() or any((ROOT / "native" / f).stat().st_mtime > screen.stat().st_mtime
                                   for f in ("screen.cpp", "screen.def", "screen_wire.h", "build_screen.cmd")):
        build_screen.build()


def preflight(exe):
    for module in PLUGINS:
        target = plugin.destination(exe, module)
        if not (NATIVE / module).is_file():
            raise RuntimeError(f"缺少 {module}")
        if target.exists() and digest(target) != digest(NATIVE / module):
            raise RuntimeError(f"已有不同版本的 {module}，请先用旧版卸载或手动备份并移走，未覆盖。")


def put_plugins(exe, record):
    stopped()
    preflight(exe)
    added = []
    try:
        for module in PLUGINS:
            target = plugin.destination(exe, module)
            if target.exists():
                print("保留已存在的相同插件", module)
                continue
            expected = digest(NATIVE / module)
            plugin.install(exe, module=module)
            added.append((module, expected))
            record["plugins"][module] = expected
            save(record)
            if digest(target) != expected:
                raise RuntimeError("插件写入校验失败")
            print("已安装", module)
    except BaseException:
        for module, expected in reversed(added):
            target = plugin.destination(exe, module)
            if not plugin.running() and target.is_file() and digest(target) == expected:
                target.unlink()
                record["plugins"].pop(module, None)
        save(record)
        raise


def fingerprint(game):
    info = [(f.name, f.stat().st_size, f.stat().st_mtime_ns) for f in sorted(game.glob("*.scs"))]
    return hashlib.sha256((repr(info) + digest(ROOT / "euca/navmap.py")).encode()).hexdigest()


def rebuild(exe, record, force):
    game = exe.parents[2]
    signature = fingerprint(game)
    if not force and record.get("scs") == signature and ATLAS.is_file() and digest(ATLAS) == record.get("atlas"):
        print("游戏和 DLC 未变化，复用已校验地图。")
        return
    print("准备地图解析器，首次安装会从 npm 下载依赖。", flush=True)
    ensure_tools()
    owned = not ATLAS.exists() or record["files"].get(ATLAS.name) == digest(ATLAS)
    print("正在读取本机游戏并生成路网，请勿关闭窗口。", flush=True)
    version = generate_map(game, ATLAS)
    record.update(scs=signature, atlas=digest(ATLAS), version=version)
    if owned:
        record["files"][ATLAS.name] = record["atlas"]
    else:
        record["files"].pop(ATLAS.name, None)
    save(record)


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
        preflight(exe)
        install_packages()
    else:
        build_native()
        preflight(exe)
    check = [sys.executable, "-B", "-E", "-s", "-c",
             "from euca.gui import Window; import segno; from euca.windows import library; library()"]
    if subprocess.run(check, cwd=ROOT).returncode:
        if PORTABLE:
            (SITE / "ready").unlink(missing_ok=True)
        raise RuntimeError("运行库自检失败。请检查 Windows x64 运行库并重试安装。")
    print("[2/4] 校验并补齐三个模型", flush=True)
    missing = [name for name in NETWORKS if not (MODELS / name).exists()]
    try:
        ensure_models(download=True)
    finally:
        for name in missing:
            if verified(MODELS / name):
                record["files"][name] = NETWORKS[name][0]
        save(record)
    print("[3/4] 生成手机导航地图", flush=True)
    rebuild(exe, record, False)
    print("[4/4] 安装并校验三个插件", flush=True)
    put_plugins(exe, record)
    COMPLETE.write_text(FORMAT, encoding="ascii")
    print("安装完成。进入游戏后启动 EUCarAssister-SR.cmd 或 EUCarAssister.cmd。")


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
    for file in (ATLAS, *(MODELS / name for name in NETWORKS)):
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
        sys.stdout.reconfigure(encoding="utf8")
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["install", "uninstall", "map"])
    parser.add_argument("game", nargs="?")
    args = parser.parse_args()
    try:
        for path in (RUNTIME, RECEIPT, COMPLETE, SITE, TOOLS, MODELS, NATIVE, ROOT / ".cache", PAYLOAD):
            local(path)
        stopped()
        if args.action == "uninstall" and not RECEIPT.exists():
            print("无一键安装记录，未删除任何插件或文件。")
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
