"""Clean-room SolidWorks container reader (MIT).

Supports:
1. Pre-2015 Microsoft OLE2 / Compound File Binary (CFB) containers via `olefile`.
2. SolidWorks 2015+ proprietary block-stream containers using `14 00 06 00 08 00`
   block markers, rotated/nibble-swapped stream names, and raw DEFLATE payloads.
"""

from __future__ import annotations

import io
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import olefile

OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
BLOCK_MARKER = b"\x14\x00\x06\x00\x08\x00"
BLOCK_HEADER_LEN = 26


class ContainerError(Exception):
    """Raised when the input is not a recognized SolidWorks container."""


@dataclass
class Blob:
    """A decoded named stream extracted from a SolidWorks document."""

    name: str
    data: bytes
    origin: str  # "cfb" | "block"
    offset: int | None = None


@dataclass
class Container:
    """Normalized view over a SolidWorks file's internal streams."""

    filename: str
    kind: str  # "cfb" | "block"
    blobs: list[Blob] = field(default_factory=list)
    file_size: int = 0
    _index: dict[str, Blob] = field(default_factory=dict, init=False, repr=False)

    def __post_init__(self) -> None:
        self._index = {b.name: b for b in self.blobs}

    def get(self, name: str) -> Blob | None:
        return self._index.get(name)


def _rotate_left_bytes(raw: bytes, shift: int) -> bytes:
    """Decode SolidWorks 2015+ obfuscated stream names using per-byte bit rotation."""
    k = shift & 7
    if k == 0:
        return raw
    return bytes(((b << k) & 0xFF) | (b >> (8 - k)) for b in raw)


def _detect_name_shift(data: bytes) -> int:
    if len(data) >= 8 and data[4:7] == b"\x00\x00\x00" and data[7] != 0:
        return data[7]
    return 4


def _decode_block_payload(raw_body: bytes, uncompressed_size: int) -> bytes | None:
    """Decode a block stream payload (raw DEFLATE, zlib-wrapped, or uncompressed)."""
    if len(raw_body) == uncompressed_size:
        try:
            dec = zlib.decompress(raw_body, wbits=-15)
            if len(dec) == uncompressed_size:
                return dec
        except zlib.error:
            pass
        return raw_body

    for wbits in (-15, 15):
        try:
            dec = zlib.decompress(raw_body, wbits=wbits)
            if len(dec) == uncompressed_size or uncompressed_size == 0:
                return dec
        except zlib.error:
            continue
    return None


def _read_block_container(data: bytes, filename: str) -> Container:
    shift = _detect_name_shift(data)
    blobs: list[Blob] = []
    seen_names: set[str] = set()
    pos = data.find(BLOCK_MARKER)

    while pos != -1:
        if pos + BLOCK_HEADER_LEN <= len(data):
            _checksum, v1, comp_sz, uncomp_sz, name_len = struct.unpack_from(
                "<IIIII", data, pos + len(BLOCK_MARKER)
            )
            # Distinguish index/cache directory entries from data blocks:
            # directory entries satisfy v1 == 2 * uncomp_sz and comp_sz == uncomp_sz // 2
            is_dir_entry = uncomp_sz != 0 and v1 == 2 * uncomp_sz and comp_sz == uncomp_sz // 2
            if not is_dir_entry and 1 <= name_len <= 512:
                name_start = pos + BLOCK_HEADER_LEN
                body_start = name_start + name_len
                body_end = body_start + comp_sz
                if body_end <= len(data):
                    raw_name = data[name_start:body_start]
                    decoded_name = _rotate_left_bytes(raw_name, shift).decode(
                        "utf-8", errors="replace"
                    )
                    # Filter plausible stream names (ASCII printable path)
                    if all(32 <= ord(ch) < 127 for ch in decoded_name):
                        raw_body = data[body_start:body_end]
                        payload = _decode_block_payload(raw_body, uncomp_sz)
                        if payload is not None and decoded_name not in seen_names:
                            seen_names.add(decoded_name)
                            blobs.append(
                                Blob(
                                    name=decoded_name,
                                    data=payload,
                                    origin="block",
                                    offset=pos,
                                )
                            )
                            pos = data.find(BLOCK_MARKER, body_end)
                            continue
        pos = data.find(BLOCK_MARKER, pos + len(BLOCK_MARKER))

    if not blobs:
        raise ContainerError(f"{filename}: block markers found, but no valid data blocks decoded")
    return Container(filename=filename, kind="block", blobs=blobs, file_size=len(data))


def _read_cfb_container(data: bytes, filename: str) -> Container:
    blobs: list[Blob] = []
    with olefile.OleFileIO(io.BytesIO(data)) as ole:
        for parts in ole.listdir(streams=True, storages=False):
            name = "/".join(parts)
            with ole.openstream(parts) as stream:
                blobs.append(Blob(name=name, data=stream.read(), origin="cfb"))
    return Container(filename=filename, kind="cfb", blobs=blobs, file_size=len(data))


def parse_container_bytes(data: bytes, filename: str = "memory.sldprt") -> Container:
    """Parse a SolidWorks .sldprt / .sldasm / .slddrw file from raw bytes."""
    if data.startswith(OLE2_MAGIC):
        return _read_cfb_container(data, filename)
    if BLOCK_MARKER in data[:8192] or BLOCK_MARKER in data:
        return _read_block_container(data, filename)
    raise ContainerError(
        f"{filename}: unrecognized SolidWorks format (header: {data[:16].hex(' ')})"
    )


def open_container(path: str | Path) -> Container:
    """Open and decode a SolidWorks file from disk."""
    p = Path(path)
    return parse_container_bytes(p.read_bytes(), filename=p.name)
