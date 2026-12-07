# vivo-motion-photo-to-google

把 **vivo / iQOO 的双文件动态照片**（`IMG_xxx.jpg` + `IMG_xxx.mp4`）转换成 **单文件 Android Motion Photo**，让 Google 相册可以正常播放。

脚本只做容器层的处理：扫描目录、按 vivo 私有 ID 配对、去掉厂商私有尾部、写出标准动态照片容器。不重新编码视频，不改变图像像素。

```
IMG_20251026_143752.jpg  ┐
IMG_20251026_143752.mp4  ┴──►  MVIMG_20251026_143752.jpg   （静态图 + 2–3 秒片段）
```

英文版说明见 [README.md](README.md)；字节级细节见 [docs/format-notes.md](docs/format-notes.md)。

---

## 背景

vivo 相机把动态照片存成两个同级文件，二者之间没有标准关联，唯一线索是追加在两个文件末尾的私有 JSON 里的 ID：

```
"com.android.camera.livephoto": "<id>"
```

由此带来的问题：

* 只上传 JPEG → Google 相册显示为静态图；
* 简单地把 MP4 拼到 JPEG 后面 → Google 相册经常一直转圈；
* 删掉 MP4 → 动态丢失。

Android Motion Photo 是**单文件**格式：JPEG 后面追加一段短视频，并用 `Container:Directory` XMP 描述布局。本项目负责从 vivo 双文件生成这个容器。

## 格式坑位

| # | 坑 | 后果 | 处理 |
|---|---|---|---|
| 1 | JPEG 图像数据后有厂商 `streamdata` / `DEGS` 块 | 视频偏移算错 | 丢弃 |
| 2 | MP4 尾部有厂商 `uuid` box（`cameralbum`、`vivoMediaExtInfo`、JSON） | **Google 相册转圈**，vivo 相册仍能播 | 整块剥离 |
| 3 | 很多成对文件**根本没有标准 XMP** | 解析器直接跳过 | 生成 XMP |
| 4 | Ultra HDR：主图后紧跟增益图 JPEG（中间可能有 0–32 字节填充） | 视频偏移错误、文件损坏 | 按物理布局解析 |
| 5 | 只写容器 XMP 有时仍不够 | Google 相册可能继续转圈 | 采用下述三星风格尾结构 |
| 6 | 编辑/另存过的副本丢失私有 ID | 无法配对 | 回退「同名 + 视频侧带厂商标记」 |

## 推荐流程

按 [MotionPhoto2](https://github.com/PetrVys/MotionPhoto2) 的布局写出的文件可被 Google 相册识别：

* `GCamera:MotionPhoto=1`、`GCamera:MotionPhotoVersion=1`、`GCamera:MotionPhotoPresentationTimestampUs=-1`
* `Container:Directory` = `Primary(image/jpeg, Length=0, Padding=24)` + `MotionPhoto(video/mp4, Length=…)`
* 文件尾追加三星 `SEFH`（`mpv3`）尾结构
* 追加片段前先剥掉 vivo 的 `uuid` box

### 安装

```bash
python3 -m pip install lxml PyExifTool pillow   # 另需系统 PATH 中有 exiftool
git clone https://github.com/PetrVys/MotionPhoto2.git
```

### 运行

```bash
export MOTIONPHOTO2_DIR=$PWD/MotionPhoto2
python3 mux_v2_motionphoto2.py --src /path/to/DCIM/Camera --out ./out
```

可选参数：`--limit N` 先跑一小批；`--motionphoto2 DIR` 代替环境变量。输出已存在的文件会跳过，可断点续跑。

## 自包含合并脚本

`mpj.py` 只依赖标准库，写出纯 Android Motion Photo 容器（`Primary + [GainMap] + MotionPhoto`，不带三星尾结构）：

```bash
python3 mpj.py /path/to/DCIM/Camera ./out
```

适合本地播放器、Immich 等直接解析 Google 容器的场景；部分系统版本的 Google 相册仍会拒绝这类文件。

## 清理已被污染的单文件动图

vivo 相册另存/转换过的单文件动图，MP4 末尾会多一个 `cameralbum` uuid box，
`mpj_single.py` 负责剥掉它并同步修正 XMP 中的视频长度：

```bash
python3 mpj_single.py /path/to/dir ./out --list files.txt
```

## 输出命名

规范建议文件名含 `MP`，Pixel 实际使用 `MVIMG_YYYYMMDD_HHMMSS.jpg`。
脚本按 EXIF `DateTimeOriginal` 生成名字，同秒冲突时追加 `_1`、`_2`。

## 校验

所有脚本只读源目录。转换完成后建议检查：

1. `主图长度 + 填充 + 增益图 + 视频长度 == 文件大小`；
2. 在 `文件大小 - 视频长度` 处应为 MP4 的 `ftyp` box；
3. 尾部不应再有 `cameralbum` / `vivo{`；MotionPhoto2 版应以 `SEFT` 结尾；
4. 抽出的视频能被 `ffprobe` / 播放器正常打开。

## 兼容性

| 目标 | `mux_v2_motionphoto2.py` | `mpj.py` |
|---|---|---|
| Google 相册 | 可用 | 部分设备不播放 |
| vivo 相册 | 不稳定 | 不稳定 |
| Immich / 规范解析器 | 可用 | 可用 |

动态照片的支持程度随系统版本和相册应用而异；面向 Google 相册时，MotionPhoto2 风格容器兼容性最好。

## 已知限制

* 不重新编码，片段保持原始编码与色彩范围（全范围 `yuvj420p` 在部分桌面播放器上可能黑屏）；
* Ultra HDR 增益图按字节保留，但 Google 相册对 JPEG 动态照片的 HDR 支持受平台限制；
* 配对依赖 vivo 私有 ID，第三方应用编辑过的文件可能丢失该 ID，回退规则不匹配时会被跳过；
* 不支持 Apple Live Photo（请参考 MotionPhoto2、live-photo-box）。

## 致谢

* [PetrVys/MotionPhoto2](https://github.com/PetrVys/MotionPhoto2) — `mux_v2_motionphoto2.py` 使用的容器与尾结构
* [duruonanni/motion-photo-bridge](https://github.com/duruonanni/motion-photo-bridge) — vivo 双文件配对思路
* [Android Motion Photo 格式规范](https://developer.android.com/media/platform/motion-photo-format)
* [LengxiQwQ/live-photo-box](https://github.com/LengxiQwQ/live-photo-box) — 多厂商协议参考

## 许可

GPL-3.0
