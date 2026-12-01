#!/usr/bin/env python3
"""离线包下载回归：核对 SHA-256 后再存盘，通道不通/给错版本要自动换道。

模拟四件事（全部本地，不碰真实网络、不产生真实下载记录）：
  1. 第一条通道给的就是这一版          → 直接存盘，状态说"已核对通过"
  2. 第一条通道给的是旧包（哈希不符）  → 自动换第二条，存下的是正确文件
  3. 一条 503、一条旧包                → 都核对不过，交回浏览器直接下载
  4. 浏览器没有 WebCrypto              → 不拦截，走原生锚点下载

用法：CHROME_BIN=/usr/local/bin/chromium python3 scripts/dl_test.py
"""
import base64
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import websocket

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = os.path.join(ROOT, 'official.html')
ZIP = os.path.join(ROOT, 'download', 'plant-factory-demo-1.6.0.zip')
CHROME = os.environ.get('CHROME_BIN') or shutil.which('chromium') or shutil.which('google-chrome')
PORT = random.randint(8400, 8900)
CDP = random.randint(9500, 9900)
DLDIR = '/tmp/dl-test-%d' % PORT

ZIP_BYTES = open(ZIP, 'rb').read()
ZIP_SHA = hashlib.sha256(ZIP_BYTES).hexdigest()
OLD_BYTES = ZIP_BYTES + '\n<!-- 上一版遗留在镜像 CDN 上的旧包 -->\n'.encode()

fails = []


def ok(m):
    print('[ok] ' + m)


def bad(m):
    fails.append(m)
    print('[FAIL] ' + m)


def need(cond, label, extra=''):
    if cond:
        ok(label)
    else:
        bad(label + (' | ' + str(extra) if extra else ''))


class Stub(BaseHTTPRequestHandler):
    log = []

    def log_message(self, *a):
        pass

    def _send(self, code, body=b'', ctype='application/octet-stream'):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_GET(self):
        p = self.path.split('?')[0]
        Stub.log.append(p)
        if p in ('/', '/official.html'):
            return self._send(200, open(PAGE, 'rb').read(), 'text/html; charset=utf-8')
        if p in ('/__good.zip', '/download/plant-factory-demo-1.6.0.zip'):
            return self._send(200, ZIP_BYTES, 'application/zip')
        if p == '/__old.zip':
            return self._send(200, OLD_BYTES, 'application/zip')
        if p == '/__503':
            return self._send(503, b'service unavailable', 'text/plain')
        if p.startswith('/download/'):
            return self._send(404, b'no')
        return self._send(404, b'no')


class Chrome:
    def __init__(self):
        self.p = subprocess.Popen(
            [CHROME, '--headless=new', '--no-sandbox', '--disable-gpu',
             '--remote-debugging-port=%d' % CDP, '--remote-allow-origins=*',
             '--user-data-dir=/tmp/dl-cdp-%d' % CDP],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            try:
                v = json.load(urllib.request.urlopen('http://127.0.0.1:%d/json/version' % CDP, timeout=2))
                break
            except Exception:
                time.sleep(0.4)
        else:
            sys.exit('Chrome 没起来')
        self.n = [0]
        self.ws = websocket.create_connection(v['webSocketDebuggerUrl'], timeout=120, suppress_origin=True)
        self._bc('Browser.setDownloadBehavior',
                 {'behavior': 'allow', 'downloadPath': DLDIR, 'eventsEnabled': True})
        t = self._bc('Target.createTarget', {'url': 'about:blank'})
        a = self._bc('Target.attachToTarget', {'targetId': t['result']['targetId'], 'flatten': True})
        self.sid = a['result']['sessionId']
        self.call('Page.enable')
        self.call('Runtime.enable')

    def _bc(self, m, p):
        self.n[0] += 1
        self.ws.send(json.dumps({'id': self.n[0], 'method': m, 'params': p}))
        while True:
            x = json.loads(self.ws.recv())
            if x.get('id') == self.n[0]:
                return x

    def call(self, m, p=None):
        self.n[0] += 1
        self.ws.send(json.dumps({'id': self.n[0], 'method': m, 'params': p or {}, 'sessionId': self.sid}))
        while True:
            x = json.loads(self.ws.recv())
            if x.get('id') == self.n[0]:
                return x

    def ev(self, expr):
        r = self.call('Runtime.evaluate', {'expression': expr, 'returnByValue': True, 'awaitPromise': True})
        if 'exceptionDetails' in r.get('result', {}):
            return None
        return r.get('result', {}).get('result', {}).get('value')

    def goto(self, url, wait=1.5):
        self.call('Page.navigate', {'url': url})
        time.sleep(wait)

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass
        self.p.terminate()


def wait_download(seconds=12):
    """等一个落盘完成（.crdownload 消失），返回文件路径或 None。"""
    t0 = time.time()
    while time.time() - t0 < seconds:
        files = [f for f in os.listdir(DLDIR) if not f.endswith('.crdownload')] if os.path.isdir(DLDIR) else []
        if files:
            return os.path.join(DLDIR, files[0])
        time.sleep(0.4)
    return None


def run_case(c, label, channels, expect, prepare=None):
    shutil.rmtree(DLDIR, ignore_errors=True)
    os.makedirs(DLDIR, exist_ok=True)
    Stub.log.clear()
    # 每个用例新开一页，避免上一轮的状态残留
    c.call('Page.navigate', {'url': 'about:blank'})
    time.sleep(0.3)
    c.goto('http://127.0.0.1:%d/official.html' % PORT)
    if prepare:
        c.ev(prepare)
    c.ev("""(function(){
      var a=document.querySelector('[data-ch]');
      a.setAttribute('data-ch', %s);
      a.scrollIntoView({block:'center'});
      return a.getAttribute('data-ch');
    })()""" % json.dumps(channels))
    time.sleep(0.4)
    c.ev("document.querySelector('[data-ch]').click()")
    time.sleep(expect.get('wait', 3))
    state = c.ev("(document.getElementById('dl-state')||{}).textContent") or ''
    url = c.ev('location.href') or ''
    return state, url


def main():
    srv = ThreadingHTTPServer(('127.0.0.1', PORT), Stub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    os.makedirs(DLDIR, exist_ok=True)
    c = Chrome()
    try:
        # 1) 第一通道正确
        state, _ = run_case(c, 'good-first', '/__good.zip|/__old.zip', {})
        f = wait_download()
        need('已核对通过' in state, '正确通道：状态说已核对通过', state)
        need(f is not None, '正确通道：文件确实落盘')
        if f:
            need(hashlib.sha256(open(f, 'rb').read()).hexdigest() == ZIP_SHA,
                 '正确通道：落盘文件就是页面声明的那一版')

        # 2) 第一通道是旧包 → 自动换第二通道
        state, _ = run_case(c, 'stale-first', '/__old.zip|/__good.zip', {})
        f = wait_download()
        need(Stub.log.count('/__old.zip') >= 1 and Stub.log.count('/__good.zip') >= 1,
             '旧包在首位：确实换到了第二条通道（服务端收到两次取包）', Stub.log)
        need('已核对通过' in state, '旧包在首位：最终仍核对通过', state)
        if f:
            need(hashlib.sha256(open(f, 'rb').read()).hexdigest() == ZIP_SHA,
                 '旧包在首位：换道后落盘的是正确文件（而不是把旧包存下来）')

        # 3) 503 + 旧包 → 都核对不过，交回浏览器直接下载
        state, url = run_case(c, 'all-bad', '/__503|/__old.zip', {'wait': 5})
        f = wait_download(3)
        need('直接下载' in state or '__503' in url or '__old' in url,
             '两条都不行：交回浏览器直接下载', state + ' / ' + url)
        need((('直接下载' in state) or ('__503' in url) or ('__old' in url))
             and '已核对通过' not in state,
             '两条都不行：如实交回浏览器，不谎报核对通过', state + ' / ' + url)

        # 4) 没有 WebCrypto → 不拦截，锚点原生下载
        prep = "try{window.fetch=undefined}catch(e){};'ok'"
        shutil.rmtree(DLDIR, ignore_errors=True)
        os.makedirs(DLDIR, exist_ok=True)
        c.goto('http://127.0.0.1:%d/official.html' % PORT)
        c.ev(prep)
        c.ev("""(function(){var a=document.querySelector('[data-ch]');
                 a.setAttribute('data-ch','/__good.zip');a.click();})()""")
        f = wait_download(8)
        need(f is not None, '无 WebCrypto：锚点原生下载照常可用')
    finally:
        c.close()
        srv.shutdown()
        shutil.rmtree(DLDIR, ignore_errors=True)
    print('\n结果：' + ('通过' if not fails else '%d 项失败' % len(fails)))
    sys.exit(0 if not fails else 1)


if __name__ == '__main__':
    main()
