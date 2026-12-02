#!/usr/bin/env python3
"""Merge vivo/iQOO dual-file live photos into Android Motion Photos.

This is the self-contained path: no external tools, no third-party packages.
It writes a plain Motion Photo container (``Primary + [GainMap] + MotionPhoto``).

Pairing, layout parsing and validation are described in ``docs/format-notes.md``.

Usage:
    python3 mpj.py SRC_DIR OUT_DIR [--list FILE] [--limit N]

The source directory is only read; output files that already exist are skipped,
so the command is safe to re-run.
"""
from __future__ import annotations

import argparse
import os
import re
import struct
import sys

NS = {
    "x": "adobe:ns:meta/",
    "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
    "GCamera": "http://ns.google.com/photos/1.0/camera/",
    "Container": "http://ns.google.com/photos/1.0/container/",
    "Item": "http://ns.google.com/photos/1.0/container/item/",
}
EXTRA_NS = {
    "hdrgm": "http://ns.adobe.com/hdr-gain-map/1.0/",
    "OpCamera": "http://ns.oplus.com/photos/1.0/camera/",
    "VCamera": "http://ns.vivo.com/photos/1.0/camera/",
    "crs": "http://ns.adobe.com/camera-raw-settings/1.0/",
    "aux": "http://ns.adobe.com/exif/1.0/aux/",
}
XMP_HEADER = b"http://ns.adobe.com/xap/1.0/\x00"
LIVEPHOTO_ID = re.compile(rb'"com\.android\.camera\.livephoto"\s*:\s*"([0-9a-f]+)"')
VENDOR_TAIL = (b"streamdata", b"DEGS", b"\x00\x00\x01", b"vivo{", b"cameralbum")
MP4_BOXES = {b"ftyp", b"moov", b"mdat", b"free", b"wide", b"styp", b"sidx",
             b"meta", b"uuid", b"skip", b"pdin", b"emsg", b"udta"}


# --------------------------------------------------------------------------- JPEG

def jpeg_segments(data: bytes, start: int = 0):
    """Return (segments, sos_offset) for the JPEG beginning at ``start``."""
    segments, pos, end = [], start + 2, len(data)
    while pos + 3 < end:
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        if marker in (0xD9, 0xDA):
            if marker == 0xDA:
                length = struct.unpack(">H", data[pos + 2:pos + 4])[0]
                segments.append((pos, pos + 2 + length, marker))
                return segments, pos
            return segments, -1
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:
            pos += 2
            continue
        length = struct.unpack(">H", data[pos + 2:pos + 4])[0]
        if length < 2:
            break
        segments.append((pos, pos + 2 + length, marker))
        pos += 2 + length
    return segments, -1


def jpeg_length_at(data: bytes, start: int) -> int:
    """Length of the JPEG that starts at ``start`` (up to and including EOI)."""
    if data[start:start + 2] != b"\xff\xd8":
        return 0
    segments, sos = jpeg_segments(data, start)
    if sos < 0:
        return 0
    pos = sos + 2 + struct.unpack(">H", data[sos + 2:sos + 4])[0] - 2
    end = len(data)
    while pos + 1 < end:
        if data[pos] == 0xFF:
            marker = data[pos + 1]
            if marker == 0xD9:
                return pos + 2 - start
            if marker == 0x00 or 0xD0 <= marker <= 0xD7:
                pos += 2
                continue
            pos += 1
            continue
        pos += 1
    return 0


def find_xmp(data: bytes):
    """Return (segment_start, segment_end) of the XMP APP1, or (None, None)."""
    segments, _ = jpeg_segments(data)
    for start, end, marker in segments:
        if marker == 0xE1 and data[start + 4:start + 4 + len(XMP_HEADER)] == XMP_HEADER:
            return start, end
    return None, None


# --------------------------------------------------------------------------- XMP

def build_packet(existing: bytes | None, gain_map_len: int, video_len: int,
                 padding: int) -> bytes:
    """Build the Motion Photo XMP packet, extending ``existing`` when given."""
    import xml.etree.ElementTree as ET

    for prefix, uri in list(NS.items()) + list(EXTRA_NS.items()):
        ET.register_namespace(prefix, uri)

    if existing is not None:
        text = existing.decode("utf-8", "replace")
        root = ET.fromstring(text[text.find("<"):])
        rdf = root.find("rdf:RDF", NS)
        desc = rdf.find("rdf:Description", NS)
        if desc is None:
            desc = ET.SubElement(rdf, "{%s}Description" % NS["rdf"])
        desc.set("{%s}about" % NS["rdf"], "")
    else:
        root = ET.Element("{%s}xmpmeta" % NS["x"])
        rdf = ET.SubElement(root, "{%s}RDF" % NS["rdf"])
        desc = ET.SubElement(rdf, "{%s}Description" % NS["rdf"])
        desc.set("{%s}about" % NS["rdf"], "")

    camera = NS["GCamera"]
    desc.set("{%s}MotionPhoto" % camera, "1")
    desc.set("{%s}MotionPhotoVersion" % camera, "1")
    desc.set("{%s}MotionPhotoPresentationTimestampUs" % camera, "0")

    old_dir = desc.find("Container:Directory", NS)
    if old_dir is not None:
        desc.remove(old_dir)
    directory = ET.SubElement(desc, "{%s}Directory" % NS["Container"])
    seq = ET.SubElement(directory, "{%s}Seq" % NS["rdf"])

    def add_item(mime: str, semantic: str, length: int, pad: int | None = None):
        li = ET.SubElement(seq, "{%s}li" % NS["rdf"])
        li.set("{%s}parseType" % NS["rdf"], "Resource")
        item = ET.SubElement(li, "{%s}Item" % NS["Container"])
        item.set("{%s}Mime" % NS["Item"], mime)
        item.set("{%s}Semantic" % NS["Item"], semantic)
        item.set("{%s}Length" % NS["Item"], str(length))
        if pad:
            item.set("{%s}Padding" % NS["Item"], str(pad))

    add_item("image/jpeg", "Primary", 0, padding)
    if gain_map_len:
        add_item("image/jpeg", "GainMap", gain_map_len)
    add_item("video/mp4", "MotionPhoto", video_len)

    body = ET.tostring(root, encoding="unicode")
    body = re.sub(r"^<\?xml[^>]*\?>", "", body)
    packet = ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>'
              + body + '<?xpacket end="w"?>')
    return packet.encode("utf-8")


# --------------------------------------------------------------------------- MP4

def clean_clip(data: bytes) -> bytes:
    """Drop a trailing vendor ``uuid`` box from an MP4 clip."""
    end = len(data)
    boxes, pos = [], 0
    while pos + 8 <= end:
        size = int.from_bytes(data[pos:pos + 4], "big")
        kind = data[pos + 4:pos + 8]
        if size == 1:
            size = int.from_bytes(data[pos + 8:pos + 16], "big")
        if size < 8 or pos + size > end:
            break
        boxes.append((pos, size, kind))
        pos += size
    if pos != end:
        raise ValueError("unexpected trailing bytes in the clip")
    offset, size, kind = boxes[-1]
    payload = data[offset:offset + size]
    if kind == b"uuid" and (b"cameralbum" in payload or b"vivo{" in payload):
        return data[:offset]
    return data


# ----------------------------------------------------------------------- convert

def livephoto_id(path: str) -> str | None:
    with open(path, "rb") as handle:
        handle.seek(max(0, os.path.getsize(path) - 8192))
        found = LIVEPHOTO_ID.findall(handle.read())
    return found[-1].decode() if found else None


def convert(jpg_path: str, mp4_path: str, out_path: str) -> None:
    photo_id, clip_id = livephoto_id(jpg_path), livephoto_id(mp4_path)
    if photo_id and clip_id:
        if photo_id != clip_id:
            raise ValueError("live photo ids differ")
    else:
        tail = open(mp4_path, "rb").read()[-8192:]
        if b"vivo{" not in tail and b"cameralbum" not in tail:
            raise ValueError("no live photo id")

    jpeg = open(jpg_path, "rb").read()
    clip = open(mp4_path, "rb").read()

    primary_len = jpeg_length_at(jpeg, 0)
    if primary_len <= 0:
        raise ValueError("cannot parse the primary image")

    gain_start = None
    for offset in range(0, 33):
        if jpeg[primary_len + offset:primary_len + offset + 2] == b"\xff\xd8":
            gain_start = primary_len + offset
            break
    padding = (gain_start - primary_len) if gain_start else 0
    gain_len = jpeg_length_at(jpeg, gain_start) if gain_start else 0
    content_end = (gain_start + gain_len) if gain_start else primary_len

    xmp_start, xmp_end = find_xmp(jpeg)
    junk = len(jpeg) - content_end
    if junk < 0:
        raise ValueError("inconsistent layout")
    if junk > 8192 and not jpeg[content_end:].startswith(VENDOR_TAIL):
        raise ValueError(f"suspicious trailing data: {junk} bytes")

    video = clean_clip(clip)
    packet = build_packet(jpeg[xmp_start + 4 + len(XMP_HEADER):xmp_end]
                          if xmp_start is not None else None,
                          gain_len, len(video), padding)
    if len(packet) + 2 + len(XMP_HEADER) > 65535:
        raise ValueError("XMP packet too large")

    app1 = (b"\xff\xe1" + struct.pack(">H", len(packet) + 2 + len(XMP_HEADER))
            + XMP_HEADER + packet)
    if xmp_start is not None:
        merged = jpeg[:xmp_start] + app1 + jpeg[xmp_end:content_end] + video
    else:
        insert = _exif_end(jpeg)
        merged = jpeg[:insert] + app1 + jpeg[insert:content_end] + video

    with open(out_path, "wb") as handle:
        handle.write(merged)


def _exif_end(jpeg: bytes) -> int:
    """Offset right after the Exif APP1, or 2 when there is none."""
    segments, _ = jpeg_segments(jpeg)
    for start, end, marker in segments:
        if marker == 0xE1 and jpeg[start + 4:start + 10] == b"Exif\x00\x00":
            return end
    return 2


def pairs(src: str) -> list[tuple[str, str]]:
    names = sorted(name for name in os.listdir(src) if name.lower().endswith(".jpg"))
    result = []
    for name in names:
        stem = os.path.splitext(name)[0]
        clip = os.path.join(src, stem + ".mp4")
        jpeg = os.path.join(src, name)
        if os.path.exists(clip):
            result.append((jpeg, clip))
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", help="directory containing live photo pairs")
    parser.add_argument("out", help="output directory")
    parser.add_argument("--list", default="", help="only process names listed in this file")
    parser.add_argument("--limit", type=int, default=0, help="stop after N files")
    args = parser.parse_args()

    os.makedirs(args.out, exist_ok=True)
    wanted = None
    if args.list:
        with open(args.list, encoding="utf-8") as handle:
            wanted = {line.strip() for line in handle if line.strip()}

    done = skipped = 0
    errors: dict[str, int] = {}
    for jpeg, clip in pairs(args.src):
        if wanted is not None and os.path.basename(jpeg) not in wanted:
            continue
        target = os.path.join(args.out, os.path.basename(jpeg))
        if os.path.exists(target):
            skipped += 1
            continue
        try:
            convert(jpeg, clip, target)
            done += 1
        except Exception as exc:  # noqa: BLE001 - reported per file
            key = str(exc)[:60]
            errors[key] = errors.get(key, 0) + 1
        if (done + sum(errors.values())) % 200 == 0:
            print(f"{done + sum(errors.values())} files, ok={done}", flush=True)
        if args.limit and done + sum(errors.values()) >= args.limit:
            break

    print(f"done: ok={done} skipped={skipped}")
    for reason, count in errors.items():
        print(f"  skipped {count}: {reason}")


if __name__ == "__main__":
    main()
