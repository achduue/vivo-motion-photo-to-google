#!/usr/bin/env python3
"""单文件动图规范化：去掉追加视频末尾的 vivo uuid box，并整理 XMP。

原片只读，输出独立目录。
"""
import os, re, sys, struct, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mpj

NS = mpj.NS


def find_video_start(path, size, xmp_len_sum):
    return size - xmp_len_sum


VALID = {b'ftyp', b'moov', b'mdat', b'free', b'wide', b'styp', b'sidx',
         b'meta', b'uuid', b'skip', b'pdin', b'emsg', b'udta'}


def parse_boxes(fh, start, size):
    boxes = []; pos = start
    while pos + 8 <= size:
        fh.seek(pos); h = fh.read(16)
        if len(h) < 8:
            break
        s = int.from_bytes(h[:4], 'big'); t = h[4:8]
        if t not in VALID:
            break
        if s == 1:
            if len(h) < 16:
                break
            s = int.from_bytes(h[8:16], 'big')
        if s < 8 or pos + s > size:
            break
        boxes.append((pos, s, t)); pos += s
    return boxes, pos


def build_packet(pkt, vlen):
    import xml.etree.ElementTree as ET
    for p, u in list(NS.items()) + list(mpj.EX.items()):
        ET.register_namespace(p, u)
    txt = pkt.decode('utf-8', 'replace')
    root = ET.fromstring(txt[txt.find('<'):])
    rdf = root.find('rdf:RDF', NS)
    desc = rdf.find('rdf:Description', NS)
    G = NS['GCamera']
    desc.set('{%s}MotionPhoto' % G, '1')
    desc.set('{%s}MotionPhotoVersion' % G, '1')
    if desc.get('{%s}MotionPhotoPresentationTimestampUs' % G) is None:
        desc.set('{%s}MotionPhotoPresentationTimestampUs' % G, '0')
    for it in root.iter('{%s}Item' % NS['Container']):
        if it.get('{%s}Semantic' % NS['Item']) == 'MotionPhoto':
            it.set('{%s}Length' % NS['Item'], str(vlen))
            if it.get('{%s}Padding' % NS['Item']) not in (None, '0'):
                it.attrib.pop('{%s}Padding' % NS['Item'])
    out = ET.tostring(root, encoding='unicode')
    out = re.sub(r'^<\?xml[^>]*\?>', '', out)
    return ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>' + out +
            '<?xpacket end="w"?>').encode('utf-8')


def process(src, out, dry=False):
    size = os.path.getsize(src)
    fh = open(src, 'rb')
    head = fh.read(131072)
    xs, xe = mpj.find_xmp(head)
    if xs is None:
        fh.close(); raise ValueError('无 XMP')
    pkt = head[xs + 4 + len(mpj.XMP_HDR):xe]
    items = []
    import xml.etree.ElementTree as ET
    txt = pkt.decode('utf-8', 'replace')
    root = ET.fromstring(txt[txt.find('<'):])
    for it in root.iter('{%s}Item' % NS['Container']):
        s = it.get('{%s}Semantic' % NS['Item']); l = it.get('{%s}Length' % NS['Item'])
        items.append((s, int(l) if l and l.isdigit() else 0))
    vlen = next(l for s, l in items if s == 'MotionPhoto')
    vstart = size - vlen
    boxes, end = parse_boxes(fh, vstart, size)
    if not boxes:
        fh.close(); raise ValueError('视频区结构异常')
    video_end = boxes[-1][0] + boxes[-1][1]
    off, bsz, typ = boxes[-1]
    fh.seek(off); payload = fh.read(min(bsz, 4096))
    stripped = False
    if typ == b'uuid' and (b'cameralbum' in payload or b'vivo{' in payload):
        video_end = off
        stripped = True
    vlen = video_end - vstart
    newpkt = build_packet(pkt, vlen)
    app1 = (b'\xff\xe1' + struct.pack('>H', len(newpkt) + 2 + len(mpj.XMP_HDR)) +
            mpj.XMP_HDR + newpkt)
    if len(app1) > 65535:
        fh.close(); raise ValueError('XMP 过大')
    if dry:
        fh.close(); return stripped, off, vstart
    fh.seek(xe)
    tail = fh.read(vstart - xe)
    fh.seek(vstart)
    video = fh.read(vlen)
    fh.close()
    with open(out, 'wb') as w:
        w.write(head[:xs]); w.write(app1); w.write(tail); w.write(video)
    try:
        os.utime(out, (os.path.getatime(src), os.path.getmtime(src)))
    except OSError:
        pass
    return stripped


def main_dry(names, indir):
    bad = []
    for f in names:
        try:
            process(os.path.join(indir, f), '', dry=True)
        except Exception as e:
            bad.append((f, str(e)[:50]))
    print('dry-run 异常', len(bad))
    for b in bad[:20]:
        print(' ', b)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('indir'); ap.add_argument('outdir')
    ap.add_argument('--list', required=True)
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--dry-run', action='store_true')
    a = ap.parse_args()
    os.makedirs(a.outdir, exist_ok=True)
    names = [l.strip() for l in open(a.list) if l.strip()]
    if a.dry_run:
        main_dry(names, a.indir); raise SystemExit
    ok = skip = 0; errs = {}
    for i, f in enumerate(names, 1):
        src = os.path.join(a.indir, f); out = os.path.join(a.outdir, f)
        if os.path.exists(out):
            skip += 1; continue
        try:
            process(src, out); ok += 1
        except Exception as e:
            errs[str(e)[:40]] = errs.get(str(e)[:40], 0) + 1
        if i % 200 == 0:
            print(f'进度 {i}/{len(names)} ok={ok}', flush=True)
        if a.limit and ok >= a.limit:
            break
    print(f'完成 ok={ok} skip={skip}')
    for k, v in errs.items():
        print(f'  跳过 {v}: {k}')
