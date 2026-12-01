#!/usr/bin/env python3
"""线上体检：把已部署的站点当成黑盒爬一遍。

本地 site_audit.py 查的是“仓库里的东西齐不齐”，这个脚本查的是“Pages 上真的能取到吗”：
每个被引用的资源是否 200、类型对不对、大小和本地一致；JSON-LD 能否解析；OG 分享卡是否可抓；
sitemap 每条是否可达；不存在的路径是否给出自己的 404 页。它挡的是部署层问题——漏传文件、
大小写不符、边缘 503、静态资源被替换。

  python3 scripts/live_audit.py                 # 默认查线上
  python3 scripts/live_audit.py --base http://127.0.0.1:8795   # 也可以查本地静态服务
"""
import argparse, html as H, json, os, re, sys, threading, time, urllib.error, urllib.request
from urllib.parse import urljoin, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT = 'https://medianigray.github.io/plant-factory-inspection-demo/'
PROD = DEFAULT
PAGES = ['official.html', 'index.html', 'slides.html', '404.html']
SKIP = re.compile(r'^(mailto:|#|data:|javascript:|tel:)')
TYPE_OK = {
    '.html': ('text/html',), '.css': ('text/css',), '.js': ('javascript', 'text/plain'),
    '.svg': ('image/svg+xml',), '.jpg': ('image/jpeg',), '.jpeg': ('image/jpeg',),
    '.png': ('image/png',), '.webp': ('image/webp',), '.pdf': ('application/pdf',),
    '.zip': ('application/zip', 'application/x-zip-compressed',
         'application/octet-stream', 'binary/octet-stream'),
    '.woff2': ('font/woff2', 'application/font-woff2', 'application/octet-stream'),
    '.txt': ('text/plain',), '.xml': ('application/xml', 'text/xml', 'text/plain'),
    '.json': ('application/json', 'text/plain'),
}

fails, warns = [], []
def ok(m): print(f'  [ok]   {m}')
def bad(m, extra=''): fails.append(m); print(f'  [FAIL] {m}' + (f'\n         → {extra}' if extra else ''))
def warn(m): warns.append(m); print(f'  [warn] {m}')


def fetch(url, retries=4, timeout=25, delay=0.2):
    last = None
    for i in range(retries):
        try:
            r = urllib.request.urlopen(urllib.request.Request(
                url, headers={'User-Agent': 'plant-factory-live-audit'}), timeout=timeout)
            return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            last = (e.code, dict(e.headers), e.read()[:200])
            if e.code in (429, 500, 502, 503, 504):      # 边缘限流/抖动，退避重试
                time.sleep(max(delay, 1.2 * (i + 1))); continue
            return last
        except Exception as e:
            last = (0, {}, str(e).encode())
            time.sleep(max(delay, 1.2 * (i + 1)))
    return last


def head(url, retries=2, timeout=20):
    """只要可达性与类型，不拉正文——快速模式用，几十个资源十几秒跑完。"""
    for i in range(retries):
        try:
            req = urllib.request.Request(url, method='HEAD',
                                         headers={'User-Agent': 'plant-factory-live-audit'})
            r = urllib.request.urlopen(req, timeout=timeout)
            hh = dict(r.headers)
            return r.status, hh, int(hh.get('Content-Length') or 0)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and i + 1 < retries:
                time.sleep(1.2 * (i + 1)); continue
            return e.code, dict(e.headers), 0
        except Exception:
            time.sleep(1.2 * (i + 1))
    return 0, {}, 0


def ctype(h):
    for k, v in h.items():                 # 头名大小写不稳定，逐个比
        if k.lower() == 'content-type':
            return v.split(';')[0].strip().lower()
    return ''


def local_path(base, ref):
    """把线上引用映射回本地文件，用来比对大小。"""
    p = urlparse(urljoin(base, ref))
    rel = p.path
    prefix = urlparse(base).path
    if rel.startswith(prefix):
        rel = rel[len(prefix):]
    return os.path.join(ROOT, rel.lstrip('/').replace('%20', ' '))


def serve(root, port):
    """起一个懂 webp/woff2 的静态服务，给 CI 用（python 自带的 http.server 不认这些扩展名）。"""
    import functools, http.server, socketserver
    class Hd(http.server.SimpleHTTPRequestHandler):
        extensions_map = dict(http.server.SimpleHTTPRequestHandler.extensions_map,
                              **{'.webp': 'image/webp', '.woff2': 'font/woff2',
                                 '.mjs': 'text/javascript', '.webmanifest': 'application/manifest+json'})
        def log_message(self, *a): pass
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    httpd = socketserver.ThreadingTCPServer(('127.0.0.1', port), functools.partial(Hd, directory=root))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', default=DEFAULT)
    ap.add_argument('--retries', type=int, default=4)
    ap.add_argument('--pause', type=float, default=0.2, help='每个请求之间的间隔，避免把边缘节点打限流')
    ap.add_argument('--skip-404', action='store_true', help='本地静态服务没有自定义 404 页时跳过这项')
    ap.add_argument('--serve', action='store_true', help='自己起静态服务跑（CI 用，不依赖线上）')
    ap.add_argument('--quick', action='store_true',
                    help='快速模式：只探可达性与类型（HEAD），不拉正文、不比对大小，约十几秒')
    ap.add_argument('--port', type=int, default=8796)
    a = ap.parse_args()
    if a.serve:
        serve(ROOT, a.port)
        a.base = f'http://127.0.0.1:{a.port}/'
        print(f'· 本地静态服务 :{a.port}')
    base = a.base.rstrip('/') + '/'

    def localize(u):
        """自测模式把线上的绝对地址换成本地，断言逻辑一致但不依赖外网。"""
        if a.serve and u.startswith(PROD):
            return base + u[len(PROD):]
        return u

    print(f'一、四个页面（{base}）')
    src = {}
    for page in PAGES:
        st, h, b = fetch(urljoin(base, page), a.retries)
        if st != 200:
            bad(f'{page} → {st}', '站点未部署或路径不对')
            continue
        if not ctype(h).startswith('text/html'):
            bad(f'{page} 类型是 {ctype(h)}，不是 text/html')
            continue
        src[page] = b.decode('utf-8', 'ignore')
        ok(f'{page} 200 / {len(b)/1024:.0f} KB')
        if page != '404.html':
            lp = os.path.join(ROOT, page)
            if os.path.isfile(lp) and abs(os.path.getsize(lp) - len(b)) > 4096:
                warn(f'{page} 本地 {os.path.getsize(lp)} B、线上 {len(b)} B，可能不是同一版')

    print('二、每个被引用的资源都取得到')
    seen, checked, ref_fail = set(), 0, 0
    items = []
    for page, body in src.items():
        refs = re.findall(r'(?:href|src)="([^"]+)"', body)
        for ss in re.findall(r'srcset="([^"]+)"', body):
            refs += [p.strip().split()[0] for p in ss.split(',')]
        for r in refs:
            dec = H.unescape(r)
            if SKIP.match(dec) or any(ch in r for ch in ("'", '+', ' ')) or r in seen:
                continue
            seen.add(r); checked += 1
            url = urljoin(base + page, r)
            if urlparse(url).netloc != urlparse(base).netloc:
                continue
            items.append((r, url, os.path.splitext(urlparse(url).path)[1].lower()))

    def probe_one(it):
        r, url, ext = it
        if a.quick:
            st, h, size = head(url)
            return r, url, ext, st, h, size, None
        time.sleep(a.pause)
        st, h, body = fetch(url, a.retries)
        return r, url, ext, st, h, len(body), body

    if a.quick:                                   # 快速模式并发探活，几十个资源几十秒内跑完
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(probe_one, items))
    else:
        results = [probe_one(it) for it in items]

    for r, url, ext, st, h, size, _ in results:
        if st != 200:
            hint = '（疑似边缘抖动，已重试仍失败，稍后重跑一次再判）' if st in (429, 503) else ''
            bad(f'{r} → {st}{hint}'); ref_fail += 1
            continue
        if ext in TYPE_OK and ctype(h) not in TYPE_OK[ext]:
            bad(f'{r} 类型 {ctype(h)}，应为 {TYPE_OK[ext][0]}'); ref_fail += 1
            continue
        lp = local_path(base, url)
        if not a.quick and os.path.isfile(lp) and ext in ('.pdf', '.zip', '.jpg', '.png', '.webp', '.svg'):
            lsz = os.path.getsize(lp)
            if abs(lsz - size) > max(4096, lsz * 0.02):
                bad(f'{r} 线上 {size} B ≠ 本地 {lsz} B', '可能漏传或被替换'); ref_fail += 1
    if ref_fail: bad(f'{checked} 个引用里有 {ref_fail} 个取不到或不对')
    elif a.quick: ok(f'{checked} 个引用全部可达、类型正确（快速模式，未比对大小）')
    else: ok(f'{checked} 个引用全部 200、类型正确、大小与本地一致')

    print('三、结构化数据与分享卡')
    if 'official.html' in src:
        blocks = re.findall(r'<script[^>]*type="application/ld\+json"[^>]*>(.+?)</script>',
                            src['official.html'], re.S)
        parsed = 0
        for bl in blocks:
            try:
                json.loads(bl); parsed += 1
            except Exception as e:
                bad('JSON-LD 解析失败', str(e)[:80])
        if len(blocks) == 2 and parsed == 2: ok('两段 JSON-LD 都能解析')
        else: bad(f'JSON-LD 段数 {len(blocks)}，应 2')

        og = dict(re.findall(r'property="og:([^"]+)" content="([^"]*)"', src['official.html']))
        for key in ('title', 'description', 'image', 'url'):
            if not og.get(key): bad(f'缺 og:{key}')
        if og.get('image'):
            img = localize(urljoin(base, og['image']))
            st, h, b = fetch(img, a.retries)
            if st == 200 and ctype(h).startswith('image/'): ok(f'og:image 可抓（{len(b)/1024:.0f} KB）')
            else: bad(f'og:image 取不到（{st}）')
        if ('medianigray.github.io' in base and og.get('url')
                and og['url'].rstrip('/') != urljoin(base, 'official.html').rstrip('/')):
            warn(f'og:url 是 {og["url"]}，与当前页面地址不完全一致')

    print('四、sitemap 与 robots')
    st, h, b = fetch(urljoin(base, 'sitemap.xml'), a.retries)
    if st != 200: bad(f'sitemap.xml → {st}')
    else:
        locs = re.findall(r'<loc>([^<]+)</loc>', b.decode('utf-8', 'ignore'))
        ok(f'sitemap 有 {len(locs)} 条')
        miss = []
        for loc in locs:
            st2, _, _ = fetch(localize(loc), a.retries)
            if st2 != 200: miss.append(f'{loc} → {st2}')
        bad(f'sitemap 里 {len(miss)} 条不可达', '; '.join(miss)) if miss else ok('sitemap 每条都 200')
    st, _, b = fetch(urljoin(base, 'robots.txt'), a.retries)
    if st == 200 and b'Sitemap' in b: ok('robots.txt 200 且声明 sitemap')
    else: bad(f'robots.txt 异常（{st}）')

    print('五、不存在的路径给不给自己的 404')
    if a.skip_404:
        print('  [skip] 已按 --skip-404 跳过')
    else:
        st, h, b = fetch(urljoin(base, 'no-such-page-xyz.html'), a.retries)
        if st == 404:
            ok('不存在路径返回 404')
            body = b.decode('utf-8', 'ignore')
            if '数智植物工厂' in body and '<title>' in body:
                ok('404 页是本站自己的页面，不是裸白屏')
            else:
                bad('404 响应不像本站自定义页', body[:120].replace('\n', ' '))
        else:
            warn(f'不存在路径返回 {st}（Pages 有时回落到 index.html，非致命）')

    print(f"\n结果：{len(fails)} 项失败，{len(warns)} 项提醒")
    if fails: print('失败项：' + '；'.join(fails[:6]))
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
