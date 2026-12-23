"""Local ETS2 node identifiers in the same order as the mobile atlas rows."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import struct
import tempfile


# Little endian: magic, format, row count, SHA-256 of the compressed atlas,
# then one uint64 UID per row, then SHA-256 of the header and UID table.
_MAGIC = b"EGNODES\0"
# Format 2 requires directed prefab geometry in the paired atlas. Old portable
# installations will regenerate the pair through the existing setup checks.
_VERSION = 2
_HEADER = struct.Struct("<8sII32s")
_NODE = struct.Struct("<Q")
_HEX = re.compile(r"[0-9a-fA-F]{1,16}")
_LIMIT = 1_000_000


def index_path(archive: Path) -> Path:
    return archive.with_suffix("").with_suffix(".nodes")


def lane_path(archive: Path) -> Path:
    return archive.with_suffix("").with_suffix(".lanes")


def _digest(archive):
    with archive.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def write_index(archive: Path, ids: dict[str, int]) -> None:
    """Write beside a staged atlas. Parser BigInts are hex even for digits-only strings."""
    if not 0 < len(ids) <= _LIMIT:
        raise ValueError("地图节点数量超出支持范围")
    table = bytearray(_HEADER.size + _NODE.size * len(ids))
    _HEADER.pack_into(table, 0, _MAGIC, _VERSION, len(ids), _digest(archive))
    seen = set()
    for i, (token, row) in enumerate(ids.items()):
        if row != i or not isinstance(token, str) or not _HEX.fullmatch(token):
            raise ValueError("地图节点标识或行号异常")
        uid = int(token, 16)
        if uid in seen:
            raise ValueError("地图节点标识重复")
        seen.add(uid)
        _NODE.pack_into(table, _HEADER.size + i * _NODE.size, uid)
    with index_path(archive).open("xb") as stream:
        stream.write(table)
        stream.write(hashlib.sha256(table).digest())


def load_index(archive: Path, data: bytes | None = None) -> dict[int, int] | None:
    """Bind to the exact atlas snapshot, without inflating or reparsing its JSON."""
    try:
        path = index_path(archive)
        if path.is_symlink() or not path.is_file():
            return None
        with path.open("rb") as stream:
            header = stream.read(_HEADER.size)
            magic, version, count, expected = _HEADER.unpack(header)
            if magic != _MAGIC or version != _VERSION or not 0 < count <= _LIMIT:
                return None
            table = stream.read(count * _NODE.size)
            if len(table) != count * _NODE.size:
                return None
            checksum = hashlib.sha256(header)
            checksum.update(table)
            if stream.read(checksum.digest_size + 1) != checksum.digest():
                return None
        actual = _digest(archive) if data is None else hashlib.sha256(data).digest()
        if actual != expected:
            return None
        rows = {uid: i for i, (uid,) in enumerate(_NODE.iter_unpack(table))}
        return rows if len(rows) == count else None
    except (OSError, struct.error):
        return None


def publish_map(source: Path, target: Path) -> None:
    """Publish the atlas last. Readers reject mismatched snapshots during the swap."""
    files = [(index_path(source), index_path(target)), (lane_path(source), lane_path(target)),
             (source, target)]
    if source == target or any(pending.is_symlink() or not pending.is_file() or current.is_symlink()
                               for pending, current in files):
        raise ValueError("地图索引路径异常")
    with tempfile.TemporaryDirectory(dir=target.parent) as directory:
        swaps = []
        try:
            for pending, current in files:
                previous = Path(directory) / current.name
                if current.is_file():
                    current.replace(previous)
                swaps.append((pending, current, previous))
                pending.replace(current)
        except OSError:
            for pending, current, previous in reversed(swaps):
                if not pending.exists() and current.is_file():
                    current.replace(pending)
                if previous.is_file():
                    previous.replace(current)
            raise
