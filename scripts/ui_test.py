#!/usr/bin/env python3
"""联系卡浏览器回归：默认态、校验态、两条通道、云端已配置态。

只依赖 headless Chrome + websocket-client，不装 Playwright。
默认态直接跑仓库里的 official.html；云端态把 CLOUD 注入到一份临时副本，
后端用本脚本内置的小桩（/api/health、/api/inquiry、可切失败），
所以不碰真实网络，也不会产生任何真实询盘。
"""
import base64, json, os, random, re, shutil, subprocess, sys, tempfile, threading, time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = os.path.join(ROOT, 'official.html')
CHROME = os.environ.get('CHROME_BIN') or shutil.which('chromium') or shutil.which('google-chrome')
PORT = random.randint(8300, 8900)
CDP = random.randint(9300, 9900)

fails = []
def ok(m): print(f'[ok] {m}')
def bad(m): fails.append(m); print(f'[FAIL] {m}')
def need(cond, label, extra=''):
    if cond: ok(label)
    else: bad(label + (f' | {extra}' if extra else ''))

# ── 桩后端：与 cloud/worker.js 的响应形状一致 ──
class Stub(BaseHTTPRequestHandler):
    failing = False
    hits = []
    def log_message(self, *a): pass
    def _cors(self):
        self.send_header('Access-Control-Allow-Origin', f'http://127.0.0.1:{PORT}')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Access-Control-Allow-Methods', 'POST, GET, OPTIONS')
        self.send_header('Vary', 'Origin')
    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self._cors()
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_OPTIONS(self):
        self.send_response(204); self._cors(); self.end_headers()
    def do_GET(self):
        path = self.path.split('?')[0]
        if path.startswith('/api/health'):
            return self._json(200, {'ok': True, 'ts': 'test'})
        if path == '/__mode/fail':
            Stub.failing = True
            return self._json(200, {'ok': True, 'failing': True})
        if path == '/__mode/hits':
            return self._json(200, {'hits': Stub.hits})
        # 静态文件
        rel = 'official.html' if path in ('/', '/official.html') else path.lstrip('/')
        f = os.path.join(ROOT, rel)
        if not os.path.isfile(f):
            self.send_response(404); self.end_headers(); return
        body = open(f, 'rb').read()
        if f == PAGE:
            # 测试自己控制 CLOUD：默认态强制置空（否则会去打线上 Worker，本机网络到不了），
            # 云端态换成桩地址。这样用例与生产配置解耦。
            target = os.environ.get('CLOUD_OVERRIDE', '')
            for name in ('CLOUD', 'CLOUD_ALT'):
                body = re.sub((r"var %s = '[^']*';" % name).encode(),
                              ("var %s = '%s';" % (name, target)).encode(), body, count=1)
        self.send_response(200)
        ct = 'text/html; charset=utf-8' if f.endswith('.html') else 'application/octet-stream'
        self.send_header('Content-Type', ct)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_POST(self):
        if self.path.split('?')[0] != '/api/inquiry':
            self.send_response(404); self.end_headers(); return
        n = int(self.headers.get('Content-Length') or 0)
        try: data = json.loads(self.rfile.read(n) or b'{}')
        except Exception: data = {}
        if Stub.failing:
            return self._json(503, {'ok': False, 'error': 'stub_down'})
        Stub.hits.append(data)
        return self._json(201, {'ok': True, 'id': 'stub-' + str(len(Stub.hits))})

srv = ThreadingHTTPServer(('127.0.0.1', PORT), Stub)
threading.Thread(target=srv.serve_forever, daemon=True).start()

# ── Chrome / CDP ──
if not CHROME:
    sys.exit('找不到 Chrome/Chromium，设置 CHROME_BIN')
profile = tempfile.mkdtemp(prefix='ui-test-')
proc = subprocess.Popen([CHROME, '--headless=new', '--no-sandbox', '--disable-gpu',
                         f'--remote-debugging-port={CDP}', f'--user-data-dir={profile}',
                         '--window-size=1440,1000', 'about:blank'],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    for _ in range(60):
        try:
            tabs = json.load(urllib.request.urlopen(f'http://127.0.0.1:{CDP}/json', timeout=2))
            break
        except Exception:
            time.sleep(0.3)
    else:
        raise SystemExit('Chrome 未就绪')

    import websocket
    ws = websocket.create_connection(
        [t for t in tabs if t['type'] == 'page'][0]['webSocketDebuggerUrl'],
        suppress_origin=True, timeout=60)
    seq = [0]
    logs = []
    def call(method, params=None):
        seq[0] += 1
        ws.send(json.dumps({'id': seq[0], 'method': method, 'params': params or {}}))
        while True:
            msg = json.loads(ws.recv())
            if msg.get('method') in ('Runtime.consoleAPICalled', 'Log.entryAdded',
                                     'Page.frameRequestedNavigation', 'Runtime.exceptionThrown'):
                logs.append(msg)
            if msg.get('id') == seq[0]:
                return msg.get('result', {})
    def ev(expr):
        r = call('Runtime.evaluate', {'expression': expr, 'returnByValue': True, 'awaitPromise': True})
        if 'exceptionDetails' in r:
            return 'EXC:' + (r['exceptionDetails'].get('exception') or {}).get('description', '')
        return r.get('result', {}).get('value')
    def load(url, wait=2.5):
        call('Page.navigate', {'url': url})
        time.sleep(wait)
    def submit():
        ev("document.querySelector('#askform').dispatchEvent(new Event('submit',{cancelable:true,bubbles:true}))")
        time.sleep(0.5)
    def fill(nm, ct, sp):
        ev("(()=>{const n=document.querySelector('#f-name'),c=document.querySelector('#f-contact'),"
           "s=document.querySelector('#f-spec');n.value=%s;c.value=%s;s.value=%s;return 1})()"
           % (json.dumps(nm), json.dumps(ct), json.dumps(sp)))

    call('Page.enable'); call('Runtime.enable'); call('Log.enable')

    # ── A. 默认态：没有云端地址 ──
    load(f'http://127.0.0.1:{PORT}/official.html')
    need(ev("document.readyState") == 'complete', '页面加载完成')
    need(ev("document.querySelector('#cloud-state').hidden") is True, '未配云端时状态行隐藏（不说开发黑话）')
    need(ev("document.querySelector('#ask-go').hidden") is True, '两条通道默认不显示')
    need(ev("document.querySelector('#ask-tip').getAttribute('aria-live')") == 'polite', '提交结果会被读屏播报')

    submit()
    tip = ev("document.querySelector('#ask-tip').textContent") or ''
    need('还差这些' in tip and '称呼' in tip and '棚型' in tip, '空表提交逐项报错', tip)
    need(ev("document.querySelector('#f-name').getAttribute('aria-invalid')") == 'true', '空称呼标 aria-invalid')
    need(ev("document.activeElement.id") == 'f-name', '焦点落到第一个出错项')

    fill('覃工', '太短', '连栋棚 480㎡ NFT'); submit()
    tip = ev("document.querySelector('#ask-tip').textContent") or ''
    need('要邮箱、微信号或手机号' in tip, '联系方式不像联系方式时拒绝', tip)
    need(ev("document.querySelector('#f-contact').getAttribute('aria-invalid')") == 'true', '联系方式标 aria-invalid')

    fill('覃工', '微信：qin_agri_2502', '连栋棚 480㎡ NFT'); submit()
    need(ev("document.querySelector('#ask-go').hidden") is False, '填对后露出两条通道')
    need('选一条通道' in (ev("document.querySelector('#ask-tip').textContent") or ''), '提示引导去选通道')
    need(ev("document.querySelector('#f-contact').getAttribute('aria-invalid')") is None, '填对后清掉 aria-invalid')

    # 邮件通道：读源码里不该有明文，点下去要真的带 subject/body
    src = open(PAGE, encoding='utf-8').read()
    need('himegikudirtsir@outlook.com' not in src, '页面源码没有明文邮箱')
    logs.clear()
    ev("document.querySelector('#go-mail').click()")
    time.sleep(1.0)
    seen = json.dumps(logs, ensure_ascii=False)
    need('mailto:' in seen and 'subject=' in seen, '点写邮件真的构造出 mailto（含主题与正文）',
         seen[:160])
    need('himegikudirtsir@outlook.com' in seen, '邮箱在运行时还原（不是删掉了）')

    # ── A2. 参数表折叠：默认 6 行，展开给全表 ──
    load(f'http://127.0.0.1:{PORT}/official.html', wait=2)
    need(ev("getComputedStyle(document.querySelector('#spec-table tr.extra')).display") == 'none',
         '参数表默认只露 6 行',
         ev("getComputedStyle(document.querySelector('#spec-table tr.extra')).display"))
    ev("document.getElementById('spec-more').click()")
    time.sleep(0.2)
    need(ev("getComputedStyle(document.querySelector('#spec-table tr.extra')).display") != 'none',
         '点展开后 12 行全部可见')
    need(ev("document.getElementById('spec-more').getAttribute('aria-expanded')") == 'true',
         '展开按钮的 aria-expanded 同步')

    # ── B. 云端已配置态 ──
    Stub.failing = False
    os.environ['CLOUD_OVERRIDE'] = f'http://127.0.0.1:{PORT}'
    load(f'http://127.0.0.1:{PORT}/official.html?cloud=1', wait=3)
    state = ev("document.querySelector('#cloud-state').textContent") or ''
    need('已接通' in state, '云端可用时状态行显示已接通', state)
    need(ev("document.querySelector('#cloud-state').hidden") is False, '状态行此时可见')

    # 先人为把通道亮出来，模拟“之前点过一次、已露出通道”的状态，
    # 这样“成功后收起”才不是一句空话
    ev("document.querySelector('#ask-go').hidden=false")
    need(ev("document.querySelector('#ask-go').hidden") is False, '构造前提：通道处于展开态')
    fill('黄工', '手机 13700137000', '玻璃温室 300㎡'); submit()
    time.sleep(1.0)
    need('已收到' in (ev("document.querySelector('#ask-tip').textContent") or ''), '云端提交成功文案')
    need(ev("document.querySelector('#ask-go').hidden") is True, '成功后收起通道')
    need(len(Stub.hits) == 1 and Stub.hits[0]['name'] == '黄工', '桩后端确实收到一条', Stub.hits)
    need(Stub.hits and Stub.hits[0]['hp'] == '', '蜜罐字段为空（真人路径）')

    # 云端挂掉：必须回落而不是装成功
    urllib.request.urlopen(f'http://127.0.0.1:{PORT}/__mode/fail').read()
    fill('李工', 'wx li_gong_88', '连栋棚 2 层'); submit()
    time.sleep(1.0)
    need('没接通' in (ev("document.querySelector('#ask-tip').textContent") or ''), '云端 503 时如实说没接通')
    need(ev("document.querySelector('#ask-go').hidden") is False, '失败时露出两条通道兜底')
    need(len(Stub.hits) == 1, '失败那次没有写进后端')

    # 390 窄屏不横向溢出
    call('Emulation.setDeviceMetricsOverride', {'width': 390, 'height': 844,
                                                'deviceScaleFactor': 2, 'mobile': True})
    load(f'http://127.0.0.1:{PORT}/official.html', wait=2)
    need(ev("document.documentElement.scrollWidth") == 390, '390 px 无横向溢出',
         ev("document.documentElement.scrollWidth"))

    # 控制台不许有报错（排除桩的 503，那是用例故意造的）
    errs = [m for m in logs
            if m.get('method') == 'Log.entryAdded'
            and m['params']['entry'].get('level') == 'error'
            and '/api/inquiry' not in (m['params']['entry'].get('url') or '')]
    need(not errs, '页面控制台无意外报错', json.dumps(errs, ensure_ascii=False)[:200])

    ws.close()
finally:
    proc.terminate()
    srv.shutdown()
    shutil.rmtree(profile, ignore_errors=True)

print('\n结果：' + ('通过' if not fails else f'{len(fails)} 项失败'))
sys.exit(0 if not fails else 1)
