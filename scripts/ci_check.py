#!/usr/bin/env python3
"""静态检查：结构、JSON-LD、本地引用、体积预算、外链存活。用于云端 CI。"""
import json, os, re, sys, urllib.request
from html.parser import HTMLParser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = os.path.join(ROOT, 'official.html')
fails = []

def ok(msg): print(f'[ok] {msg}')
def bad(msg): fails.append(msg); print(f'[FAIL] {msg}')

src = open(PAGE, encoding='utf-8').read()

# 1 结构
ids = re.findall(r'\sid="([^"]+)"', src)
dups = {i for i in ids if ids.count(i) > 1}
if not dups: ok(f'id 共 {len(ids)} 个，无重复')
else: bad(f'重复 id: {sorted(dups)}')

class H(HTMLParser):
    def __init__(self):
        super().__init__(); self.lv = []; self.cur = None
    def handle_starttag(self, t, a):
        if t in ('h1','h2','h3','h4','h5','h6'): self.cur = int(t[1])
    def handle_endtag(self, t):
        if self.cur and t == f'h{self.cur}': self.lv.append(self.cur); self.cur = None

h = H(); h.feed(src)
skips = [(a, b) for a, b in zip(h.lv, h.lv[1:]) if b > a + 1]
if h.lv[:1] == [1] and not skips: ok(f'{len(h.lv)} 个标题，首标签 h1，零跳级')
else: bad(f'标题层级异常：首标签 {h.lv[:1]}，跳级 {skips}')

# 2 JSON-LD
blocks = re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.+?)</script>', src, re.S)
for i, body in enumerate(blocks, 1):
    try:
        d = json.loads(body); ok(f'JSON-LD #{i} 可解析（{d.get("@type")}）')
    except Exception as e:
        bad(f'JSON-LD #{i} 解析失败: {e}')
if len(blocks) != 2: bad(f'JSON-LD 数量 {len(blocks)}，预期 2')

# 3 邮箱不得明文
if 'himegikudirtsir@outlook.com' in src: bad('邮箱明文出现（应为实体编码）')
else: ok('邮箱无明文出现')

# 4 本地引用齐全
missing = [r for r in set(re.findall(r'(?:href|src)="([^"#:]+)"', src))
           if not os.path.exists(os.path.join(ROOT, r))]
if not missing: ok('本地引用齐全')
else: bad(f'本地引用缺失: {missing}')

# 5 体积预算
size = len(src.encode())
budget = 133_000  # 02 新增可交互复核排序器约 +4.1 KB；同版删去「四个载体」「三个常问」两节与重复图带，正文字数净减
if size <= budget: ok(f'页面 {size} B（预算 {budget}）')
else: bad(f'页面 {size} B 超预算 {budget}')
opt = os.path.join(ROOT, 'assets', 'opt')
# 预算按“一次访问真正下载的量”算：每组 srcset 只取一档，分别看最重档与最轻档
groups = {}
for srcset in re.findall(r'srcset="([^"]*assets/opt/[^"]+)"', src):
    for part in srcset.split(','):
        fn = part.strip().split()[0]
        path = os.path.join(ROOT, fn)
        if not os.path.exists(path):
            bad(f'srcset 指向的文件不存在：{fn}'); continue
        ext = os.path.splitext(fn)[1]
        groups.setdefault((ext, srcset), []).append((fn, os.path.getsize(path)))
for ext, limit_heavy, limit_light in (('.webp', 950, 200), ('.jpg', 1450, 260)):
    sets = [v for (e, _), v in groups.items() if e == ext]
    if not sets: continue
    heavy = sum(max(sz for _, sz in g) for g in sets) // 1024
    light = sum(min(sz for _, sz in g) for g in sets) // 1024
    if heavy <= limit_heavy: ok(f'{ext} 最大档合计 {heavy} KB（预算 {limit_heavy} KB）')
    else: bad(f'{ext} 最大档合计 {heavy} KB 超预算 {limit_heavy} KB')
    if light <= limit_light: ok(f'{ext} 最小档合计 {light} KB（手机档预算 {limit_light} KB）')
    else: bad(f'{ext} 最小档合计 {light} KB 超预算 {limit_light} KB')

# 5b 一页方案：必须存在、恰好 1 页、体积可控、页面有入口
PDF = os.path.join(ROOT, 'download', 'plant-factory-onepager-a4.pdf')
if not os.path.isfile(PDF):
    bad('一页方案 PDF 缺失')
else:
    data = open(PDF, 'rb').read()
    pages = data.count(b'/Type /Page') - data.count(b'/Type /Pages')
    if pages == 1: ok(f'一页方案恰好 1 页（{len(data) // 1024} KB）')
    else: bad(f'一页方案 {pages} 页，应为 1 页')
    if len(data) <= 600 * 1024: ok('一页方案体积在 600 KB 内')
    else: bad(f'一页方案 {len(data) // 1024} KB 超 600 KB')
    if 'download/plant-factory-onepager-a4.pdf' in src: ok('官网页挂了一页方案入口')
    else: bad('官网页没有一页方案入口')
    if os.path.isfile(os.path.join(ROOT, 'print', 'onepager.html')): ok('一页方案源文件在仓库里')
    else: bad('一页方案源文件缺失')

# 6 外链
for u in sorted(set(re.findall(r'href="(https?://[^"]+)"', src))):
    try:
        req = urllib.request.Request(u, headers={'User-Agent': 'Mozilla/5.0 ci'})
        code = urllib.request.urlopen(req, timeout=20).status
        ok(f'外链 {code} {u}')
    except Exception as e:
        code = getattr(e, 'code', None)
        if code == 403:
            print(f'[warn] 403（反爬，放行） {u}')
        else:
            bad(f'外链失败 {code} {u}')

print('\n结果：' + ('通过' if not fails else f'{len(fails)} 项失败'))
sys.exit(0 if not fails else 1)
