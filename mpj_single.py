#!/usr/bin/env python3
"""Clean single-file motion photos that were rewritten by vivo.

vivo's gallery can re-save a standard Motion Photo and append its own ``uuid``
box to the embedded clip, which makes Google Photos fail. This script removes
that box, trims anything after the valid MP4 boxes and updates the
``MotionPhoto`` length in the XMP packet. Pixels and EXIF are untouched.

Usage:
    python3 mpj_single.py SRC_DIR OUT_DIR --list FILES.txt [--limit N] [--dry-run]
"""
from __future__ import annotations

import argparse
import os
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import mpj  # noqa: E402  (local module)


def parse_items(packet: bytes):
    """Return [(semantic, length)] from a Container:Directory packet."""
    import xml.etree.ElementTree as ET

    text = packet.decode("utf-8", "replace")
    root = ET.fromstring(text[text.find("<"):])
    items = []
    for item in root.iter("{%s}Item" % mpj.NS["Container"]):
        semantic = item.get("{%s}Semantic" % mpj.NS["Item"])
        length = item.get("{%s}Length" % mpj.NS["Item"])
        items.append((semantic, int(length) if length and length.isdigit() else 0))
    return items


def build_packet(packet: bytes, video_len: int) -> bytes:
    import xml.etree.ElementTree as ET

    for prefix, uri in list(mpj.NS.items()) + list(mpj.EXTRA_NS.items()):
        ET.register_namespace(prefix, uri)
    text = packet.decode("utf-8", "replace")
    root = ET.fromstring(text[text.find("<"):])
    rdf = root.find("rdf:RDF", mpj.NS)
    desc = rdf.find("rdf:Description", mpj.NS)

    camera = mpj.NS["GCamera"]
    desc.set("{%s}MotionPhoto" % camera, "1")
    desc.set("{%s}MotionPhotoVersion" % camera, "1")
    if desc.get("{%s}MotionPhotoPresentationTimestampUs" % camera) is None:
        desc.set("{%s}MotionPhotoPresentationTimestampUs" % camera, "0")
    for item in root.iter("{%s}Item" % mpj.NS["Container"]):
        if item.get("{%s}Semantic" % mpj.NS["Item"]) == "MotionPhoto":
            item.set("{%s}Length" % mpj.NS["Item"], str(video_len))

    body = ET.tostring(root, encoding="unicode")
    body = re.sub(r"^<\?xml[^>]*\?>", "", body)
    packet = ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>'
              + body + '<?xpacket end="w"?>')
    return packet.encode("utf-8")


def mp4_boxes(handle, start: int, size: int):
    """Return the leading run of valid top-level MP4 boxes."""
    boxes, pos = [], start
    while pos + 8 <= size:
        handle.seek(pos)
        header = handle.read(16)
        if len(header) < 8:
            break
        length = int.from_bytes(header[:4], "big")
        kind = header[4:8]
        if kind not in mpj.MP4_BOXES:
            break
        if length == 1:
            if len(header) < 16:
                break
            length = int.from_bytes(header[8:16], "big")
        if length < 8 or pos + length > size:
            break
        boxes.append((pos, length, kind))
        pos += length
    return boxes


def process(src: str, out: str, dry: bool = False):
    size = os.path.getsize(src)
    handle = open(src, "rb")
    try:
        head = handle.read(131072)
        xmp_start, xmp_end = mpj.find_xmp(head)
        if xmp_start is None:
            raise ValueError("no XMP packet")
        packet = head[xmp_start + 4 + len(mpj.XMP_HEADER):xmp_end]
        items = parse_items(packet)
        video_len = next(length for semantic, length in items if semantic == "MotionPhoto")
        video_start = size - video_len

        boxes = mp4_boxes(handle, video_start, size)
        if not boxes:
            raise ValueError("cannot parse the appended clip")
        video_end = boxes[-1][0] + boxes[-1][1]
        offset, length, kind = boxes[-1]
        handle.seek(offset)
        payload = handle.read(min(length, 4096))
        if kind == b"uuid" and (b"cameralbum" in payload or b"vivo{" in payload):
            video_end = offset
        video_len = video_end - video_start

        new_packet = build_packet(packet, video_len)
        app1 = (b"\xff\xe1" + struct.pack(">H", len(new_packet) + 2 + len(mpj.XMP_HEADER))
                + mpj.XMP_HEADER + new_packet)
        if len(app1) > 65535:
            raise ValueError("XMP packet too large")
        if dry:
            return

        handle.seek(xmp_end)
        middle = handle.read(video_start - xmp_end)
        handle.seek(video_start)
        video = handle.read(video_len)
    finally:
        handle.close()

    with open(out, "wb") as target:
        target.write(head[:xmp_start])
        target.write(app1)
        target.write(middle)
        target.write(video)

    try:
        os.utime(out, (os.stat(src).st_atime, os.stat(src).st_mtime))
    except OSError:
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", help="directory with single-file motion photos")
    parser.add_argument("out", help="output directory")
    parser.add_argument("--list", required=True, help="file with one basename per line")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true",
                        help="only report files that cannot be processed")
    args = parser.parse_args()

    with open(args.list, encoding="utf-8") as handle:
        names = [line.strip() for line in handle if line.strip()]

    if args.dry_run:
        broken = []
        for name in names:
            try:
                process(os.path.join(args.src, name), "", dry=True)
            except Exception as exc:  # noqa: BLE001
                broken.append((name, str(exc)[:60]))
        print(f"dry run: {len(broken)} problem(s) out of {len(names)}")
        for name, reason in broken[:20]:
            print(f"  {name}: {reason}")
        return

    os.makedirs(args.out, exist_ok=True)
    done, skipped = 0, 0
    for name in names:
        target = os.path.join(args.out, name)
        if os.path.exists(target):
            skipped += 1
            continue
        try:
            process(os.path.join(args.src, name), target)
            done += 1
        except Exception as exc:  # noqa: BLE001
            print(f"FAIL {name}: {str(exc)[:100]}", flush=True)
    print(f"done: ok={done} skipped={skipped}")


if __name__ == "__main__":
    main()
