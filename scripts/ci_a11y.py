#!/usr/bin/env python3
"""云端无障碍门禁：启 headless Chrome，注入 axe-core，跑 WCAG 2A/2AA，违规必须为 0。"""
import json, os, subprocess, sys, tempfile, time, urllib.request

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

PROFILE = tempfile.mkdtemp(prefix='a11y-cdp-')

proc = subprocess.Popen(
    [CHROME, '--headless=new', '--no-sandbox', '--disable-gpu',
     f'--remote-debugging-port={PORT}', '--remote-allow-origins=*',
     f'--user-data-dir={PROFILE}', '--window-size=1440,900', 'about:blank'],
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

    # 键盘焦点可见性：逐个 Tab，要求每个可聚焦元素都有 >=2px 描边
    badfocus = []
    saw_iframe = False
    for _ in range(49):
        for t in ('keyDown', 'keyUp'):
            call('Input.dispatchKeyEvent', {'type': t, 'key': 'Tab', 'code': 'Tab',
                                            'windowsVirtualKeyCode': 9, 'nativeVirtualKeyCode': 9})
        time.sleep(0.12)
        probe = ('(()=>{const a=document.activeElement;if(!a||a===document.body)return "BODY";'
                 'const cs=getComputedStyle(a);const w=parseFloat(cs.outlineWidth)||0;'
                 'const st=document.querySelector(".stage");'
                 'const ring=!!(st&&st.classList.contains("kb-focus"));'
                 'return (w>=2?1:0)+"~"+a.tagName+"~"+(a.id||"")+"~"+(ring?1:0);})()')
        r2 = call('Runtime.evaluate', {'expression': probe, 'returnByValue': True})
        val = r2['result']['result']['value']
        if val == 'BODY':
            continue
        parts = val.split('~')
        if parts[1] == 'IFRAME':
            # iframe 的焦点在外层文档不触发 :focus，改由内层 postMessage 点亮 .stage
            saw_iframe = True
            ring = parts[3]
            for _try in range(10):   # postMessage 异步回传，最多等 3 秒
                if ring == '1':
                    break
                time.sleep(0.3)
                r3 = call('Runtime.evaluate', {'expression': probe, 'returnByValue': True})
                ring = r3['result']['result']['value'].split('~')[3]
            if ring != '1':
                badfocus.append('IFRAME(no stage ring)')
            continue
        if parts[0] == '0':
            badfocus.append(f'{parts[1]}#{parts[2]}')
    if badfocus:
        print(f'✗ 焦点不可见 {len(badfocus)} 处：{badfocus[:6]}')
        sys.exit(1)
    print('✓ 键盘 49 次 Tab，焦点全部可见（>=2px 描边）')
    ws.close()

    print(json.dumps(data, ensure_ascii=False, indent=1))
    if data['violations']:
        print(f"✗ {len(data['violations'])} 条违规，门禁不通过")
        sys.exit(1)
    print(f"✓ 0 违规（通过 {data['pass']} 项，待人工 {data['incomplete']} 项）")
finally:
    proc.terminate()
