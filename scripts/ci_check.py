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
budget = 130_000
if size <= budget: ok(f'页面 {size} B（预算 {budget}）')
else: bad(f'页面 {size} B 超预算 {budget}')
opt = os.path.join(ROOT, 'assets', 'opt')
ka = {}
for f in os.listdir(opt):
    ka.setdefault(os.path.splitext(f)[1], 0)
    ka[os.path.splitext(f)[1]] += os.path.getsize(os.path.join(opt, f))
# 浏览器实际取 webp；jpg 仅作回退，两条线各自设预算
if ka.get('.webp', 0) <= 1000 * 1024: ok(f'webp 实取 {ka.get(".webp", 0) // 1024} KB（预算 1000 KB）')
else: bad(f'webp {ka.get(".webp", 0) // 1024} KB 超预算')
if ka.get('.jpg', 0) <= 1600 * 1024: ok(f'jpg 回退 {ka.get(".jpg", 0) // 1024} KB（预算 1600 KB）')
else: bad(f'jpg 回退 {ka.get(".jpg", 0) // 1024} KB 超预算')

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
