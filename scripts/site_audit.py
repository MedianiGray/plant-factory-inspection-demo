#!/usr/bin/env python3
"""整站本地验收：内部链接、sitemap、PDF 页数、zip 完整性、分享卡、密钥文件。

不联网、不依赖浏览器，CI 里直接跑。它回答的是“仓库里承诺的东西，是不是都真的在、
而且没坏”。真实线上探活由人工/外部监控做，不在本脚本范围。
"""
import json, os, re, sys, zipfile
from xml.etree import ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
fails = []
def ok(m): print(f'[ok] {m}')
def bad(m): fails.append(m); print(f'[FAIL] {m}')
def need(cond, label, extra=''):
    if cond: ok(label)
    else: bad(label + (f' | {extra}' if extra else ''))

HTMLS = ['official.html', 'index.html', 'slides.html', '404.html']
SKIP = re.compile(r'^(https?:|mailto:|#|data:|javascript:|file:|tel:)')
ATTR = re.compile(r'(?:href|src)\s*=\s*"([^"]+)"')
SRCSET = re.compile(r'srcset\s*=\s*"([^"]+)"')

# 1) 内部链接与 srcset 全部指向真实文件
need(all(os.path.isfile(os.path.join(ROOT, h)) for h in HTMLS), '四个核心 HTML 都在')
broken = []
for h in HTMLS:
    base = os.path.dirname(os.path.join(ROOT, h))
    text = open(os.path.join(ROOT, h), encoding='utf-8').read()
    refs = ATTR.findall(text)
    for ss in SRCSET.findall(text):
        refs += [part.strip().split()[0] for part in ss.split(',')]
    import html as H
    for r in refs:
        if SKIP.match(H.unescape(r)) or any(ch in r for ch in ("'", '+', ' ', '\t')):
            continue   # 实体编码的 mailto 或 JS 动态拼接，静态扫不到目标，跳过
        r = r.split('#', 1)[0]
        if not r:
            continue
        if not os.path.isfile(os.path.normpath(os.path.join(base, r))):
            broken.append(f'{h} -> {r}')
need(not broken, '全部内部引用（含 srcset）指向真实文件', sorted(set(broken))[:5])

# 2) sitemap：列的文件都存在，三个核心页都在
sm = ET.parse(os.path.join(ROOT, 'sitemap.xml'))
ns = {'s': 'http://www.sitemaps.org/schemas/sitemap/0.9'}
locs = [u.find('s:loc', ns).text for u in sm.getroot().findall('s:url', ns)]
prefix = 'https://medianigray.github.io/plant-factory-inspection-demo/'
listed = [l[len(prefix):] for l in locs]
miss = [p for p in listed if not os.path.isfile(os.path.join(ROOT, p))]
need(not miss, 'sitemap 每条都对应真实文件', miss)
need(all(h in listed for h in HTMLS[:3]), 'sitemap 覆盖官网页/演示页/汇报页', listed)

# 3) robots 指向 sitemap
robots = open(os.path.join(ROOT, 'robots.txt'), encoding='utf-8').read()
need('Sitemap:' in robots and 'sitemap.xml' in robots, 'robots.txt 声明了 sitemap')

# 4) PDF 页数
def pdf_pages(path):
    data = open(path, 'rb').read()
    return data.count(b'/Type /Page') - data.count(b'/Type /Pages')
expect = [('print/inspect-ten-pages-a4.pdf', 10),
          ('print/cheatsheet-a4.pdf', 1), ('print/cheatsheet-a5.pdf', 2),
          ('download/plant-factory-onepager-a4.pdf', 1)]
for rel, want in expect:
    p = os.path.join(ROOT, rel)
    need(os.path.isfile(p) and pdf_pages(p) == want, f'{rel} 页数 = {want}',
         pdf_pages(p) if os.path.isfile(p) else 'missing')

# 5) 所有 zip 完整；最新版含 index.html 且版本号对
zips = []
for d in ('download', 'release'):
    zips += [os.path.join(ROOT, d, f) for f in os.listdir(os.path.join(ROOT, d)) if f.endswith('.zip')]
badzip = []
for z in zips:
    try:
        with zipfile.ZipFile(z) as zf:
            if zf.testzip() is not None:
                badzip.append(z)
    except Exception:
        badzip.append(z)
need(not badzip, f'{len(zips)} 个 zip 全部通过完整性测试', badzip)
latest = os.path.join(ROOT, 'download', 'plant-factory-demo-1.6.0.zip')
with zipfile.ZipFile(latest) as zf:
    names = zf.namelist()
    need(any(n.endswith('index.html') for n in names), '1.6.0 离线包含 index.html')
    idx = [n for n in names if n.endswith('index.html')][0]
    body = zf.read(idx).decode('utf-8', 'ignore')
    need('1.6.0' in body, '离线包内版本号确为 1.6.0')

# 6) 分享卡尺寸
try:
    from PIL import Image
    og = os.path.join(ROOT, 'assets', 'og-cover.jpg')
    with Image.open(og) as im:
        need(im.size == (1200, 630), '社交分享卡 1200×630', im.size)
except ImportError:
    need(os.path.isfile(os.path.join(ROOT, 'assets', 'og-cover.jpg')), '社交分享卡存在（无 PIL，仅查存在）')

# 7) favicon 与 IndexNow 密钥文件
need(os.path.isfile(os.path.join(ROOT, 'favicon.svg')), 'favicon.svg 存在')
keyfiles = [f for f in os.listdir(ROOT) if re.fullmatch(r'[0-9a-f]{32}\.txt', f)]
key_ok = False
for k in keyfiles:
    content = open(os.path.join(ROOT, k), encoding='utf-8').read().strip()
    if content == k[:-4]:
        key_ok = True
need(key_ok, f'IndexNow 密钥文件内容与文件名一致（{len(keyfiles)} 个）')

# 8) 任何 HTML 都不许出现明文邮箱
plain = []
for h in HTMLS:
    if 'himegikudirtsir@outlook.com' in open(os.path.join(ROOT, h), encoding='utf-8').read():
        plain.append(h)
need(not plain, '所有 HTML 无明文邮箱', plain)

# 9) 官网页 JSON-LD 恰好 2 段且可解析
blocks = re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.+?)</script>',
                    open(os.path.join(ROOT, 'official.html'), encoding='utf-8').read(), re.S)
parsed = []
for b in blocks:
    try:
        parsed.append(json.loads(b))
    except Exception:
        pass
need(len(blocks) == 2 and len(parsed) == 2, '官网页 2 段 JSON-LD 均可解析', len(blocks))


# 10) 离线包下载通道与校验值：文件换过而页面没更新，是很容易漏的一类不一致
import hashlib
ohtml = open(os.path.join(ROOT, 'official.html'), encoding='utf-8').read()
zpath = os.path.join(ROOT, 'download', 'plant-factory-demo-1.6.0.zip')
zsha = hashlib.sha256(open(zpath, 'rb').read()).hexdigest()
zhead = ' '.join(zsha[i:i + 4] for i in range(0, 16, 4))

need(zhead in ohtml, f'离线包校验值 {zhead} 与页面一致')
need('download/plant-factory-demo-1.6.0.zip' in ohtml, '离线包主通道是本站直链（发版即时生效）')
need('raw.githubusercontent.com/MedianiGray/plant-factory-inspection-demo/main/download/plant-factory-demo-1.6.0.zip' in ohtml,
     '仓库镜像作为备用通道保留（直链被边缘限流时还有一条路）')

# 下载要先核对哈希：页面 JS 里的期望值、每个入口挂的通道列表，都得跟真实文件对齐
need(f"var SHA='{zsha}'" in ohtml, '页面核对逻辑里的 SHA-256 与离线包真实哈希一致')
chs = re.findall(r'data-ch="([^"]+)"', ohtml)
need(len(chs) == 4, f'四个下载入口都挂了通道列表（实际 {len(chs)} 个）', chs)
need(all('raw.githubusercontent.com' in c and 'download/plant-factory-demo-1.6.0.zip' in c for c in chs),
     '每个入口都同时备着镜像与本站直链两条通道')

print('\n结果：' + ('通过' if not fails else f'{len(fails)} 项失败'))
sys.exit(0 if not fails else 1)
