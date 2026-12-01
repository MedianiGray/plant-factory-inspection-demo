#!/usr/bin/env python3
"""线上页面的“体感体检”：真用无头浏览器按手机尺寸打开官网，量两件事——

1) 首次打开（不滚动）到底下了多少东西：这是访客真正等的那一下；
2) 整页滚到底以后总下载量：抓“图片偷偷变两倍大、脚本悄悄变肥”。

判定分两档，不混着说：
  硬预算（超了判红）：首次字节、整页字节、请求数、CLS
  软指标（只提醒不判红）：LCP、TTFB、页面自身渲染耗时——评测机是共享云主机，
  网络抖动不该冤枉站点，所以看的是“LCP 减去首字节”这个页面自己的账。

  python3 scripts/live_perf.py                     # 打线上正式地址
  python3 scripts/live_perf.py --url <地址>         # 本地/隧道联调
  python3 scripts/live_perf.py --json out.json     # 机器可读结果
"""
import argparse, json, os, subprocess, sys, time, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

BASE = 'https://medianigray.github.io/plant-factory-inspection-demo/'
CHROME = os.environ.get('CHROME_BIN') or 'chromium'

# 硬预算：按当前实测（首次 ~110 KB / 整页 ~1.3 MB）留足余量，只拦真正的退化
BUDGET = {'first_bytes': 400_000, 'idle_bytes': 400_000, 'total_bytes': 1_800_000,
          'requests': 80, 'cls': 0.05}
# 本地静态服务不压缩，index.html 的 2.4 MB 会原样过线，整页预算要跟着放宽
BUDGET_SERVE = dict(BUDGET)     # 本地也压缩，字节口径与线上可比
# 软指标
SOFT = {'lcp': 2.5, 'ttfb': 0.8, 'render': 0.6}

OBS = r"""
window.__perf = {lcp: 0, cls: 0};
try {
  new PerformanceObserver(l => {
    for (const e of l.getEntries()) if (!e.hadRecentInput) window.__perf.cls += e.value;
  }).observe({type: 'layout-shift', buffered: true});
  new PerformanceObserver(l => {
    const es = l.getEntries(); const last = es[es.length - 1];
    if (last && last.startTime > window.__perf.lcp) window.__perf.lcp = last.startTime;
  }).observe({type: 'largest-contentful-paint', buffered: true});
} catch (e) {}
"""

IFRAME = r"""
JSON.stringify((() => {
  const f = document.getElementById('frame');
  let d = null; try { d = f.contentDocument } catch (e) {}
  if (!d) return {ok: false};
  const w = d.defaultView;
  const nav = w.performance.getEntriesByType('navigation')[0] || {};
  const res = w.performance.getEntriesByType('resource') || [];
  return {ok: true, rs: d.readyState,
          bytes: (nav.transferSize || nav.encodedBodySize || 0)
                 + res.reduce((a, r) => a + (r.transferSize || r.encodedBodySize || 0), 0),
          n: res.length};
})())
"""

READ = r"""
JSON.stringify((() => {
  const nav = performance.getEntriesByType('navigation')[0] || {};
  const res = performance.getEntriesByType('resource') || [];
  const p = window.__perf || {};
  return {
    ttfb: nav.responseStart || 0,
    dcl: nav.domContentLoadedEventEnd || 0,
    load: nav.loadEventEnd || 0,
    lcp: p.lcp || 0,
    cls: p.cls || 0,
    resources: res.length,
    // 内嵌 iframe 的导航也会出现在父页的资源列表里，这里排掉，避免和内层重复计一遍
    resBytes: res.filter(r => r.initiatorType !== 'iframe')
                 .reduce((a, r) => a + (r.transferSize || r.encodedBodySize || 0), 0),
    navBytes: (nav.transferSize || nav.encodedBodySize || 0),
    scrollH: document.documentElement.scrollHeight
  };
})())
"""


def serve(root, port):
    """本地静态服务：认 .webp，并对 html/css/js/json/svg 走 gzip。

    线上 GitHub Pages 是压缩传输的，本地若原样吐 2.4 MB，算出来的字节就没法跟线上比。
    """
    import gzip, http.server, socketserver, threading
    CT = {'.webp': 'image/webp', '.svg': 'image/svg+xml', '.woff2': 'font/woff2',
          '.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8',
          '.js': 'text/javascript; charset=utf-8', '.json': 'application/json',
          '.png': 'image/png', '.jpg': 'image/jpeg', '.pdf': 'application/pdf',
          '.zip': 'application/zip', '.txt': 'text/plain; charset=utf-8'}
    GZ = {'.html', '.css', '.js', '.json', '.svg', '.txt', '.webmanifest'}

    class Hd(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def do_GET(self):
            import urllib.parse
            rel = urllib.parse.unquote(self.path.split('?')[0].split('#')[0]).lstrip('/')
            if rel in ('', '.'):
                rel = 'official.html'
            path = os.path.join(root, rel)
            if os.path.isdir(path):
                path = os.path.join(path, 'index.html')
            if not os.path.isfile(path):
                self.send_error(404)
                return
            ext = os.path.splitext(path)[1].lower()
            with open(path, 'rb') as f:
                body = f.read()
            ctype = CT.get(ext, 'application/octet-stream')
            enc = None
            if ext in GZ and 'gzip' in (self.headers.get('Accept-Encoding') or ''):
                body = gzip.compress(body, 6)
                enc = 'gzip'
            self.send_response(200)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            if enc:
                self.send_header('Content-Encoding', enc)
            self.end_headers()
            self.wfile.write(body)

    socketserver.ThreadingTCPServer.allow_reuse_address = True
    srv = socketserver.ThreadingTCPServer(('127.0.0.1', port), Hd)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--url', default=BASE + 'official.html')
    ap.add_argument('--json', default='')
    ap.add_argument('--port', type=int, default=9334)
    ap.add_argument('--serve', action='store_true', help='自起本地静态服务，不打线上（CI 用）')
    ap.add_argument('--http-port', type=int, default=8798)
    args = ap.parse_args()

    httpd = None
    if args.serve:
        httpd = serve(ROOT, args.http_port)
        args.url = f'http://127.0.0.1:{args.http_port}/official.html'
    budget = BUDGET_SERVE if args.serve else BUDGET

    userdata = f'/tmp/perf-cdp-{os.getpid()}'
    proc = subprocess.Popen(
        [CHROME, '--headless=new', '--no-sandbox', '--disable-gpu',
         f'--remote-debugging-port={args.port}', '--remote-allow-origins=*',
         f'--user-data-dir={userdata}'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    code = 1
    try:
        info = None
        for _ in range(40):
            try:
                info = json.load(urllib.request.urlopen(f'http://127.0.0.1:{args.port}/json/version', timeout=2))
                break
            except Exception:
                time.sleep(0.5)
        if not info:
            raise SystemExit('Chrome 未就绪')

        import websocket
        ws = websocket.create_connection(info['webSocketDebuggerUrl'], timeout=60, suppress_origin=True)
        seq = [0]

        def browser_call(method, params):
            seq[0] += 1
            ws.send(json.dumps({'id': seq[0], 'method': method, 'params': params}))
            while True:
                msg = json.loads(ws.recv())
                if msg.get('id') == seq[0]:
                    return msg

        # 用浏览器级连接新开空白页再接管，避免挂到 Chrome 自带的 chrome:// 页上
        tgt = browser_call('Target.createTarget', {'url': 'about:blank'})
        att = browser_call('Target.attachToTarget', {'targetId': tgt['result']['targetId'], 'flatten': True})
        sid = att['result']['sessionId']

        def call(method, params=None, timeout=90):
            seq[0] += 1
            ws.send(json.dumps({'id': seq[0], 'method': method, 'sessionId': sid,
                                'params': params or {}}))
            deadline = time.time() + timeout
            while time.time() < deadline:
                try:
                    msg = json.loads(ws.recv())
                except Exception:
                    continue
                if msg.get('id') == seq[0]:
                    if 'error' in msg:
                        raise SystemExit(f'{method} 失败：{msg["error"]}')
                    return msg
            raise SystemExit(f'{method} 超时')

        def evaluate(expr):
            r = call('Runtime.evaluate', {'expression': expr, 'returnByValue': True})
            return r['result']['result'].get('value')

        def wait_complete(limit=25):
            t0 = time.time()
            while time.time() - t0 < limit:
                if evaluate('document.readyState') == 'complete':
                    return True
                time.sleep(0.5)
            return False

        call('Page.enable')
        call('Runtime.enable')
        call('Network.enable')
        call('Network.setCacheDisabled', {'cacheDisabled': True})
        call('Emulation.setDeviceMetricsOverride',
             {'width': 390, 'height': 844, 'deviceScaleFactor': 2, 'mobile': True})
        call('Emulation.setUserAgentOverride', {'userAgent':
             'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 '
             '(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1'})
        call('Page.addScriptToEvaluateOnNewDocument', {'source': OBS})

        t0 = time.time()
        call('Page.navigate', {'url': args.url})
        hit = wait_complete()
        time.sleep(2.0)                       # 让 LCP/CLS 收敛

        def weigh(d):
            # 以渲染侧的 Resource Timing 为准：CDP 的 encodedDataLength 在压缩响应上会少算
            d['bytes'] = d['navBytes'] + d['resBytes']
            d['req'] = d['resources'] + 1          # 资源条目 + 文档本身
            d['wall'] = round(time.time() - t0, 2)
            return d

        first = weigh(json.loads(evaluate(READ)))

        # 静置到 7 秒仍不滚动：手机上不该自己把演示页（1 MB 级）拉起来
        idle_wait = max(0, 7.0 - (time.time() - t0))
        if idle_wait:
            time.sleep(idle_wait)
        idle = weigh(json.loads(evaluate(READ)))
        idle_src = evaluate("(document.getElementById('frame')||{}).src || ''") or ''

        # 滚到底，把懒加载的图片都叫出来，看整页到底多重
        steps = 12
        for i in range(1, steps + 1):
            call('Runtime.evaluate', {'expression':
                 f'window.scrollTo(0, document.documentElement.scrollHeight * {i}/{steps});'})
            time.sleep(0.6)
        # 滚到演示节，等内嵌演示真的起来：这是整页代价的大头，也是功能本身
        call('Runtime.evaluate', {'expression':
             "document.getElementById('demo').scrollIntoView({block:'start'});"})
        demo_ok = False
        demo_doc = {'ok': False, 'rs': '', 'bytes': 0, 'n': 0}
        deadline = time.time() + 30
        while time.time() < deadline:
            time.sleep(0.8)
            if not demo_ok and evaluate("(document.getElementById('frame')||{}).src || ''"):
                demo_ok = True
            if demo_ok:
                demo_doc = json.loads(evaluate(IFRAME) or '{}') or {}
                if demo_doc.get('rs') == 'complete':
                    break
        call('Runtime.evaluate', {'expression': 'window.scrollTo(0, 0);'})
        time.sleep(0.8)

        allm = weigh(json.loads(evaluate(READ)))
        allm['render'] = round(max(0, first['lcp'] - first['ttfb']) / 1000, 2)
        demo_bytes = int(demo_doc.get('bytes') or 0)
        allm['demoLoaded'] = demo_ok
        allm['demoBytes'] = demo_bytes
        allm['bytes'] = allm['bytes'] + demo_bytes

        fails, warns = [], []
        def chk(name, val, limit, unit, hard=True, fmt='{:.0f}'):
            s = fmt.format(val)
            if val > limit:
                msg = f'{name} {s}{unit} 超预算 {limit}{unit}'
                (fails if hard else warns).append(msg)
                return f'[{"FAIL" if hard else "提醒"}] {msg}'
            return f'[ok] {name} {s}{unit}（预算 {limit}{unit}）'

        print(f'目标：{args.url}')
        if not hit:
            warns.append('页面 25 秒内没到 complete，指标可能偏低')
            print('[提醒] 页面 25 秒内没到 complete，指标可能偏低')
        print('\n首次打开（手机 390×844，不清缓存）')
        print(f'  首次字节 {first["bytes"]/1024:.0f} KB / {first["req"]} 个请求，'
              f'load {first["load"]/1000:.2f}s')
        print(chk('首次字节', first['bytes'], budget['first_bytes'], ' B'))
        print(chk('首次请求数', first['req'], budget['requests'], ' 个'))
        print(chk('CLS', first['cls'], budget['cls'], '', fmt='{:.3f}'))
        print(chk('LCP', first['lcp'] / 1000, SOFT['lcp'], ' s', hard=False, fmt='{:.2f}'))
        print(chk('TTFB', first['ttfb'] / 1000, SOFT['ttfb'], ' s', hard=False, fmt='{:.2f}'))
        print(chk('页面自身渲染', allm['render'], SOFT['render'], ' s', hard=False, fmt='{:.2f}'))
        print('\n静置 7 秒不滚动（手机端不该自己把演示页拉起来）')
        print(f'  静置后 {idle["bytes"]/1024:.0f} KB / {idle["req"]} 个请求')
        print(chk('静置字节', idle['bytes'], budget['idle_bytes'], ' B'))
        if idle_src:
            fails.append('手机静置 7 秒就把演示拉起来了')
            print(f'[FAIL] 手机静置 7 秒就把演示拉起来了（{idle_src.rsplit("/", 1)[-1]}）')
        else:
            print('[ok] 手机静置 7 秒没自启演示（等访客滚到本节或点按钮）')

        print('\n整页滚到底')
        print(f'  整页字节 {allm["bytes"]/1024:.0f} KB（其中三维演示 {demo_bytes/1024:.0f} KB）'
              f' / {allm["req"]} 个请求 / 页高 {allm["scrollH"]}px')
        print(chk('整页字节', allm['bytes'], budget['total_bytes'], ' B'))
        print(chk('整页请求数', allm['req'], budget['requests'], ' 个'))
        if not demo_ok:
            fails.append('滚到演示节后内嵌演示没挂上')
            print('[FAIL] 滚到演示节后内嵌演示没挂上')
        elif demo_doc.get('rs') == 'complete':
            print(f'[ok] 滚到演示节后内嵌演示载入完成（{demo_bytes/1024:.0f} KB / {demo_doc.get("n", 0)} 个资源）')
        else:
            warns.append('内嵌演示 30 秒内没加载完，整页数字偏小')
            print(f'[提醒] 内嵌演示 30 秒内没加载完（当前 readyState={demo_doc.get("rs")}）')

        if args.json:
            with open(args.json, 'w', encoding='utf-8') as f:
                json.dump({'url': args.url, 'budget': budget, 'soft': SOFT,
                           'first': first, 'idle': idle, 'full': allm, 'demo': demo_doc,
                           'fails': fails, 'warns': warns},
                          f, ensure_ascii=False, indent=2)
            print(f'\n  明细已写到 {args.json}')

        print(f'\n结果：{len(fails)} 项超预算，{len(warns)} 项提醒')
        code = 0 if not fails else 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
        subprocess.run(['rm', '-rf', userdata], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if httpd is not None:
            httpd.shutdown()
    sys.exit(code)


if __name__ == '__main__':
    main()
