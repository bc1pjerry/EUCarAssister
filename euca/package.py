"""Build the standalone player and the smaller signed-update payload locally."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

from .distribution import ADDONS, ARCHIVES, PARSER, build_tools, digest, fetch, unpack
from .installer import ROOT, NATIVE, PLUGINS, build_native
from .updates import ASSET
from .version import VERSION

FILES = ("README.md", "LICENSE", "SR中控屏.md", "requirements.txt", "wheels.lock.json", "更新方案.md")
OUTPUT = ROOT / "dist" / VERSION
ARCHIVE = OUTPUT / "updates" / ASSET
PLAYER = OUTPUT / "EuroGo.exe"


def executable(target, bundle=None, index=None, wheels=()):
    """Compile with the Windows .NET Framework toolchain, without an SDK install."""
    csc = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        constants = Path(folder) / "BuildInfo.cs"
        constants.write_text(
            'using System.Reflection;\n'
            '[assembly: AssemblyTitle("EuroGo")]\n'
            '[assembly: AssemblyProduct("欧卡助手")]\n'
            '[assembly: AssemblyCompany("bc1pjerry")]\n'
            f'[assembly: AssemblyVersion("{VERSION}.0")]\n'
            f'[assembly: AssemblyInformationalVersion("{VERSION}")]\n'
            'internal static class BuildInfo {\n'
            f'public const string Version = "{VERSION}";\n'
            f'public const string Bundle = "{digest(bundle) if bundle else ""}";\n'
            f'public const string Index = "{digest(index) if index else ""}";\n'
            'public static readonly string[][] Wheels = new string[][] {\n'
            + "".join(f'new string[] {{"{f.name}", "{digest(f)}"}},\n' for f in wheels)
            + '};\n'
            '}\n', encoding="utf8")
        exe = Path(folder) / target.name
        args = [csc, "/nologo", "/codepage:65001", "/target:winexe", "/platform:x64", "/optimize+",
                "/langversion:5", "/r:System.IO.Compression.dll", "/r:System.Web.Extensions.dll",
                r"/win32icon:euca\eurogo.ico", r"/win32manifest:native\EuroGo.manifest", f"/out:{exe}"]
        if bundle:
            args.extend(["/define:SINGLE", f"/resource:{bundle},EuroGo.zip", r"native\Portable.cs"])
            args.extend(f"/resource:{f},{f.name}" for f in wheels)
        subprocess.run([*args, constants, r"native\EuroGo.cs", r"native\Integration.cs"], cwd=ROOT, check=True)
        exe.replace(target)


def package():
    archives = ROOT / ".cache/release-meta"
    for name, spec in ARCHIVES.items():
        fetch(archives / name, *spec)
    wheels = [fetch(archives / "wheels" / url.split("/")[-1], url, sha, size)
              for url, sha, size in json.loads((ROOT / "wheels.lock.json").read_bytes())]
    build_native()
    ARCHIVE.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=archives) as scratch:
        stage = Path(scratch) / "EUCarAssister"
        payload = stage / "payload"
        payload.mkdir(parents=True)
        executable(stage / "EuroGo.exe")
        for name in FILES:
            shutil.copyfile(ROOT / name, stage / name)
        for folder, suffixes in (("euca", (".py", ".qss", ".svg", ".ico", ".html", ".js", ".css")),
                                 ("native", (".cs", ".manifest", ".cpp", ".h", ".def", ".txt"))):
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
                if not path.is_relative_to(payload / "python") and path.suffix in (".node", ".dll", ".exe", ".py", ".md", ".cs"):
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
        executable(PLAYER, tmp, payload / "checksums.json", wheels)
        tmp.replace(ARCHIVE)
        shutil.copyfile(PLAYER, ROOT / "EuroGo.exe")
    for file in (PLAYER, ARCHIVE):
        file.with_name(file.name + ".sha256").write_text(digest(file) + "  " + file.name + "\n", "ascii")
        print(file.name, file.stat().st_size, digest(file))


if __name__ == "__main__":
    package()
