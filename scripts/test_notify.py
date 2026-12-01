#!/usr/bin/env python3
"""scripts/notify_feishu.sh 的离线单测：本地假 webhook，验报文结构、跳过路径与失败判定。

不联网、不需要真机器人。它保证的是：真配了 webhook 时，消息能发出去且内容是对的；
没配时也不会把流水线弄红。
"""
import json, os, subprocess, sys, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SH = os.path.join(ROOT, 'scripts', 'notify_feishu.sh')
LOG = '/tmp/notify-test.log'
TITLE = '线上体检失败（测试）'
fails = []

def ok(m): print(f'[ok] {m}')
def bad(m, extra=''): fails.append(m); print(f'[FAIL] {m}' + (f' | {extra}' if extra else ''))

open(LOG, 'w', encoding='utf-8').write(
    '一、四个页面\n  [ok] official.html 200\n  [FAIL] download/x.zip → 503\n结果：1 项失败\n')

CAPTURED = {}
class H(BaseHTTPRequestHandler):
    REPLY = {'code': 0, 'msg': 'success'}
    def log_message(self, *a): pass
    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        CAPTURED['body'] = self.rfile.read(n)
        CAPTURED['ctype'] = self.headers.get('Content-Type')
        body = json.dumps(self.REPLY).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

srv = HTTPServer(('127.0.0.1', 0), H)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
HOOK = f'http://127.0.0.1:{port}/open-apis/bot/v2/hook/test'

def run(webhook, run_url='https://example.com/run/1'):
    env = dict(os.environ)
    env.pop('FEISHU_WEBHOOK', None)
    if webhook: env['FEISHU_WEBHOOK'] = webhook
    env['RUN_URL'] = run_url
    r = subprocess.run(['bash', SH, LOG, TITLE], env=env, capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout + r.stderr

# 1) 没配 webhook → 跳过但退出 0
code, out = run('')
if code == 0 and '跳过' in out: ok('未配 webhook 时跳过且退出 0')
else: bad('未配 webhook 的跳过路径不对', f'{code} {out}')

# 2) 正常推送 → 报文合规
code, out = run(HOOK)
if code == 0: ok('推送成功退出 0')
else: bad('推送失败', f'{code} {out}')
body = CAPTURED.get('body') or b''
try:
    msg = json.loads(body)
except Exception as e:
    msg = None; bad('报文不是 JSON', str(e)[:60])
if msg:
    if msg.get('msg_type') == 'text': ok('msg_type = text')
    else: bad(f"msg_type 是 {msg.get('msg_type')}")
    text = (msg.get('content') or {}).get('text', '')
    if TITLE in text: ok('标题进了正文')
    else: bad('正文缺标题')
    if 'download/x.zip → 503' in text: ok('日志里的失败行进了正文')
    else: bad('正文缺失败细节')
    if 'https://example.com/run/1' in text: ok('附上了运行链接')
    else: bad('正文缺运行链接')
    if len(text) < 1500: ok(f'正文长度 {len(text)}，没超飞书限制')
    else: bad(f'正文 {len(text)} 字符，可能超限')
    if CAPTURED.get('ctype', '').startswith('application/json'): ok('Content-Type 正确')
    else: bad(f"Content-Type 是 {CAPTURED.get('ctype')}")

# 3) webhook 返回非 0 → 明确失败
H.REPLY = {'code': 19001, 'msg': 'param invalid'}
code, out = run(HOOK)
if code != 0 and '异常' in out: ok('webhook 返回错误码时退出非 0')
else: bad('错误码没被判失败', f'{code} {out}')

# 4) 日志文件不存在 → 明确失败，不静默
env = dict(os.environ, FEISHU_WEBHOOK=HOOK)
r = subprocess.run(['bash', SH, '/tmp/nope.log', TITLE], env=env, capture_output=True, text=True, timeout=30)
if r.returncode != 0 and '不存在' in (r.stdout + r.stderr): ok('日志缺失时明确报错')
else: bad('日志缺失没被拦住', r.stdout + r.stderr)

srv.shutdown()
print('\n结果：' + ('通过' if not fails else f'{len(fails)} 项失败'))
sys.exit(0 if not fails else 1)
