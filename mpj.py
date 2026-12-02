#!/usr/bin/env python3
"""vivo 动态照片（JPEG+MP4 成对）→ 谷歌 Motion Photo 1.0 单文件。

原片只读，输出写独立目录。
- 缺 XMP 时新建；有 XMP 时在原包上扩展
- 按 JPEG 物理布局定位主图/增益图（含中间填充字节）
- 丢弃 JPEG 尾部 vivo 私有块、MP4 尾部 vivo uuid box
"""
import os, re, struct, argparse

NS = {
    'x': 'adobe:ns:meta/',
    'rdf': 'http://www.w3.org/1999/02/22-rdf-syntax-ns#',
    'GCamera': 'http://ns.google.com/photos/1.0/camera/',
    'Container': 'http://ns.google.com/photos/1.0/container/',
    'Item': 'http://ns.google.com/photos/1.0/container/item/',
}
XMP_HDR = b'http://ns.adobe.com/xap/1.0/\x00'
ID_RE = re.compile(rb'"com\.android\.camera\.livephoto"\s*:\s*"([0-9a-f]+)"')


def _walk(d, start=0):
    segs, i, n = [], start + 2, len(d)
    while i + 3 < n:
        if d[i] != 0xFF:
            i += 1
            continue
        m = d[i + 1]
        if m == 0xD9:
            return segs, -1, -1
        if m == 0xDA:
            L = struct.unpack('>H', d[i + 2:i + 4])[0]
            return segs, i, i + 2 + L
        if m == 0x01 or 0xD0 <= m <= 0xD7:
            i += 2
            continue
        L = struct.unpack('>H', d[i + 2:i + 4])[0]
        if L < 2:
            break
        segs.append((i, i + 2 + L, m))
        i += 2 + L
    return segs, -1, -1


def jpeg_len_at(d, start):
    if d[start:start + 2] != b'\xff\xd8':
        return 0
    segs, sos, _ = _walk(d, start)
    if sos < 0:
        return 0
    j = sos + 2 + struct.unpack('>H', d[sos + 2:sos + 4])[0] - 2
    n = len(d)
    while j + 1 < n:
        if d[j] == 0xFF:
            b = d[j + 1]
            if b == 0xD9:
                return j + 2 - start
            if b == 0x00 or 0xD0 <= b <= 0xD7:
                j += 2
                continue
            j += 1
            continue
        j += 1
    return 0


def find_xmp(d):
    segs, _, _ = _walk(d, 0)
    for s, e, m in segs:
        if m == 0xE1 and d[s + 4:s + 4 + len(XMP_HDR)] == XMP_HDR:
            return s, e
    return None, None


def find_exif_end(d):
    segs, _, _ = _walk(d, 0)
    for s, e, m in segs:
        if m == 0xE1 and d[s + 4:s + 10] == b'Exif\x00\x00':
            return e
    return 2


def parse_items(packet):
    import xml.etree.ElementTree as ET
    txt = packet.decode('utf-8', 'replace')
    root = ET.fromstring(txt[txt.find('<'):])
    out = []
    for it in root.iter('{%s}Item' % NS['Container']):
        out.append((it.get('{%s}Mime' % NS['Item']),
                    it.get('{%s}Semantic' % NS['Item'])))
    return out


EX = {'hdrgm': 'http://ns.adobe.com/hdr-gain-map/1.0/',
      'OpCamera': 'http://ns.oplus.com/photos/1.0/camera/',
      'VCamera': 'http://ns.vivo.com/photos/1.0/camera/',
      'crs': 'http://ns.adobe.com/camera-raw-settings/1.0/',
      'aux': 'http://ns.adobe.com/exif/1.0/aux/'}


def build_packet(old, gmap_len, video_len, padding):
    import xml.etree.ElementTree as ET
    for p, u in list(NS.items()) + list(EX.items()):
        ET.register_namespace(p, u)
    if old is not None:
        txt = old.decode('utf-8', 'replace')
        root = ET.fromstring(txt[txt.find('<'):])
        rdf = root.find('rdf:RDF', NS)
        desc = rdf.find('rdf:Description', NS)
        if desc is None:
            desc = ET.SubElement(rdf, '{%s}Description' % NS['rdf'])
        desc.set('{%s}about' % NS['rdf'], '')
    else:
        root = ET.Element('{%s}xmpmeta' % NS['x'])
        rdf = ET.SubElement(root, '{%s}RDF' % NS['rdf'])
        desc = ET.SubElement(rdf, '{%s}Description' % NS['rdf'])
        desc.set('{%s}about' % NS['rdf'], '')
    G = NS['GCamera']
    desc.set('{%s}MotionPhoto' % G, '1')
    desc.set('{%s}MotionPhotoVersion' % G, '1')
    desc.set('{%s}MotionPhotoPresentationTimestampUs' % G, '0')
    old_dir = desc.find('Container:Directory', NS)
    if old_dir is not None:
        desc.remove(old_dir)
    d = ET.SubElement(desc, '{%s}Directory' % NS['Container'])
    seq = ET.SubElement(d, '{%s}Seq' % NS['rdf'])

    def item(mime, sem, length, padding=None):
        li = ET.SubElement(seq, '{%s}li' % NS['rdf'])
        li.set('{%s}parseType' % NS['rdf'], 'Resource')
        el = ET.SubElement(li, '{%s}Item' % NS['Container'])
        el.set('{%s}Mime' % NS['Item'], mime)
        el.set('{%s}Semantic' % NS['Item'], sem)
        el.set('{%s}Length' % NS['Item'], str(length))
        if padding:
            el.set('{%s}Padding' % NS['Item'], str(padding))

    item('image/jpeg', 'Primary', 0, padding)
    if gmap_len:
        item('image/jpeg', 'GainMap', gmap_len)
    item('video/mp4', 'MotionPhoto', video_len)
    out = ET.tostring(root, encoding='unicode')
    out = re.sub(r'^<\?xml[^>]*\?>', '', out)
    return ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>' + out +
            '<?xpacket end="w"?>').encode('utf-8')


def clean_mp4(d):
    n = len(d); boxes = []; i = 0
    while i + 8 <= n:
        s = int.from_bytes(d[i:i + 4], 'big'); t = d[i + 4:i + 8]
        if s == 1:
            s = int.from_bytes(d[i + 8:i + 16], 'big')
        if s < 8 or i + s > n:
            break
        boxes.append((i, s, t)); i += s
    if i != n:
        raise ValueError('mp4 结构异常')
    off, sz, t = boxes[-1]
    if t == b'uuid' and (b'cameralbum!' in d[off:off + sz] or b'vivo{' in d[off:off + sz]):
        return d[:off]
    return d


def livephoto_id(path):
    d = open(path, 'rb').read()
    got = ID_RE.findall(d[-8192:])
    return got[-1].decode() if got else None


def convert(jpg_path, mp4_path, out_path):
    a, b = livephoto_id(jpg_path), livephoto_id(mp4_path)
    if a and b:
        if a != b:
            raise ValueError('livephoto ID 不一致')
    else:
        # 照片被编辑/另存后可能丢尾巴：视频侧仍带 vivo 私有标记才认
        tail = open(mp4_path, 'rb').read()[-8192:]
        if not (b'vivo{' in tail or b'cameralbum' in tail):
            raise ValueError('无 livephoto ID（不是动图对）')
    jpg = open(jpg_path, 'rb').read()
    mp4 = open(mp4_path, 'rb').read()
    plen = jpeg_len_at(jpg, 0)
    if plen <= 0:
        raise ValueError('主图解析失败')
    gstart = None
    for k in range(0, 33):
        if jpg[plen + k:plen + k + 2] == b'\xff\xd8':
            gstart = plen + k
            break
    gap = (gstart - plen) if gstart else 0
    gmap = jpeg_len_at(jpg, gstart) if gstart else 0
    content_end = (gstart + gmap) if gstart else plen
    xs, xe = find_xmp(jpg)
    junk = len(jpg) - content_end
    if junk < 0:
        raise ValueError('布局异常')
    VENDOR = (b'streamdata', b'DEGS', b'\x00\x00\x01', b'vivo{', b'cameralbum')
    if junk > 8192 and not jpg[content_end:].startswith(VENDOR):
        raise ValueError(f'尾部异常 {junk}B')
    video = clean_mp4(mp4)
    packet = build_packet(jpg[xs + 4 + len(XMP_HDR):xe] if xs else None,
                          gmap, len(video), gap)
    if len(packet) + 2 + len(XMP_HDR) > 65535:
        raise ValueError('XMP 过大')
    app1 = (b'\xff\xe1' + struct.pack('>H', len(packet) + 2 + len(XMP_HDR)) +
            XMP_HDR + packet)
    if xs is not None:
        merged = jpg[:xs] + app1 + jpg[xe:content_end] + video
    else:
        pos = find_exif_end(jpg)
        merged = jpg[:pos] + app1 + jpg[pos:content_end] + video
    with open(out_path, 'wb') as f:
        f.write(merged)
    return merged


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('indir'); ap.add_argument('outdir')
    ap.add_argument('--list', default='')
    a = ap.parse_args()
    os.makedirs(a.outdir, exist_ok=True)
    names = sorted(f for f in os.listdir(a.indir) if f.lower().endswith('.jpg'))
    pairs = [f for f in names
             if os.path.exists(os.path.join(a.indir, os.path.splitext(f)[0] + '.mp4'))]
    if a.list:
        want = set(x.strip() for x in open(a.list) if x.strip())
        pairs = [f for f in pairs if f in want]
    from collections import Counter
    reasons = Counter()
    ok = skip = 0
    for j in pairs:
        out = os.path.join(a.outdir, j)
        if os.path.exists(out):
            skip += 1
            continue
        try:
            convert(os.path.join(a.indir, j),
                    os.path.join(a.indir, os.path.splitext(j)[0] + '.mp4'), out)
            ok += 1
        except Exception as e:
            reasons[str(e)[:40]] += 1
        if (ok + sum(reasons.values())) % 200 == 0:
            print(f'进度 {ok+sum(reasons.values())}/{len(pairs)} ok={ok}', flush=True)
    print(f'完成 ok={ok} skip={skip}')
    for k, v in reasons.most_common():
        print(f'  跳过 {v}: {k}')
