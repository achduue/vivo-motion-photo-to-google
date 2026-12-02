# Format notes

Byte-level notes behind the parsers. Everything here was derived from real
vivo/iQOO camera output; vendor internals are private and may change between
firmware versions.

## 1. Pairing

Do not pair by filename alone. vivo appends a private JSON blob to **both** files
of a live photo, and the same id appears in each:

```json
{"com.android.camera.livephoto":"<hex id>", "com.android.camera.moduleid":"photo", ...}
```

Search the last few kilobytes of both files for

```regex
"com\.android\.camera\.livephoto"\s*:\s*"([0-9a-f]+)"
```

and require equal ids. When a photo was edited and re-saved, the blob can be
missing entirely; fall back to *same stem* plus a vendor marker on the clip
(`vivo{`, `cameralbum`) if you must.

## 2. Physical layout of the JPEG

A plain JPEG walk that stops at the first `FFD9` is wrong for Ultra HDR:

```
[SOI]
  APP1 Exif
  APP1 XMP                  (often absent in vivo pairs)
  APP2 MPF                  (offsets/sizes of the secondary image)
  APP5..APP12               (vendor blocks)
  SOS + scan data + EOI     <- primary image ends here
  [0..32 bytes of padding]
  [gain-map JPEG]           <- only for Ultra HDR photos
  [vendor streamdata/DEGS block + JSON]
```

Algorithm:

1. Walk segments from `SOI` until `SOS`.
2. Scan entropy-coded data to the first `EOI`, skipping `FF00` and `FFD0..FFD7`;
   that gives the primary length. (A literal `FFD9` cannot occur unescaped in
   entropy data, so this is safe.)
3. If `SOI` follows the primary `EOI` within a few bytes, treat the gap as
   padding and scan the second image to its `EOI` the same way.
4. `content_end = primary + padding + gain_map`; whatever follows is vendor
   data and can be dropped.

MPF (`APP2`, `MPF\0` + TIFF header) is a useful cross-check: its second entry
gives the gain-map size, and the offsets are relative to the MPF TIFF header.

## 3. Cleaning the clip

A phone-recorded MP4 has top-level boxes like
`ftyp / free / mdat / moov / uuid`. If the last box is a `uuid` whose payload
contains `cameralbum`, `vivoMediaExtInfo` or `vivo{`, drop the whole box: it
points at vivo gallery internals and makes Google Photos fail.

Some files carry an extra blob after the video (a second image or vendor data).
Keep only the run of valid MP4 boxes; anything after it is dropped.

## 4. Motion Photo container

Two equivalent descriptions of the same layout:

### Plain Android container

```xml
<rdf:Description
    GCamera:MotionPhoto="1"
    GCamera:MotionPhotoVersion="1"
    GCamera:MotionPhotoPresentationTimestampUs="0">
  <Container:Directory>
    <rdf:Seq>
      <rdf:li rdf:parseType="Resource">
        <Container:Item Item:Mime="image/jpeg" Item:Semantic="Primary"
                        Item:Length="0" Item:Padding="&lt;gap&gt;"/>
      </rdf:li>
      <!-- Ultra HDR only, must precede the video item -->
      <rdf:li rdf:parseType="Resource">
        <Container:Item Item:Mime="image/jpeg" Item:Semantic="GainMap"
                        Item:Length="622151"/>
      </rdf:li>
      <rdf:li rdf:parseType="Resource">
        <Container:Item Item:Mime="video/mp4" Item:Semantic="MotionPhoto"
                        Item:Length="&lt;video bytes&gt;"/>
      </rdf:li>
    </rdf:Seq>
  </Container:Directory>
</rdf:Description>
```

* `Primary` length is `0`: readers determine it by parsing the image.
* Only the primary item may carry `Padding`.
* Secondary items carry their byte length; nothing may follow the video item.

### MotionPhoto2 / Samsung-style container

* `MotionPhotoPresentationTimestampUs="-1"`
* items: `Primary(Padding=24)` + `MotionPhoto` (no `GainMap` item)
* the clip is followed by a `SEFD` box containing Samsung `SEFH` version 107
  metadata (`mpv3`), and the video `Length` includes that trailer.

Google Photos accepts this shape; the plain container is not always recognised
by current builds.

## 5. Validation

```
plen = parse JPEG (primary + padding + gain map)
assert plen + video_length == file_size
assert file[file_size - video_length + 4 : file_size - video_length + 8] == b'ftyp'
assert b'cameralbum' not in file[-2048:]
```

Then extract the tail and hand it to `ffprobe`, and decode the primary image
with any JPEG library.

## 6. Metadata

Container rewriting does not touch EXIF or pixels. To normalise the capture
timezone afterwards:

```bash
exiftool -overwrite_original -OffsetTimeOriginal="+08:00" -@ files.txt
```

When editing EXIF on a motion photo, verify afterwards that the pixel data and
the gain map are unchanged, and that the container arithmetic still holds —
tools that rewrite the whole JPEG can silently shift the appended video.
