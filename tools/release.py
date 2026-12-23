"""Run as python -m tools.release on the trusted Windows release machine only."""
from dataclasses import asdict, replace
import json
from pathlib import Path
import subprocess
import tempfile
from zipfile import ZipFile

from euca.assets import ROOT
from euca.distribution import digest
from euca.updates import Release, VERSION, ASSET, MANIFEST, parse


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
    archive = ROOT / "dist" / ASSET
    notes = (ROOT / "RELEASE.md").read_text("utf8").strip()
    with ZipFile(archive) as bundle:
        if bundle.testzip():
            raise ValueError("损坏的压缩包")
        for file in ("version.py", "updates.py", "update_apply.py", "update_ui.py"):
            if bundle.read("EUCarAssister/euca/" + file) != (ROOT / "euca" / file).read_bytes():
                raise ValueError("请先重新打包")
    value = sign(Release(VERSION, notes, archive.stat().st_size, digest(archive), ""))
    metadata = (json.dumps(asdict(value), ensure_ascii=False, indent=2) + "\n").encode("utf8")
    if parse(metadata) != value:
        raise ValueError("清单复核失败")
    (archive.parent / MANIFEST).write_bytes(metadata)
    print("Verified", VERSION, value.size, value.sha256)


if __name__ == "__main__":
    main()
