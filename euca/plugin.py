"""Explicit per-game installation. Never change Steam configuration or controls.sii."""

from __future__ import annotations

import argparse
import ctypes as c
from ctypes import wintypes as wt
import hashlib
from pathlib import Path
import re
import tempfile
import winreg

from .assets import NATIVE

PLUGIN = "euca_ets2.dll"
NAV = "euca_nav.dll"
SCREEN = "euca_screen.dll"
EXE = "eurotrucks2.exe"


def game_candidates():
    # Steam's uninstall record survives non-default library paths.
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                path = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\Steam App 227300"
                with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view) as key:
                    root = winreg.QueryValueEx(key, "InstallLocation")[0]
                    if root:
                        yield Path(root) / "bin/win_x64" / EXE
            except OSError:
                continue
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
            steam = Path(winreg.QueryValueEx(key, "SteamPath")[0])
        text = (steam / "steamapps/libraryfolders.vdf").read_text(encoding="utf-8")
        paths = [steam] + [
            Path(s.replace("\\\\", "\\")) for s in re.findall(r'"path"\s+"([^"]+)"', text)
        ]
        for library in paths:
            exe = library / "steamapps/common/Euro Truck Simulator 2/bin/win_x64" / EXE
            yield exe
    except (OSError, ValueError):
        pass
    # Read only the executable path, never log or forward game.log contents.
    try:
        import os
        folder = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        yield folder / "Steam/steamapps/common/Euro Truck Simulator 2/bin/win_x64" / EXE
        documents = Path.home() / "Documents"
        try:
            path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                documents = Path(os.path.expandvars(winreg.QueryValueEx(key, "Personal")[0]))
        except OSError:
            pass
        with (documents / "Euro Truck Simulator 2/game.log.txt").open("rb") as log:
            match = re.search(r'Command line:\s*"?([a-z]:[^\r\n"]*?\\bin\\win_x64\\eurotrucks2\.exe)\b',
                              log.read(65536).decode("utf8", "ignore"), re.I)
            if match:
                yield Path(match[1])
    except OSError:
        pass


def steam_game():
    for exe in game_candidates():
        if exe.is_absolute() and not str(exe).startswith("\\\\") and exe.is_file():
            return exe
    return None


def running():
    # Also used before installing OpenCV and after removing local dependencies.
    kernel = c.WinDLL("kernel32", use_last_error=True)

    def api(module, name, result, *args):
        fn = getattr(module, name)
        fn.argtypes, fn.restype = args, result
        return fn

    close_handle = api(kernel, "CloseHandle", wt.BOOL, wt.HANDLE)

    class Process(c.Structure):
        _fields_ = [
            ("size", wt.DWORD),
            ("usage", wt.DWORD),
            ("pid", wt.DWORD),
            ("heap", c.c_size_t),
            ("module", wt.DWORD),
            ("threads", wt.DWORD),
            ("parent", wt.DWORD),
            ("priority", wt.LONG),
            ("flags", wt.DWORD),
            ("name", wt.WCHAR * 260),
        ]

    snapshot = api(kernel, "CreateToolhelp32Snapshot", wt.HANDLE, wt.DWORD, wt.DWORD)
    first = api(kernel, "Process32FirstW", wt.BOOL, wt.HANDLE, c.POINTER(Process))
    next_proc = api(kernel, "Process32NextW", wt.BOOL, wt.HANDLE, c.POINTER(Process))
    handle = snapshot(2, 0)
    if handle == c.c_void_p(-1).value:
        raise c.WinError(c.get_last_error())
    try:
        info = Process()
        info.size = c.sizeof(info)
        if not first(handle, c.byref(info)):
            raise c.WinError(c.get_last_error())
        while True:
            if info.name.lower() == EXE:
                return True
            if not next_proc(handle, c.byref(info)):
                if c.get_last_error() != 18:
                    raise c.WinError(c.get_last_error())
                return False
    finally:
        close_handle(handle)


def destination(exe, module=PLUGIN):
    if module not in (PLUGIN, SCREEN, NAV):
        raise ValueError("未知插件")
    if not exe:
        raise RuntimeError("未找到欧卡 2，请选择 bin/win_x64/eurotrucks2.exe")
    exe = Path(exe).resolve(strict=True)
    if (
        str(exe).startswith("\\\\")
        or not exe.is_file()
        or exe.name.lower() != EXE
        or exe.parent.name.lower() != "win_x64"
    ):
        raise RuntimeError("请选择本机的 64 位欧卡 2 游戏程序")
    folder = exe.parent / "plugins"
    file = folder / module
    if folder.is_symlink() or folder.is_junction() or file.is_symlink() or file.is_junction():
        raise RuntimeError("不支持链接形式的插件目录或 DLL")
    return file


def digest(file):
    with file.open("rb") as f:
        return hashlib.file_digest(f, "sha256").digest()


def status(exe, module=PLUGIN):
    if not exe:
        return "未发现游戏"
    dst = destination(exe, module)
    if not (NATIVE / module).is_file():
        return "待编译"
    if not dst.exists():
        return "未安装"
    return "已安装" if digest(dst) == digest(NATIVE / module) else "版本不同"


def install(exe, remove=False, module=PLUGIN):
    target = destination(exe, module)
    if running():
        raise RuntimeError("请先完全退出欧卡 2，再更改插件。")
    existing = status(exe, module)
    if existing == "待编译":
        raise RuntimeError(f"工程中缺少 {module}，请先编译对应插件。")
    if existing not in ("未安装", "已安装"):
        raise RuntimeError("已有不同版本的同名 DLL，请先手动备份移走。")
    if remove:
        if existing == "已安装":
            target.unlink()
    elif existing != "已安装":
        data = (NATIVE / module).read_bytes()
        target.parent.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False, suffix=".tmp") as f:
            staging = Path(f.name)
            f.write(data)
        try:
            if digest(staging) != hashlib.sha256(data).digest():
                raise OSError("插件复制校验失败")
            staging.rename(target)  # Windows refuses to overwrite an existing file.
        finally:
            staging.unlink(missing_ok=True)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("status", "install", "remove"))
    parser.add_argument("--game", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--nav", action="store_true")
    group.add_argument("--screen", action="store_true", help="只管理单独的车载屏显示插件")
    args = parser.parse_args()
    game = args.game or steam_game()
    dll = NAV if args.nav else SCREEN if args.screen else PLUGIN
    if args.action != "status":
        print(install(game, args.action == "remove", dll))
    print(status(game, dll))
