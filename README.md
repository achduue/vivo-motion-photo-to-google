# vivo 动态照片 → Google 相册可用的 Motion Photo

把 vivo / iQOO 相册里的「动态照片」（同名 `IMG_xxx.jpg` + `IMG_xxx.mp4` 双文件）批量转成**单文件动态照片**，目标是传到 Google 相册后长按能动、不转圈。

本项目是实际处理两千多个文件后整理的踩坑记录 + 可复用脚本，**不包含任何照片数据**。

---

## 背景：vivo 的动态照片是怎么存的

vivo / iQOO 拍「动态照片」时，落盘是两个独立文件：

```
IMG_20251026_143752.jpg      ← 主图（可能带 Ultra HDR 增益图）
IMG_20251026_143752.mp4      ← 约 2–3 秒的片段
```

两者之间**没有标准元数据**，只有各自身尾一段 vivo 私有 JSON 里的同一个 ID：

```json
{"com.android.camera.livephoto":"1761460672561c63859200000000", ...}
```

所以：直接把 jpg 传到 Google 相册 → 只有静态图；把 mp4 删掉 → 动态丢失；
自己把 mp4 拼到 jpg 后面 → 很可能 Google 相册一直转圈（见下）。

## 踩过的坑

| # | 坑 | 后果 | 处理 |
|---|---|---|---|
| 1 | JPEG 尾部有 vivo 私有 `streamdata` / `DEGS` 块 | 视频定位算错 | 丢弃 |
| 2 | MP4 尾部有 `uuid` box，内含 `cameralbum` / `vivoMediaExtInfo` / JSON | **Google 相册转圈**，vivo 相册能播 | 整块剥掉 |
| 3 | 大量成对文件**根本没有标准 XMP**（实测 2056 对里 1467 对） | 直接跳过会漏转 | 自己生成 XMP |
| 4 | Ultra HDR：主图 EOI 后紧跟增益图 JPEG（中间可能有 0–32 字节填充） | 视频起点算错，文件损坏 | 按物理布局解析 |
| 5 | 只写 Google 容器 XMP（`MotionPhoto=1` + `Container:Directory`） | Google 相册仍可能转圈 | 见「推荐做法」 |
| 6 | 缩放/编辑过的照片丢了尾部 ID | 配不上对 | 回退「同名 + 视频侧带 vivo 标记」 |

## 推荐做法（实测 Google 相册可播放）

按 [PetrVys/MotionPhoto2](https://github.com/PetrVys/MotionPhoto2)（约 320★）的输出结构生成：

- XMP：`GCamera:MotionPhoto=1`、`MotionPhotoVersion=1`、`MotionPhotoPresentationTimestampUs=-1`
- `Container:Directory`：`Primary(image/jpeg, Length=0, Padding=24)` + `MotionPhoto(video/mp4, Length=…)`
- 文件尾追加三星 `SEFH`（mpv3）尾结构 —— Google 相册认这个组合
- 追加的视频先剥掉 vivo 的尾部 `uuid` box

脚本：`mux_v2_motionphoto2.py`

```bash
pip install lxml PyExifTool pillow      # 另需系统里有 exiftool
git clone https://github.com/PetrVys/MotionPhoto2.git
export MOTIONPHOTO2_DIR=$PWD/MotionPhoto2
python3 mux_v2_motionphoto2.py --src /sdcard/DCIM/Camera --out ./out
```

## 其它两个脚本

### `mpj.py` —— 纯 Google 规范（不依赖外部项目）

配对 → 解析 JPEG 物理布局（主图 / 填充 / 增益图）→ 剥 MP4 尾 → 重写
`Container:Directory = Primary + [GainMap] + MotionPhoto` → 拼接。

适合本地播放器 / Immich 等按规范读取的场景；在部分设备上 Google 相册仍会转圈。

```bash
python3 mpj.py /sdcard/DCIM/Camera ./out
```

### `mpj_single.py` —— 已经是单文件动图，但被 vivo 污染

vivo 相册保存/转换过的单文件动图，MP4 末尾会多一个 `cameralbum` uuid box，
Google 相册同样打不开。这个脚本剥掉它并同步修正 XMP 里的视频长度。

```bash
python3 mpj_single.py /sdcard/DCIM/Camera ./out --list list.txt
```

## 校验

三个脚本都只读源目录。转换后建议检查：

1. **容器长度**：`主图长度 + 填充 + 增益图 + 视频 == 文件大小`
2. **视频位置**：在 `文件大小 - XMP 里的视频长度` 处应读到 MP4 的 `ftyp`
3. **尾部**：不应再出现 `cameralbum` / `vivo{`；MotionPhoto2 版应以 `SEFT` 结尾
4. **可播放**：抽出视频交给 `ffprobe` 能读出时长

## 命名

Google 的规范建议文件名含 `MP`，Pixel 实际使用：

```
MVIMG_YYYYMMDD_HHMMSS.jpg
```

时间取自 EXIF `DateTimeOriginal`，同秒重复的加 `_1`、`_2`。

## English

vivo/iQOO store live photos as a same-stem `JPG + MP4` pair, linked only by a
private `com.android.camera.livephoto` id inside a trailing JSON blob. This
repo contains scripts that merge such pairs into single-file Motion Photos that
Google Photos actually plays:

- `mux_v2_motionphoto2.py` — recommended; reproduces PetrVys/MotionPhoto2's
  output (Google XMP + Samsung `SEFH`/mpv3 trailer) and strips vivo's
  `cameralbum` uuid box first.
- `mpj.py` — self-contained, plain Google container XMP.
- `mpj_single.py` — cleans already-muxed files contaminated by vivo.

## 致谢

- [PetrVys/MotionPhoto2](https://github.com/PetrVys/MotionPhoto2) — Google/Samsung 兼容的 mux 结构与实现
- [duruonanni/motion-photo-bridge](https://github.com/duruonanni/motion-photo-bridge) — vivo 双文件配对思路
- [Android Motion Photo 规范](https://developer.android.com/media/platform/motion-photo-format)
- [LengxiQwQ/live-photo-box](https://github.com/LengxiQwQ/live-photo-box) — 多品牌协议参考

## 许可

MIT
