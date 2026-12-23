"""Build the Windows player archive locally. Never publishes or uploads it."""
import json
from pathlib import Path
import shutil
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

from .distribution import ADDONS, ARCHIVES, PARSER, build_tools, digest, fetch, unpack
from .installer import ROOT, NATIVE, PLUGINS, build_native

FILES = ("README.md", "LICENSE", "SR中控屏.md", "requirements.txt", "wheels.lock.json",
         "setup.cmd", "uninstall.cmd", "EUCarAssister.cmd", "EUCarAssister-SR.cmd",
         "EUCarAssister-Nav.cmd", "Rebuild-NavMap.cmd", "更新方案.md")
ARCHIVE = ROOT / "dist/EUCarAssister-win-x64.zip"


def package():
    archives = ROOT / ".cache/release-meta"
    for name, spec in ARCHIVES.items():
        fetch(archives / name, *spec)
    build_native()
    ARCHIVE.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=archives) as scratch:
        stage = Path(scratch) / "EUCarAssister"
        payload = stage / "payload"
        payload.mkdir(parents=True)
        for name in FILES:
            shutil.copyfile(ROOT / name, stage / name)
        for folder, suffixes in (("euca", (".py", ".qss", ".svg", ".html", ".js", ".css")),
                                 ("native", (".cmd", ".cpp", ".h", ".def", ".txt"))):
            (stage / folder).mkdir()
            for file in (ROOT / folder).iterdir():
                if file.is_file() and file.suffix in suffixes:
                    shutil.copyfile(file, stage / folder / file.name)
        (stage / "build").mkdir()
        for dll in (*PLUGINS, "euca_capture.dll"):
            shutil.copyfile(NATIVE / dll, stage / "build" / dll)
        unpack(archives / "py.zip", payload / "python")
        (payload / "python/python312._pth").write_text(
            "python312.zip\n.\n../../.\n../../.runtime/site\n", encoding="ascii")
        for archive in ("node.zip", "maps.zip", "gdeflate.zip"):
            shutil.copyfile(archives / archive, payload / archive)
        tool = Path(scratch) / "build"
        output = build_tools(tool, archives)
        for name in ADDONS:
            shutil.copyfile(output / name, payload / name)
        shutil.copyfile(tool / "maps/node_modules/node-addon-api/LICENSE.md", payload / "node-addon-api-LICENSE.md")
        shutil.copyfile(tool / "maps/LICENSE", payload / "maps-LICENSE.txt")
        shutil.copyfile(tool / "maps" / PARSER / "gdeflate/libdeflate/COPYING", payload / "libdeflate-COPYING.txt")
        index = {}
        for path in sorted(stage.rglob("*")):
            if path.is_file():
                if not path.is_relative_to(payload / "python") and path.suffix in (".node", ".dll", ".exe", ".py", ".md", ".cmd"):
                    raw = path.read_bytes().lower()
                    if any(x in raw for x in (b":\\users\\", b":" + b"/users/", ":\\users\\".encode("utf-16le"))):
                        raise ValueError(f"发现本机路径 {path.name}")
                index[path.relative_to(stage).as_posix()] = digest(path)
        (payload / "checksums.json").write_text(json.dumps(index, ensure_ascii=False, indent=2), "utf8")
        tmp = Path(scratch) / ARCHIVE.name
        with ZipFile(tmp, "w", ZIP_DEFLATED, compresslevel=5) as bundle:
            for path in sorted(stage.rglob("*")):
                if path.is_file():
                    bundle.write(path, path.relative_to(stage.parent))
        with ZipFile(tmp) as bundle:
            if bundle.testzip() is not None:
                raise RuntimeError("压缩包检查失败")
        tmp.replace(ARCHIVE)
    ARCHIVE.with_suffix(".zip.sha256").write_text(digest(ARCHIVE) + "  " + ARCHIVE.name + "\n", "ascii")
    print(ARCHIVE.name, ARCHIVE.stat().st_size, digest(ARCHIVE))


if __name__ == "__main__":
    package()
