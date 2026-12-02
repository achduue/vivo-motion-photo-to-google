#!/usr/bin/env python3
"""Batch-mux same-stem JPG+MP4 live photos into Google Photos-compatible
Motion Photos, using the output structure of PetrVys/MotionPhoto2
(https://github.com/PetrVys/MotionPhoto2).

Why this variant: files built with the plain Google container XMP only
(GCamera:MotionPhoto + Container:Directory) may make Google Photos spin
forever on vivo material. MotionPhoto2 additionally writes
`GCamera:MotionPhotoPresentationTimestampUs=-1`, `Item:Padding` on the
primary item, and a Samsung `SEFH` (mpv3) trailer at EOF, which Google
Photos accepts.

Requirements:
    pip install lxml PyExifTool pillow
    exiftool in PATH
    a checkout of MotionPhoto2 (set MOTIONPHOTO2_DIR or --motionphoto2)

Usage:
    export MOTIONPHOTO2_DIR=/path/to/MotionPhoto2
    python3 mux_v2_motionphoto2.py --src /sdcard/DCIM/Camera --out ./out
"""
from __future__ import annotations

import argparse
import collections
import datetime
import os
import re
import sys
import tempfile

import exiftool

from PIL import Image

SRC_DEFAULT = "/sdcard/DCIM/Camera"
ID_RE = re.compile(rb'"com\.android\.camera\.livephoto"\s*:\s*"([0-9a-f]+)"')


def livephoto_id(path: str) -> str | None:
    with open(path, "rb") as fh:
        fh.seek(max(0, os.path.getsize(path) - 8192))
        found = ID_RE.findall(fh.read())
    return found[-1].decode() if found else None


def strip_mp4_tail(data: bytes) -> bytes:
    """Drop vivo's trailing uuid box (cameralbum / vivo{ JSON)."""
    n = len(data)
    boxes, i = [], 0
    while i + 8 <= n:
        size = int.from_bytes(data[i:i + 4], "big")
        typ = data[i + 4:i + 8]
        if size == 1:
            size = int.from_bytes(data[i + 8:i + 16], "big")
        if size < 8 or i + size > n:
            break
        boxes.append((i, size, typ))
        i += size
    if i != n or not boxes:
        return data
    off, size, typ = boxes[-1]
    if typ == b"uuid" and (b"cameralbum" in data[off:off + size] or b"vivo{" in data[off:off + size]):
        return data[:off]
    return data


def capture_time(jpg: str) -> datetime.datetime:
    exif = Image.open(jpg).getexif()
    raw = exif.get_ifd(0x8769).get(36867)
    try:
        return datetime.datetime.strptime(raw[:19], "%Y:%m:%d %H:%M:%S")
    except Exception:
        m = re.search(r"(\d{13})", os.path.basename(jpg))
        if m:
            tz = datetime.timezone(datetime.timedelta(hours=8))
            return datetime.datetime.fromtimestamp(int(m.group(1)) / 1000, tz).replace(tzinfo=None)
        return datetime.datetime.fromtimestamp(os.path.getmtime(jpg))


def pairs(src: str) -> list[tuple[str, str]]:
    out = []
    for name in sorted(f for f in os.listdir(src) if f.lower().endswith(".jpg")):
        stem = os.path.splitext(name)[0]
        video = os.path.join(src, stem + ".mp4")
        if not os.path.exists(video):
            continue
        a, b = livephoto_id(os.path.join(src, name)), livephoto_id(video)
        if a and b and a == b:
            out.append((os.path.join(src, name), video))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=SRC_DEFAULT)
    ap.add_argument("--out", required=True)
    ap.add_argument("--motionphoto2", default=os.environ.get("MOTIONPHOTO2_DIR", ""))
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    if not args.motionphoto2 or not os.path.isdir(args.motionphoto2):
        sys.exit("set --motionphoto2 / MOTIONPHOTO2_DIR to a MotionPhoto2 checkout")
    sys.path.insert(0, args.motionphoto2)
    from Muxer import Muxer  # type: ignore

    os.makedirs(args.out, exist_ok=True)
    items = pairs(args.src)
    counter: collections.Counter[str] = collections.Counter()
    ok = fail = 0
    with exiftool.ExifToolHelper() as et:
        for jpg, video in items:
            base = capture_time(jpg).strftime("MVIMG_%Y%m%d_%H%M%S")
            k = counter[base]
            counter[base] += 1
            out = os.path.join(args.out, base + (".jpg" if k == 0 else f"_{k}.jpg"))
            if os.path.exists(out):
                ok += 1
                continue
            tmp = tempfile.mktemp(suffix=".mp4", dir="/tmp")
            try:
                with open(tmp, "wb") as fh:
                    fh.write(strip_mp4_tail(open(video, "rb").read()))
                Muxer(jpg, tmp, et, output_fpath=out).mux()
                ok += 1
            except Exception as exc:  # noqa: BLE001
                fail += 1
                print("FAIL", os.path.basename(jpg), str(exc)[:120], flush=True)
            finally:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            if (ok + fail) % 100 == 0:
                print(f"{ok + fail}/{len(items)} ok={ok} fail={fail}", flush=True)
            if args.limit and ok + fail >= args.limit:
                break
    print(f"done ok={ok} fail={fail}")


if __name__ == "__main__":
    main()
