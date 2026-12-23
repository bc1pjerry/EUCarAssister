"""Optional standalone cab-display plugin. The capture and telemetry DLLs stay untouched."""

from hashlib import sha256
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

from .assets import ROOT, NATIVE
from .bootstrap import CACHE, headers

REV = "c3fcafdc10146beb5919319d0683e44e3c30d537"
HASH = "cdcb160f734d81bd4d235dfea79e3f5a661c8ef0ab74fa814272aa5449069034"
URL = f"https://codeload.github.com/TsudaKageyu/minhook/zip/{REV}"


def dependency():
    CACHE.mkdir(exist_ok=True)
    archive = CACHE / "minhook-1.3.4.zip"
    if not archive.exists():
        with urlopen(URL, timeout=45) as response:
            if not response.geturl().startswith("https://codeload.github.com/"):
                raise ValueError("Unexpected dependency redirect")
            data = response.read(2 * 1024 * 1024)
        if sha256(data).hexdigest() != HASH:
            raise ValueError("Invalid MinHook archive")
        with archive.open("xb") as out:
            out.write(data)
    if sha256(archive.read_bytes()).hexdigest() != HASH:
        raise ValueError("MinHook cache does not match the pinned source")
    with ZipFile(archive) as bundle:
        for entry in bundle.namelist():
            if not entry.startswith(f"minhook-{REV}/"):
                continue
            name = entry.split("/", 1)[-1]
            if name == "LICENSE.txt":
                dest = ROOT / "native" / "MINHOOK_LICENSE.txt"
            elif name.startswith(("include/", "src/")) and name.endswith((".h", ".c")):
                if ".." in Path(name).parts:
                    raise ValueError("Invalid archive member")
                dest = CACHE / "minhook" / name
            else:
                continue
            value = bundle.read(entry)
            dest.parent.mkdir(exist_ok=True, parents=True)
            if not dest.exists() or dest.read_bytes() != value:
                dest.write_bytes(value)


def build():
    headers()
    dependency()
    NATIVE.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=NATIVE) as temp:
        run([str(ROOT / "native/build_screen.cmd"), temp], cwd=ROOT, check=True)
        built = Path(temp) / "euca_screen.dll"
        dest = NATIVE / built.name
        built.replace(dest)
    print(dest.name, sha256(dest.read_bytes()).hexdigest())


if __name__ == "__main__":
    build()
