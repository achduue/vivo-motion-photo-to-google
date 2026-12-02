# 实现细节

## 1. 识别成对的动态照片

不要只按文件名配对。vivo 在两个文件的**末尾 8 KB** 内各写了一段私有 JSON，
其中 `com.android.camera.livephoto` 相同才是同一组：

```
JPEG:  ... FF D9 [streamdata/DEGS 块] [vivo{...} 视频元信息]
MP4 :  ... [uuid box: cameralbum + vivo{...}]
```

取尾部正则 `"com\.android\.camera\.livephoto"\s*:\s*"([0-9a-f]+)"`，
两边相等才处理。照片被编辑过时可能丢尾巴，此时回退为
「同名 + 视频侧仍带 `vivo{`/`cameralbum` 标记」。

## 2. 解析 JPEG 的物理布局

不能只看第一个 EOI，Ultra HDR 照片的主图后面还跟着增益图：

```
[SOI]
  APP1 Exif
  APP1 XMP（可能没有！）
  APP2 MPF（记录了第二张图的 offset/size）
  ...
  SOS + 主图扫描数据 + EOI        ← 主图结束
  [0~32 字节填充]
  [增益图 JPEG（有 Ultra HDR 才有）] ← 第二张图结束
  [vivo DEGS / streamdata 块 + JSON] ← 厂商私有，丢弃
```

- 逐段走 marker 到 SOS，再扫熵编码数据（跳过 `FF00` 与 `FFD0~D7`）到 EOI，得主图长度；
- 若主图 EOI 之后（允许少量填充）紧跟 `FF D8`，那就是增益图，继续扫到它的 EOI；
- 用 `主图 + 填充 + 增益图 = 内容结束` 校验，尾部剩余字节应只有厂商块。

MPF 里的第二张图 offset/size 可以用来交叉验证。实测 vivo 写进 Container
的 GainMap 长度与 MPF 一致。

## 3. 清洗视频

MP4 顶层 box 一般是 `ftyp / free / mdat / moov / uuid`。
最后一个若是 `uuid` 且内容含 `cameralbum` 或 `vivo{`，整块删掉——
这是 Google 相册转圈的主因（vivo 相册反而依赖它）。

个别文件视频后面还跟着额外块（几百 KB 到几 MB），一并裁掉，
只保留到最后一个合法 MP4 box 结束。

## 4. 两种 XMP 写法

### 纯 Google 容器（`mpj.py`）

```xml
<rdf:Description
  GCamera:MotionPhoto="1"
  GCamera:MotionPhotoVersion="1"
  GCamera:MotionPhotoPresentationTimestampUs="0">
  <Container:Directory>
    <rdf:Seq>
      <rdf:li rdf:parseType="Resource">
        <Container:Item Item:Mime="image/jpeg" Item:Semantic="Primary" Item:Length="0"/>
      </rdf:li>
      <!-- Ultra HDR 时插在这里 -->
      <rdf:li rdf:parseType="Resource">
        <Container:Item Item:Mime="image/jpeg" Item:Semantic="GainMap" Item:Length="622151"/>
      </rdf:li>
      <rdf:li rdf:parseType="Resource">
        <Container:Item Item:Mime="video/mp4" Item:Semantic="MotionPhoto" Item:Length="8066923"/>
      </rdf:li>
    </rdf:Seq>
  </Container:Directory>
</rdf:Description>
```

要点：
- Primary 的 `Length` 写 0（由读者解析 JPEG 得到）；
- 主图和增益图之间有填充时，Primary 写 `Padding`；
- 增益图项要排在视频项之前。

### MotionPhoto2 / 三星结构（`mux_v2_motionphoto2.py`，推荐）

- `MotionPhotoPresentationTimestampUs="-1"`
- 只列 `Primary(Padding=24)` + `MotionPhoto`
- 视频末尾追加 `SEFD` box（内含 `SEFH` 版本 107 的 `mpv3` 元数据）
- 视频长度包含尾结构

## 5. 校验方法

```
plen = 解析 JPEG 得到的“内容结束”偏移（主图 + 填充 + 增益图）
assert plen + video_length == file_size
assert file[file_size - video_length + 4 : +8] == b'ftyp'
assert b'cameralbum' not in file[-2048:]
```

再用 `ffprobe` 从视频偏移处读时长，用 Pillow 解码主图。

## 6. 元数据

转换过程不改像素、不改 EXIF。需要额外补拍摄时区时：

```bash
exiftool -overwrite_original -OffsetTimeOriginal="+08:00" -@ files.txt
```

写之前先在副本上验证：增益图字节、像素段、GPS、机型信息都应保持不变。

## 7. 目录布局注意事项

输出目录建议放 `.nomedia`，否则相册会把整批转换结果当成新照片重复索引。
