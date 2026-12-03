#!/usr/bin/env python3
"""打印门禁：纸面这一份不许缺字、不许白字、不许窜页。

只依赖 headless Chrome + websocket-client（与 ui_test.py 同一套）。
判三件事：
  1) 白字：打印媒体下，任何有直接文字的可见元素，其 color 不能接近白
     （页面有反白暗块，打印被强制成白底，最容易出现“字还在、看不见”）；
  2) 图证：01 的三格图证在纸面必须留文字（图可隐，字不能丢），.gb-img 隐藏；
  3) 页数：A4 打印 ≤ 6 页，且 01/07 这些正文节都在。
用法：CHROME_BIN=/usr/local/bin/chromium python3 scripts/print_test.py
"""
import json, os, random, re, shutil, subprocess, sys, tempfile, time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = os.path.join(ROOT, 'official.html')
CHROME = os.environ.get('CHROME_BIN') or shutil.which('chromium') or shutil.which('google-chrome')
CDP = random.randint(9400, 9900)
MAX_PAGES = 6

fails = []
def ok(m): print(f'[ok] {m}')
def bad(m): fails.append(m); print(f'[FAIL] {m}')
def need(cond, label, extra=''):
    if cond: ok(label)
    else: bad(label + (f' | {extra}' if extra else ''))

# 白字扫描：直接持有文字节点、且可见的元素，取其 color 亮度
SCAN = r"""
(() => {
  const lum = (c) => {
    const m = c.match(/rgba?\(([^)]+)\)/); if (!m) return null;
    const p = m[1].split(',').map(Number); if (p.length > 3 && p[3] === 0) return null;
    return 0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2];
  };
  const out = [];
  const els = document.querySelectorAll('body *');
  for (const el of els) {
    const txt = [...el.childNodes].filter(n => n.nodeType === 3)
                  .map(n => n.textContent.trim()).join('');
    if (txt.length < 2) continue;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || +cs.opacity === 0) continue;
    const r = el.getBoundingClientRect(); if (r.width < 2 || r.height < 2) continue;
    const L = lum(cs.color); if (L === null) continue;
    if (L > 232) out.push({ sel: el.tagName.toLowerCase() + '.' + (el.className || '').toString().split(' ').filter(Boolean).slice(0, 2).join('.'),
                            text: txt.slice(0, 28), color: cs.color });
  }
  return out.slice(0, 12);
})()
"""

if not CHROME:
    sys.exit('找不到 Chrome/Chromium，设置 CHROME_BIN')
profile = tempfile.mkdtemp(prefix='print-test-')
proc = subprocess.Popen([CHROME, '--headless=new', '--no-sandbox', '--disable-gpu',
                         f'--remote-debugging-port={CDP}', f'--user-data-dir={profile}',
                         '--window-size=1280,1000', 'about:blank'],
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
    def call(method, params=None):
        seq[0] += 1
        ws.send(json.dumps({'id': seq[0], 'method': method, 'params': params or {}}))
        while True:
            msg = json.loads(ws.recv())
            if msg.get('id') == seq[0]:
                return msg.get('result', {})
    def ev(expr):
        r = call('Runtime.evaluate', {'expression': expr, 'returnByValue': True, 'awaitPromise': True})
        if 'exceptionDetails' in r:
            return 'EXC:' + str(r['exceptionDetails'])[:200]
        return r.get('result', {}).get('value')

    call('Page.enable'); call('Runtime.enable')
    call('Page.navigate', {'url': 'file://' + PAGE})
    time.sleep(2.0)
    # 页面图多，机器慢时 readyState 2 秒内到不了 complete，轮询到 10 秒再判
    deadline = time.time() + 10
    while time.time() < deadline and ev("document.readyState") != 'complete':
        time.sleep(0.4)
    need(ev("document.readyState") == 'complete', '页面加载完成')

    # 切到打印媒体
    call('Emulation.setEmulatedMedia', {'media': 'print'})
    time.sleep(0.6)

    # ── 1. 白字 ──
    white = ev(SCAN)
    need(isinstance(white, list), '白字扫描可执行', str(white)[:120])
    need(not white, '打印无白字（没有字在、看不见）',
         json.dumps(white[:6], ensure_ascii=False) if white else '')

    # ── 2. 01 图证：字留、图隐 ──
    need(ev("getComputedStyle(document.querySelector('#gaps .gapband')).display") != 'none',
         '01 三格图证在纸面保留（不整块删掉）')
    caps = ev("""(()=>{const a=[...document.querySelectorAll('#gaps .gapband figcaption')];
                  return a.map(f=>{const r=f.getBoundingClientRect();
                    return [f.textContent.trim().length, Math.round(r.width), Math.round(r.height)];});})()""")
    need(isinstance(caps, list) and len(caps) == 3, '01 三条盲区在图证里各有一条题注', str(caps))
    if isinstance(caps, list) and len(caps) == 3:
        need(all(c[0] > 20 and c[1] > 100 and c[2] > 8 for c in caps),
             '三条题注都有字、有宽、有高', str(caps))
    need(ev("getComputedStyle(document.querySelector('#gaps .gb-img')).display") == 'none',
         '01 图证里的照片在纸面隐藏（省墨、不窜页）')

    # ── 3. 该隐的隐、该在的在 ──
    need(ev("getComputedStyle(document.querySelector('#log')).display") == 'none',
         '近况与联系不打印（有时效）')
    need(ev("getComputedStyle(document.querySelector('#take')).display") != 'none',
         '07 取与不取打印（口径那页）')
    need(ev("document.querySelectorAll('#flow .step, #flow li').length") > 0,
         '03 六步在纸面有内容')

    # ── 4. 页数 ──
    r = call('Page.printToPDF', {'printBackground': True, 'paperWidth': 8.27, 'paperHeight': 11.69,
                                 'marginTop': 0, 'marginBottom': 0, 'marginLeft': 0, 'marginRight': 0})
    import base64
    pdf = base64.b64decode(r.get('data', ''))
    pages = len(re.findall(rb'/Type\s*/Page[^s]', pdf))
    need(pages > 0, 'PDF 生成成功', f'{len(pdf)} B')
    need(0 < pages <= MAX_PAGES, f'打印页数 ≤ {MAX_PAGES}', f'实际 {pages} 页')
    print(f'[info] A4 页数 {pages}，PDF {len(pdf):,} 字节')
finally:
    proc.terminate()
    shutil.rmtree(profile, ignore_errors=True)

print('\n结果：' + ('通过' if not fails else f'{len(fails)} 项失败'))
sys.exit(0 if not fails else 1)
