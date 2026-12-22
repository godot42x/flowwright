"""Stdlib PNG reader and screenshot diff shared by generic image Actions.

The reader supports 8-bit, non-interlaced PNG (grayscale, RGB, RGBA, gray+alpha) and the
diff reports changed-pixel ratio, worst luminance delta and the changed bounding box.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

SUPPORTED = "8-bit, non-interlaced, grayscale/RGB/RGBA"
_CHANNELS = {0: 1, 2: 3, 4: 2, 6: 4}
_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class ImageError(ValueError):
    """A file this reader will not guess about: the message says which rule it broke."""


@dataclass(frozen=True)
class Image:
    width: int
    height: int
    channels: int
    # Row-major, channels bytes per pixel, alpha last when present.
    pixels: bytes

    @property
    def count(self) -> int:
        return self.width * self.height


@dataclass(frozen=True)
class Box:
    left: int
    top: int
    right: int
    bottom: int

    def __str__(self) -> str:
        return f"({self.left},{self.top})-({self.right},{self.bottom})"


@dataclass(frozen=True)
class Stats:
    mean: float
    maximum: float


@dataclass(frozen=True)
class Diff:
    width: int
    height: int
    changed: int
    total: int
    max_delta: float
    box: Box | None
    left: Stats
    right: Stats

    @property
    def ratio(self) -> float:
        return self.changed / self.total if self.total else 0.0


def _chunks(data: bytes):
    position = len(_SIGNATURE)
    while position < len(data):
        length = struct.unpack(">I", data[position:position + 4])[0]
        kind = data[position + 4:position + 8]
        body = data[position + 8:position + 8 + length]
        yield kind, body
        position += 12 + length
        if kind == b"IEND":
            return


def read_png(path: Path | str) -> Image:
    try:
        raw = Path(path).read_bytes()
    except OSError as error:
        raise ImageError(f"{path}: cannot read PNG: {error}") from error
    return read_png_bytes(raw, str(path))


def read_png_bytes(raw: bytes, label: str = "<png memory>") -> Image:
    if not raw.startswith(_SIGNATURE):
        raise ImageError(f"{label}: not a PNG (signature mismatch)")
    header = None
    compressed = bytearray()
    for kind, body in _chunks(raw):
        if kind == b"IHDR":
            header = body
        elif kind == b"IDAT":
            compressed += body
    if header is None:
        raise ImageError(f"{label}: PNG has no IHDR chunk")
    width, height, depth, color, _, _, interlace = struct.unpack(">IIBBBBB", header)
    if depth != 8 or interlace != 0 or color not in _CHANNELS:
        raise ImageError(
            f"{label}: {depth}-bit color type {color} interlace {interlace}; this reader does {SUPPORTED}")
    channels = _CHANNELS[color]
    stride = width * channels
    try:
        unpacked = zlib.decompress(bytes(compressed))
    except zlib.error as error:
        raise ImageError(f"{label}: PNG image data does not decompress ({error})") from error
    if len(unpacked) != height * (stride + 1):
        raise ImageError(
            f"{label}: PNG image data is {len(unpacked)} bytes, expected {height * (stride + 1)}")
    return Image(width, height, channels, _unfilter(unpacked, height, stride, channels))


def _unfilter(raw: bytes, height: int, stride: int, channels: int) -> bytes:
    out = bytearray(height * stride)
    previous = bytearray(stride)
    position = 0
    for row in range(height):
        filter_kind = raw[position]
        position += 1
        line = bytearray(raw[position:position + stride])
        position += stride
        if filter_kind == 1:
            for index in range(channels, stride):
                line[index] = (line[index] + line[index - channels]) & 0xFF
        elif filter_kind == 2:
            for index in range(stride):
                line[index] = (line[index] + previous[index]) & 0xFF
        elif filter_kind == 3:
            for index in range(stride):
                left = line[index - channels] if index >= channels else 0
                line[index] = (line[index] + ((left + previous[index]) >> 1)) & 0xFF
        elif filter_kind == 4:
            for index in range(stride):
                left = line[index - channels] if index >= channels else 0
                up = previous[index]
                corner = previous[index - channels] if index >= channels else 0
                estimate = left + up - corner
                distance_left = abs(estimate - left)
                distance_up = abs(estimate - up)
                distance_corner = abs(estimate - corner)
                if distance_left <= distance_up and distance_left <= distance_corner:
                    nearest = left
                elif distance_up <= distance_corner:
                    nearest = up
                else:
                    nearest = corner
                line[index] = (line[index] + nearest) & 0xFF
        elif filter_kind != 0:
            raise ImageError(f"PNG row {row} uses unknown filter {filter_kind}")
        out[row * stride:(row + 1) * stride] = line
        previous = line
    return bytes(out)


def _luminance(image: Image, offsets) -> tuple[float, float, int]:
    total = 0.0
    maximum = 0.0
    for index in offsets:
        if image.channels >= 3:
            value = (0.2126 * image.pixels[index]
                     + 0.7152 * image.pixels[index + 1]
                     + 0.0722 * image.pixels[index + 2])
        else:
            value = float(image.pixels[index])
        total += value
        if value > maximum:
            maximum = value
    return total, maximum, image.count


def stats(image: Image) -> Stats:
    total, maximum, count = _luminance(image, range(0, len(image.pixels), image.channels))
    return Stats(total / count if count else 0.0, maximum)


def diff(left: Image, right: Image, threshold: float = 1.0) -> Diff:
    """Pixels count as changed when their luminance differs by more than threshold."""
    if (left.width, left.height) != (right.width, right.height):
        raise ImageError(
            "the two shots have different sizes: "
            f"{left.width}x{left.height} versus {right.width}x{right.height}. "
            "A screenshot's size comes from the window, so pin it (--width/--height) on both sides.")

    left_stats = stats(left)
    right_stats = stats(right)
    if left.pixels == right.pixels:
        return Diff(left.width, left.height, 0, left.count, 0.0, None, left_stats, right_stats)

    channels = left.channels
    changed = 0
    worst = 0.0
    left_edge = left.width
    top_edge = left.height
    right_edge = -1
    bottom_edge = -1
    for y in range(left.height):
        row = y * left.width
        for x in range(left.width):
            index = (row + x) * channels
            if channels >= 3:
                delta = abs(
                    (0.2126 * left.pixels[index] + 0.7152 * left.pixels[index + 1]
                     + 0.0722 * left.pixels[index + 2])
                    - (0.2126 * right.pixels[index] + 0.7152 * right.pixels[index + 1]
                       + 0.0722 * right.pixels[index + 2]))
            else:
                delta = abs(left.pixels[index] - right.pixels[index])
            if delta <= threshold:
                continue
            changed += 1
            if delta > worst:
                worst = delta
            left_edge = min(left_edge, x)
            top_edge = min(top_edge, y)
            right_edge = max(right_edge, x)
            bottom_edge = max(bottom_edge, y)
    box = Box(left_edge, top_edge, right_edge, bottom_edge) if changed else None
    return Diff(left.width, left.height, changed, left.count, worst, box, left_stats, right_stats)


def write_heatmap(path: Path | str, left: Image, right: Image, threshold: float = 1.0) -> None:
    """Write the delta as a grayscale PNG, so a diff can be looked at and not only counted."""
    if (left.width, left.height) != (right.width, right.height):
        raise ImageError("the two shots have different sizes; nothing to draw")
    channels = left.channels
    out = bytearray(left.width * left.height)
    for y in range(left.height):
        row = y * left.width
        for x in range(left.width):
            index = (row + x) * channels
            if channels >= 3:
                delta = abs(
                    (0.2126 * left.pixels[index] + 0.7152 * left.pixels[index + 1]
                     + 0.0722 * left.pixels[index + 2])
                    - (0.2126 * right.pixels[index] + 0.7152 * right.pixels[index + 1]
                       + 0.0722 * right.pixels[index + 2]))
            else:
                delta = abs(left.pixels[index] - right.pixels[index])
            out[row + x] = 0 if delta <= threshold else min(255, int(delta))
    Path(path).write_bytes(_png_gray(left.width, left.height, bytes(out)))


def _png_gray(width: int, height: int, gray: bytes) -> bytes:
    def chunk(kind: bytes, body: bytes) -> bytes:
        return (struct.pack(">I", len(body)) + kind + body
                + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF))

    rows = b"".join(b"\x00" + gray[y * width:(y + 1) * width] for y in range(height))
    return (_SIGNATURE
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 6))
            + chunk(b"IEND", b""))


def describe(result: Diff) -> str:
    left = f"left mean={result.left.mean:.2f} max={result.left.maximum:.0f}"
    right = f"right mean={result.right.mean:.2f} max={result.right.maximum:.0f}"
    if result.changed == 0:
        return f"identical: {result.width}x{result.height}, {left}, {right}"
    share = 100.0 * result.ratio
    return (f"differs: {result.width}x{result.height}, {result.changed} px ({share:.3f}%), "
            f"max={result.max_delta:.1f}, box={result.box}, {left}, {right}")
