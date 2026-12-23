"""Pinned Windows x64 runtime inputs. Uses only the Python standard library."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen
from zipfile import ZipFile

from .assets import ROOT

PAYLOAD = ROOT / "payload"
RUNTIME = ROOT / ".runtime"
TOOLS = RUNTIME / "tools"
SITE = RUNTIME / "site"
ADDONS = ("cityhash.node", "gdeflate.node")
PARSER = Path("packages/clis/parser")
NODE = "24.14.1"
ARCHIVES = {
    "py.zip": (
        "https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip",
        "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3",
    ),
    "node.zip": (
        f"https://nodejs.org/dist/v{NODE}/node-v{NODE}-win-x64.zip",
        "6e50ce5498c0cebc20fd39ab3ff5df836ed2f8a31aa093cecad8497cff126d70",
    ),
    "maps.zip": (
        "https://codeload.github.com/truckermudgeon/maps/zip/43f52224cdd29d03eb09279df2983805c3981574",
        "e8952f35dde2084a21783109e71ce70a82d00d60fc202af95588cfcab81a9406",
    ),
    "gdeflate.zip": (
        "https://codeload.github.com/NVIDIA/libdeflate/zip/8ba9502fb30d2bf728592d121f0d402e40c8cb05",
        "4c1e38bab0c5fdf9282b6803b9e0d1b9a190410dee656228ba3b583e080dc4f7",
    ),
}


def digest(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch(file, url, expected, limit=80 << 20):
    if file.is_file() and digest(file) == expected:
        return file
    if not url.startswith("https://"):
        raise ValueError("不支持的下载地址")
    file.parent.mkdir(parents=True, exist_ok=True)
    print("下载", file.name, flush=True)
    for attempt in range(3):
        try:
            with tempfile.TemporaryDirectory(dir=file.parent) as work:
                tmp = Path(work) / "download"
                with urlopen(url, timeout=75) as stream, tmp.open("xb") as out:
                    if not stream.geturl().startswith("https://"):
                        raise ValueError("下载发生不安全跳转")
                    while block := stream.read(262144):
                        if out.tell() + len(block) > limit:
                            raise ValueError("下载文件超出预期大小")
                        out.write(block)
                if digest(tmp) != expected:
                    raise ValueError(f"{file.name} 校验失败")
                tmp.replace(file)
            return file
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2)


def unpack(archive, dest, strip=False):
    # Only extract archives after checking their independently pinned digest.
    with ZipFile(archive) as bundle:
        for member in bundle.infolist():
            parts = member.filename.split("/")[int(strip):]
            if member.is_dir() or not parts:
                continue
            if any(p in ("", ".", "..") or ":" in p or "\\" in p for p in parts):
                raise ValueError("压缩包路径异常")
            target = dest.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(member) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)


def install_packages():
    """Vendor the exact win_amd64 / pure Python wheels without modifying system Python."""
    lock = ROOT / "wheels.lock.json"
    marker = SITE / "ready"
    if marker.is_file() and marker.read_text() == digest(lock):
        return
    with tempfile.TemporaryDirectory(dir=RUNTIME) as work:
        stage = Path(work) / "site"
        for url, sha, size in json.loads(lock.read_bytes()):
            wheel = fetch(Path(work) / url.split("/")[-1], url, sha, size)
            unpack(wheel, stage)
        (stage / "ready").write_text(digest(lock))
        clear_owned(SITE)
        stage.rename(SITE)


def clear_owned(directory):
    if directory not in (TOOLS, SITE) or directory.resolve() != directory or directory.is_junction() or directory.is_symlink():
        raise RuntimeError("拒绝清理非安装目录")
    if directory.is_dir():
        shutil.rmtree(directory)


def node_env(engine):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("NODE_", "NPM_CONFIG_", "TSX_"))}
    env.update(PATH=str(engine) + os.pathsep + os.environ["PATH"],
               NODE_GYP_FORCE_PYTHON=sys.executable, TSX_DISABLE_CACHE="1",
               NPM_CONFIG_UPDATE_NOTIFIER="false")
    return env


def _run(command, cancelled=None, **options):
    """The GUI owns this single direct Node child, never an external shell."""
    if not cancelled:
        return subprocess.run(command, **options)
    if cancelled():
        raise InterruptedError("已停止准备")
    check = options.pop("check", False)
    options.setdefault("stdout", subprocess.DEVNULL)
    options.setdefault("stderr", subprocess.DEVNULL)
    with subprocess.Popen(command, creationflags=subprocess.CREATE_NO_WINDOW, **options) as proc:
        try:
            while proc.poll() is None:
                if cancelled():
                    raise InterruptedError("已停止准备")
                time.sleep(.15)
        finally:
            if proc.poll() is None:
                proc.terminate()
        result = subprocess.CompletedProcess(command, proc.returncode)
        if check:
            result.check_returncode()
        return result


def build_tools(home, archives, addons=None, *, cancelled=None):
    """Use a fixed workspace path: npm's local workspace junctions are absolute on Windows."""
    engine, maps = home / "node", home / "maps"
    parser = maps / PARSER
    for name, path in (("node.zip", engine), ("maps.zip", maps),
                       ("gdeflate.zip", parser / "gdeflate/libdeflate")):
        archive = archives / name
        if digest(archive) != ARCHIVES[name][1]:
            raise ValueError(f"地图工具校验失败 {name}")
        unpack(archive, path, strip=True)
    node = engine / "node.exe"
    npm = engine / "node_modules/npm"
    env = node_env(engine)
    env["NPM_CONFIG_CACHE"] = str(home / "npm-cache")
    env["NPM_CONFIG_USERCONFIG"] = str(home / "npmrc")
    (home / "npmrc").write_text("registry=https://registry.npmjs.org/\n")
    _run([node, npm / "bin/npm-cli.js", "ci", "--no-audit", "--no-fund",
          "--ignore-scripts", "-w", "@truckermudgeon/parser", "-w", "@truckermudgeon/generator"],
         cancelled, cwd=maps, env=env, check=True)
    output = parser / "build/Release"
    if addons:
        output.mkdir(parents=True, exist_ok=True)
        for name in ADDONS:
            shutil.copyfile(addons / name, output / name)
    else:
        gyp = npm / "node_modules/node-gyp/bin/node-gyp.js"
        subprocess.run([node, gyp, "configure"], cwd=parser, env=env, check=True)
        for project in (parser / "build").glob("*.vcxproj"):
            raw = project.read_bytes()
            project.write_bytes(raw.replace(b"<GenerateDebugInformation>true",
                                            b"<GenerateDebugInformation>false"))
        subprocess.run([node, gyp, "build"], cwd=parser, env=env, check=True)
    for name in ADDONS:
        if not (output / name).is_file():
            raise RuntimeError(f"缺少地图组件 {name}")
    return output


def ensure_tools(*, cancelled=None):
    marker = TOOLS / "ready"
    portable = (PAYLOAD / "python").is_dir()
    suffix = hashlib.sha256(str(TOOLS).encode()).hexdigest()
    if portable:
        suffix += "".join(digest(PAYLOAD / name) for name in ADDONS)
    tag = digest(Path(__file__)) + suffix
    old = "78dd05921ab7c9e1998e4b34f8c948063ecaf3f369e79051742b4278aa26575f" + suffix
    if (marker.is_file() and not marker.is_symlink() and (TOOLS / "node/node.exe").is_file()
            and (TOOLS / "maps/node_modules/tsx").is_dir()
            and all((TOOLS / "maps" / PARSER / "build/Release" / name).is_file() for name in ADDONS)):
        installed = marker.read_text()
        if installed == tag:
            return
        # The previous portable build uses the very same pinned parser.
        # A new SR output format alone should not trigger an npm reinstall.
        if (portable and installed == old and
                all(digest(TOOLS / "maps" / PARSER / "build/Release" / name) == digest(PAYLOAD / name)
                    for name in ADDONS)):
            with ZipFile(PAYLOAD / "node.zip") as bundle:
                with bundle.open(f"node-v{NODE}-win-x64/node.exe") as exe:
                    if hashlib.file_digest(exe, "sha256").hexdigest() == digest(TOOLS / "node/node.exe"):
                        return
    clear_owned(TOOLS)
    if portable:
        build_tools(TOOLS, PAYLOAD, PAYLOAD, cancelled=cancelled)
    else:
        archives = ROOT / ".cache/release-meta"
        for name, spec in ARCHIVES.items():
            if name != "py.zip":
                fetch(archives / name, *spec)
        build_tools(TOOLS, archives)
    marker.write_text(tag)


def generate_map(game, target, *, cancelled=None):
    from .laneindex import add_lane_index, game_key
    from .navindex import publish_map
    from .navmap import build
    engine, maps = TOOLS / "node", TOOLS / "maps"
    node = [engine / "node.exe", "--max-old-space-size=8192", "--import", "tsx"]
    key = game_key(game)
    with tempfile.TemporaryDirectory(dir=RUNTIME) as work:
        folder = Path(work)
        env = node_env(engine)
        with (folder / "parser.log").open("wb") as log:
            for args in ([PARSER / "index.ts", "-i", game],
                         ["packages/clis/generator/index.ts", "graph", "-m", "europe", "-i", folder]):
                result = _run([*node, *args, "-o", folder], cancelled, cwd=maps, env=env,
                              stdout=log, stderr=subprocess.STDOUT)
                if result.returncode:
                    raise RuntimeError(f"地图解析阶段 {args[0]} 失败，检查游戏版本、磁盘空间和内存。")
            # Optional local names. Keep the parser's English names as a fallback.
            with Path(__file__).with_name("navlocale.js").open("rb") as script:
                result = _run([*node, "--input-type=module", "-", game, folder], cancelled,
                              cwd=maps, env=env, stdin=script, stdout=log, stderr=subprocess.STDOUT)
                if result.returncode:
                    print("未能读取游戏中文地名，将使用原始地图名称。")
        result = folder / "europe.json.gz"
        version = build(folder, result, key=key)
        if key != game_key(game):
            raise RuntimeError("欧卡 2 或 DLC 正在更新，保留上次地图。")
        target.parent.mkdir(exist_ok=True)
        if not add_lane_index(result, target, key):
            publish_map(result, target)
        return version
