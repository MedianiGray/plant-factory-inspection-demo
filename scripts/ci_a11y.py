#!/usr/bin/env python3
"""云端无障碍门禁：启 headless Chrome，注入 axe-core，跑 WCAG 2A/2AA，违规必须为 0。"""
import json, os, subprocess, sys, time, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = 'file://' + os.path.join(ROOT, 'official.html')
CHROME = os.environ.get('CHROME_BIN') or 'chromium'
AXE_URL = 'https://cdn.jsdelivr.net/npm/axe-core@4.10.2/axe.min.js'
PORT = 9333

def wait_json(retries=40):
    for _ in range(retries):
        try:
            return json.load(urllib.request.urlopen(f'http://127.0.0.1:{PORT}/json', timeout=2))
        except Exception:
            time.sleep(0.5)
    raise SystemExit('Chrome 未就绪')

proc = subprocess.Popen(
    [CHROME, '--headless=new', '--no-sandbox', '--disable-gpu',
     f'--remote-debugging-port={PORT}', '--remote-allow-origins=*',
     '--user-data-dir=/tmp/ci-cdp', '--window-size=1440,900', 'about:blank'],
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    targets = wait_json()
    pages = [t for t in targets if t.get('type') == 'page']
    axe = urllib.request.urlopen(AXE_URL, timeout=30).read().decode()

    import websocket
    ws = websocket.create_connection(pages[0]['webSocketDebuggerUrl'], timeout=40, suppress_origin=True)
    seq = [0]

    def call(method, params=None, timeout=40):
        seq[0] += 1
        ws.send(json.dumps({'id': seq[0], 'method': method, 'params': params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = json.loads(ws.recv())
            if msg.get('id') == seq[0]:
                return msg
        raise SystemExit(f'{method} 超时')

    call('Runtime.enable')
    call('Network.enable')
    call('Network.setCacheDisabled', {'cacheDisabled': True})
    call('Page.navigate', {'url': PAGE})
    time.sleep(5)
    call('Runtime.evaluate', {'expression': axe})
    time.sleep(1)

    expr = ('axe.run(document,{runOnly:{type:"tag",values:["wcag2a","wcag2aa"]}})'
            '.then(r=>JSON.stringify({pass:r.passes.length,incomplete:r.incomplete.length,'
            'violations:r.violations.map(v=>({id:v.id,impact:v.impact,n:v.nodes.length}))}))')
    res = call('Runtime.evaluate', {'expression': expr, 'awaitPromise': True, 'returnByValue': True})
    data = json.loads(res['result']['result']['value'])
    ws.close()

    print(json.dumps(data, ensure_ascii=False, indent=1))
    if data['violations']:
        print(f"✗ {len(data['violations'])} 条违规，门禁不通过")
        sys.exit(1)
    print(f"✓ 0 违规（通过 {data['pass']} 项，待人工 {data['incomplete']} 项）")
finally:
    proc.terminate()
