"""Download verified assets and build the two local Windows libraries."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path, PurePosixPath
import subprocess
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile

from .assets import ROOT, NATIVE, ensure_models

CACHE = ROOT / ".cache"
SDK = CACHE / "scs_sdk_1_17.zip"
URL = "https://download.eurotrucksimulator2.com/scs_sdk_1_17.zip"
DIGEST = "9bf8e893b669ddc153fa9ca71aec465eed2efce933dff4e106ecac28ce8a35c0"


def headers():
    CACHE.mkdir(exist_ok=True)
    if not SDK.is_file() or sha256(SDK.read_bytes()).hexdigest() != DIGEST:
        print("Fetching SCS SDK 1.17", flush=True)
        with urlopen(URL, timeout=60) as stream:
            if not stream.geturl().startswith("https://"):
                raise ValueError("Unexpected SDK download protocol")
            content = stream.read(1024 * 1024)
        if sha256(content).hexdigest() != DIGEST:
            raise ValueError("Invalid SCS SDK hash")
        with tempfile.NamedTemporaryFile(dir=CACHE, delete=False) as temp:
            path = Path(temp.name)
            temp.write(content)
        try:
            path.replace(SDK)
        finally:
            path.unlink(missing_ok=True)
    with ZipFile(SDK) as archive:
        for entry in archive.namelist():
            parts = PurePosixPath(entry).parts
            if not parts or parts[0] != "include" or ".." in parts or not entry.endswith(".h"):
                continue
            dest = CACHE.joinpath("scs", *parts)
            data = archive.read(entry)
            if not dest.is_file() or dest.read_bytes() != data:
                dest.parent.mkdir(exist_ok=True, parents=True)
                dest.write_bytes(data)


def build(component, filename, sources):
    library = NATIVE / filename
    inputs = [ROOT / "native" / s for s in sources]
    if not library.is_file() or any(p.stat().st_mtime_ns > library.stat().st_mtime_ns for p in inputs):
        subprocess.run([str(ROOT / "native/build.cmd"), component], cwd=ROOT, check=True)
    if not library.is_file():
        raise RuntimeError(f"Build failed: {library.name}")
    print(filename, sha256(library.read_bytes()).hexdigest())


def setup():
    ensure_models(download=True)
    headers()
    build("capture", "euca_capture.dll", ["session.h", "client.cpp", "capture.cpp"])
    build("plugin", "euca_ets2.dll", ["session.h", "bridge.cpp", "bridge.def"])


if __name__ == "__main__":
    setup()
