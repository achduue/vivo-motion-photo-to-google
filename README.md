# vivo-motion-photo-to-google

Convert **vivo / iQOO dual-file live photos** (`IMG_xxx.jpg` + `IMG_xxx.mp4`) into
**single-file Android Motion Photos** that Google Photos can play.

The scripts are format-level tools: they read a directory, pair JPEG/MP4 files by
vivo's private capture id, strip vendor-private trailers, and write a standard
Motion Photo container. Nothing is re-encoded.

```
IMG_20251026_143752.jpg  ┐
IMG_20251026_143752.mp4  ┴──►  MVIMG_20251026_143752.jpg   (still + 2–3 s clip)
```

---

## Why this exists

vivo cameras store a live photo as **two sibling files** with no standard link
between them. The only thing that ties the pair together is a private id inside a
JSON blob appended to both files:

```
"com.android.camera.livephoto": "<id>"
```

Consequences:

* upload the JPEG alone → Google Photos shows a still image;
* append the MP4 naively → Google Photos often shows a spinner forever;
* delete the MP4 → the motion is gone.

The Android Motion Photo format is a **single file**: a JPEG with a short video
appended and `Container:Directory` XMP describing the layout. This project builds
that container from vivo pairs.

## Format pitfalls

| # | Pitfall | Effect | Handling |
|---|---|---|---|
| 1 | JPEG carries a vendor `streamdata` / `DEGS` block after the image data | video offset is miscalculated | drop it |
| 2 | MP4 ends with a vendor `uuid` box (`cameralbum`, `vivoMediaExtInfo`, JSON) | **Google Photos spins**, vivo gallery still plays | strip the box |
| 3 | many pairs have **no standard XMP at all** | parsers skip the file | generate the packet |
| 4 | Ultra HDR: a gain-map JPEG follows the primary image (0–32 bytes of padding in between) | wrong video offset, corrupt file | parse the physical layout |
| 5 | container XMP alone is not always enough | Google Photos may still spin | use the Samsung-style trailer (below) |
| 6 | edited/saved copies lose the id | pair cannot be matched | fall back to same stem + vendor marker on the clip |

## Recommended pipeline

Files written in the layout produced by
[MotionPhoto2](https://github.com/PetrVys/MotionPhoto2) are recognised by Google
Photos:

* `GCamera:MotionPhoto=1`, `GCamera:MotionPhotoVersion=1`,
  `GCamera:MotionPhotoPresentationTimestampUs=-1`
* `Container:Directory` = `Primary(image/jpeg, Length=0, Padding=24)` +
  `MotionPhoto(video/mp4, Length=…)`
* a Samsung `SEFH` (`mpv3`) trailer at EOF
* the appended clip has vivo's `uuid` box removed first

### Install

```bash
python3 -m pip install lxml PyExifTool pillow   # plus exiftool on PATH
git clone https://github.com/PetrVys/MotionPhoto2.git
```

### Run

```bash
export MOTIONPHOTO2_DIR=$PWD/MotionPhoto2
python3 mux_v2_motionphoto2.py --src /path/to/DCIM/Camera --out ./out
```

Options: `--limit N` for a trial run, `--motionphoto2 DIR` instead of the env var.
Existing output files are skipped, so the command is resumable.

## Self-contained merger

`mpj.py` needs nothing but the standard library and writes a plain Android Motion
Photo container (`Primary + [GainMap] + MotionPhoto`, no Samsung trailer):

```bash
python3 mpj.py /path/to/DCIM/Camera ./out
```

Use it for local players or libraries that parse the Google container directly;
some devices' Google Photos build still refuses these files.

## Cleaning already-merged files

`mpj_single.py` handles single-file motion photos that were later rewritten by
vivo (for example saved from the vivo gallery): it drops the appended `uuid` box
and fixes the `MotionPhoto` length in XMP.

```bash
python3 mpj_single.py /path/to/dir ./out --list files.txt
```

## Output naming

Motion Photo writers are advised to put `MP` in the filename; Pixel uses
`MVIMG_YYYYMMDD_HHMMSS.jpg`. All scripts derive the name from EXIF
`DateTimeOriginal` and add `_1`, `_2` on same-second collisions.

## Validation

All scripts only read the source directory. After a run, check:

1. `primary_length + padding + gain_map + video_length == file_size`;
2. at `file_size - video_length` the bytes start with an MP4 `ftyp` box;
3. the tail no longer contains `cameralbum` / `vivo{`; MotionPhoto2 output ends
   with `SEFT`;
4. extracting the appended video plays in `ffprobe` / any player.

`docs/format-notes.md` documents the byte layout used by the parsers.

## Compatibility

| Target | `mux_v2_motionphoto2.py` | `mpj.py` |
|---|---|---|
| Google Photos | works | may not play |
| vivo gallery | inconsistent | inconsistent |
| Immich / spec readers | works | works |

Motion Photo support differs between OS versions and gallery apps; the
MotionPhoto2-style container is the most portable choice for Google Photos.

## Limitations

* no re-encoding: clips keep their original codec/colour range (full-range
  `yuvj420p` may look black in some desktop players);
* Ultra HDR gain maps are preserved bit-exactly but Google Photos' HDR handling
  for JPEG motion photos is limited by the platform;
* pairing relies on vivo's private id; pairs edited by third-party apps can lose
  it and are skipped unless the fallback matches;
* no iCloud/Apple Live Photo support — see MotionPhoto2 and live-photo-box.

## Credits

* [PetrVys/MotionPhoto2](https://github.com/PetrVys/MotionPhoto2) — container and
  trailer layout used by `mux_v2_motionphoto2.py`
* [duruonanni/motion-photo-bridge](https://github.com/duruonanni/motion-photo-bridge)
  — pairing approach for vivo dual-file live photos
* [Android Motion Photo format](https://developer.android.com/media/platform/motion-photo-format)
* [LengxiQwQ/live-photo-box](https://github.com/LengxiQwQ/live-photo-box) —
  reference for vendor protocols

## License

GPL-3.0
