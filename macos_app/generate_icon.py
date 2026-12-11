#!/usr/bin/env python3
"""Generates a crisp 1024x1024 broadcast-style app icon PNG (pure stdlib + numpy/zlib)."""
import math
import struct
import zlib
from pathlib import Path
import numpy as np


def encode_png(rgba: np.ndarray) -> bytes:
    h, w, _ = rgba.shape
    raw_rows = b"".join(b"\x00" + rgba[y].tobytes() for y in range(h))
    compressed = zlib.compress(raw_rows, level=6)

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", compressed)
        + chunk(b"IEND", b"")
    )


def write_png(path: Path, rgba: np.ndarray) -> None:
    path.write_bytes(encode_png(rgba))


def write_icns(path: Path) -> None:
    """Write native macOS .icns directly using PNG-based Apple icon OSTypes."""
    entries = [
        (b"icp4", 16),
        (b"icp5", 32),
        (b"icp6", 64),
        (b"ic07", 128),
        (b"ic08", 256),
        (b"ic09", 512),
        (b"ic10", 1024),
        (b"ic11", 32),
        (b"ic12", 64),
        (b"ic13", 256),
        (b"ic14", 512),
    ]
    rendered: dict[int, bytes] = {}
    body = bytearray()
    for ostype, sz in entries:
        if sz not in rendered:
            rendered[sz] = encode_png(make_icon(sz))
        data = rendered[sz]
        body += ostype + struct.pack(">I", len(data) + 8) + data
    icns = b"icns" + struct.pack(">I", len(body) + 8) + bytes(body)
    path.write_bytes(icns)


def make_icon(size: int = 1024) -> np.ndarray:
    y, x = np.mgrid[0:size, 0:size].astype(np.float32)
    nx = (x - size / 2.0) / (size / 2.0)
    ny = (y - size / 2.0) / (size / 2.0)

    # Squircle macOS icon mask
    r_sq = (np.abs(nx) ** 4.2 + np.abs(ny) ** 4.2) ** (1.0 / 4.2)
    mask = np.clip((0.92 - r_sq) * 45.0, 0.0, 1.0)

    # Deep broadcast console gradient background
    bg_r = 10.0 + 14.0 * (1.0 - ny) * 0.5
    bg_g = 15.0 + 22.0 * (1.0 - ny) * 0.5
    bg_b = 26.0 + 36.0 * (1.0 - ny) * 0.5

    # Subtle radial cyan/emerald glow
    dist_c = np.sqrt(nx * nx + ny * ny)
    glow_left = np.exp(-((nx + 0.25) ** 2 + (ny + 0.05) ** 2) * 3.8)
    glow_right = np.exp(-((nx - 0.25) ** 2 + (ny - 0.05) ** 2) * 3.8)

    r = bg_r + glow_left * 18.0 + glow_right * 12.0
    g = bg_g + glow_left * 95.0 + glow_right * 115.0
    b = bg_b + glow_left * 145.0 + glow_right * 85.0

    # Concentric intercom radio rings
    for rad, thick, col in [
        (0.58, 0.018, (56, 189, 248)),
        (0.42, 0.022, (16, 185, 129)),
    ]:
        ring = np.exp(-((dist_c - rad) / thick) ** 2) * 0.85
        r = r * (1 - ring) + col[0] * ring
        g = g * (1 - ring) + col[1] * ring
        b = b * (1 - ring) + col[2] * ring

    # 7-bar audio waveform equalizer in the center
    bar_heights = [0.16, 0.30, 0.44, 0.26, 0.48, 0.32, 0.18]
    for i, bh in enumerate(bar_heights):
        bx = -0.36 + i * 0.12
        bw = 0.036
        in_x = np.clip((bw - np.abs(nx - bx)) * 120.0, 0.0, 1.0)
        in_y = np.clip((bh - np.abs(ny)) * 120.0, 0.0, 1.0)
        bar = in_x * in_y
        # Cyan for Clear-Com left bars, Emerald for LAON right bars
        col = (56, 210, 255) if i < 3 else ((248, 250, 252) if i == 3 else (34, 211, 153))
        r = r * (1 - bar) + col[0] * bar
        g = g * (1 - bar) + col[1] * bar
        b = b * (1 - bar) + col[2] * bar

    # Subtle outer glass border
    border = np.exp(-((r_sq - 0.90) / 0.014) ** 2) * 0.55
    r = r * (1 - border) + 120 * border
    g = g * (1 - border) + 190 * border
    b = b * (1 - border) + 230 * border

    rgba = np.zeros((size, size, 4), dtype=np.uint8)
    rgba[..., 0] = np.clip(r, 0, 255).astype(np.uint8)
    rgba[..., 1] = np.clip(g, 0, 255).astype(np.uint8)
    rgba[..., 2] = np.clip(b, 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(mask * 255.0, 0, 255).astype(np.uint8)
    return rgba


if __name__ == "__main__":
    base = Path(__file__).resolve().parent
    icns_out = base / "AppIcon.icns"
    write_icns(icns_out)
    print(f"Generated {icns_out} ({icns_out.stat().st_size} bytes)")
