"""Pinned network files. Nothing is downloaded by the live driving loop."""

from __future__ import annotations

import hashlib
from pathlib import Path
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "models"
NATIVE = ROOT / "build"
REVISION = "0f17a9879364c6f410df7ddf990380ad623a4c92"
ORIGIN = (
    f"https://media.githubusercontent.com/media/commaai/openpilot/{REVISION}/selfdrive/modeld/models/"
)
OBJECT_URL = (
    "https://huggingface.co/ETS2LA/ets2-yolo26n/resolve/"
    "c17d591fb1db2cca39600228c073b4e67038eabe/weights/best.onnx"
)
NETWORKS = {
    "ets2.onnx": ("cc79d08d385c5954c15bcbde33b79128fa92b3ff6aa4fa1f9c7265c791e7a196", 9861870),
    "driving_vision.onnx": (
        "ee29ee5bce84d1ce23e9ff381280de9b4e4d96d2934cd751740354884e112c66",
        46877473,
    ),
    "driving_policy.onnx": (
        "78477124cbf3ffe30fa951ebada8410b43c4242c6054584d656f1d329b067e15",
        14060847,
    ),
}


def verified(path: Path) -> bool:
    digest, size = NETWORKS[path.name]
    if not path.is_file() or path.stat().st_size != size:
        return False
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == digest


def ensure_models(download=False, *, report=None, cancelled=None):
    for index, (name, (digest, size)) in enumerate(NETWORKS.items(), 1):
        if cancelled and cancelled():
            raise InterruptedError("已停止准备")
        path = MODELS / name
        if verified(path):
            continue
        if not download:
            raise RuntimeError(f"模型缺失或校验失败，请在设置中选择配置游戏以恢复 {name}")
        if report:
            report(f"正在下载视觉模型 {index} / {len(NETWORKS)}，请保持联网")
        print("Fetching", name, flush=True)
        MODELS.mkdir(exist_ok=True)
        tmp = None
        try:
            url = OBJECT_URL if name == "ets2.onnx" else ORIGIN + name
            with urllib.request.urlopen(url, timeout=15 if cancelled else 60) as response:
                if not response.geturl().startswith("https://"):
                    raise ValueError("Unexpected download protocol")
                with tempfile.NamedTemporaryFile(dir=MODELS, delete=False) as f:
                    tmp = Path(f.name)
                    sha = hashlib.sha256()
                    while chunk := response.read(1024 * 256):
                        if cancelled and cancelled():
                            raise InterruptedError("已停止准备")
                        if f.tell() + len(chunk) > size:
                            raise ValueError("Invalid model size")
                        sha.update(chunk)
                        f.write(chunk)
                    if f.tell() != size or sha.hexdigest() != digest:
                        raise ValueError("Invalid model hash")
            tmp.replace(path)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)


if __name__ == "__main__":
    ensure_models(download=True)
    print("Verified all three networks.")
