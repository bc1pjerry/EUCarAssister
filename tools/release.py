"""Run as python -m tools.release on the trusted Windows release machine only."""
from dataclasses import asdict, replace
import json
from pathlib import Path
import subprocess
import tempfile
from zipfile import ZipFile

from euca.assets import ROOT
from euca.distribution import digest
from euca.package import ARCHIVE, PLAYER
from euca.updates import Release, VERSION, MANIFEST, parse


def sign(release):
    with tempfile.TemporaryDirectory() as work:
        data = Path(work) / "message"
        data.write_bytes(release.message())
        command = ["powershell.exe", "-NoProfile", "-NonInteractive", "-File",
                   str(ROOT / "tools/sign-release.ps1"), "-MessageFile", str(data)]
        signature = subprocess.check_output(command, text=True).strip()
    signed = replace(release, signature=signature)
    signed.validate()
    return signed


def main():
    archive = ARCHIVE
    for file in (archive, PLAYER):
        if digest(file) != file.with_name(file.name + ".sha256").read_text("ascii").split()[0]:
            raise ValueError("本地发布文件校验失败")
    notes = (ROOT / "RELEASE.md").read_text("utf8").strip()
    with ZipFile(archive) as bundle:
        if bundle.testzip():
            raise ValueError("损坏的压缩包")
        if digest(PLAYER) != digest(ROOT / "EuroGo.exe"):
            raise ValueError("请先重新打包单文件程序")
        for file in ("euca/version.py", "euca/updates.py", "euca/update_apply.py", "euca/installer.py",
                     "euca/update_ui.py", "native/EuroGo.cs", "native/Integration.cs", "native/Portable.cs"):
            if bundle.read("EUCarAssister/" + file) != (ROOT / file).read_bytes():
                raise ValueError("请先重新打包")
    value = sign(Release(VERSION, notes, archive.stat().st_size, digest(archive), ""))
    metadata = (json.dumps(asdict(value), ensure_ascii=False, indent=2) + "\n").encode("utf8")
    if parse(metadata) != value:
        raise ValueError("清单复核失败")
    (archive.parent / MANIFEST).write_bytes(metadata)
    print("Verified", VERSION, value.size, value.sha256)


if __name__ == "__main__":
    main()
