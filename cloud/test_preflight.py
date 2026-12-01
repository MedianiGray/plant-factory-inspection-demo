#!/usr/bin/env python3
"""preflight --live 的离线单测：用本地假 Cloudflare API 验证每种凭据情形的判定。

不联网、不需要真账号。它保证的是“体检脚本自己不会误判”：真 Token 明明能部署却被判红，
或者没权限却被判绿，都会在这里先暴露。
"""
import json, os, subprocess, sys, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRE = os.path.join(ROOT, 'cloud', 'preflight.py')
ACC = '0123456789abcdef0123456789abcdef'
OTHER = 'fedcba9876543210fedcba9876543210'

fails = []
def ok(m): print(f'[ok] {m}')
def bad(m): fails.append(m); print(f'[FAIL] {m}')

# ---- 假 API：行为由 SCRIPT 变量控制
MODE = {}
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def _send(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split('?')[0]
        p = lambda k, d=None: MODE.get(k, d)

        if path.endswith('/user/tokens/verify'):
            if p('token_ok') is False:
                return self._send(401, {'success': False, 'result': None,
                                        'errors': [{'code': 1000, 'message': 'Invalid API Token'}]})
            return self._send(200, {'success': True, 'result': {'status': p('token_status', 'active')}, 'errors': []})

        if path.endswith('/accounts'):
            accts = p('accounts', [{'id': ACC, 'name': 'My Account'}])
            return self._send(200, {'success': True, 'result': accts, 'errors': []})

        if path.endswith('/d1/database'):
            if p('d1_ok') is False:
                return self._send(403, {'success': False, 'result': None,
                                        'errors': [{'code': 10000, 'message': 'Authentication error'}]})
            return self._send(200, {'success': True, 'result': p('dbs', []), 'errors': []})

        if path.endswith('/workers/scripts'):
            if p('workers_ok') is False:
                return self._send(403, {'success': False, 'result': None,
                                        'errors': [{'code': 10000, 'message': 'Authentication error'}]})
            return self._send(200, {'success': True, 'result': p('scripts', []), 'errors': []})

        if path.rstrip('/').endswith('/accounts/' + ACC) or path.rstrip('/').endswith('/accounts/' + OTHER):
            return self._send(200, {'success': True, 'result': {'id': ACC, 'name': 'My Account'}, 'errors': []})

        return self._send(404, {'success': False, 'result': None, 'errors': [{'code': 1040, 'message': 'not found'}]})

srv = HTTPServer(('127.0.0.1', 0), H)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f'http://127.0.0.1:{port}/client/v4'

def run(mode, token='a' * 40, acc=None, extra=()):
    MODE.clear(); MODE.update(mode)
    env = dict(os.environ, CF_API_BASE=BASE, CLOUDFLARE_API_TOKEN=token)
    env.pop('CLOUDFLARE_ACCOUNT_ID', None)
    if acc: env['CLOUDFLARE_ACCOUNT_ID'] = acc
    r = subprocess.run([sys.executable, PRE, '--live', *extra], env=env, cwd=ROOT,
                       capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout + r.stderr

# 1) 一切正常，未配 Account ID → 自动探到唯一账号
code, out = run({'token_ok': True}, acc='')
assert code == 0, out
if '已用 Token 唯一可访问的账号' in out: ok('未配 Account ID 时自动探出唯一账号')
else: bad('自动探账号没生效：' + out)
if 'D1 可读' in out and '[FAIL]' not in out: ok('权限全通时判绿、无 FAIL')
else: bad('健康路径判红：' + out)

# 2) 一切正常，显式 Account ID
code, out = run({'token_ok': True}, acc=ACC)
if code == 0: ok('显式 Account ID 时判绿')
else: bad('显式 ID 路径判红：' + out)

# 3) 多账号且未配 → 必须红，并列出候选
code, out = run({'token_ok': True, 'accounts': [{'id': ACC, 'name': 'A'}, {'id': OTHER, 'name': 'B'}]}, acc='')
if code == 1 and '无法自动判定' in out and 'A(' in out: ok('多账号时判红并给候选')
else: bad('多账号判定不对：' + out[:400])

# 4) Token 无效 → 红，带 1000 的解释
code, out = run({'token_ok': False}, acc=ACC)
if code == 1 and 'Token 无效' in out: ok('无效 Token 判红并翻译 1000')
else: bad('无效 Token 判定不对：' + out[:400])

# 5) D1 无权限 → 红，且指到 D1
code, out = run({'token_ok': True, 'd1_ok': False}, acc=ACC)
if code == 1 and 'D1' in out and '缺' in out: ok('D1 权限不足判红并指明 D1')
else: bad('D1 缺权判定不对：' + out[:400])

# 6) Workers 无权限 → 红
code, out = run({'token_ok': True, 'workers_ok': False}, acc=ACC)
if code == 1 and 'Workers' in out: ok('Workers 权限不足判红')
else: bad('Workers 缺权判定不对：' + out[:400])

# 7) 有库时提示现有库名；有同名 Worker 时提示会覆盖
code, out = run({'token_ok': True, 'dbs': [{'name': 'plant_factory'}],
                 'scripts': [{'id': 'plant-factory-inquiry'}]}, acc=ACC)
if code == 0 and 'plant_factory' in out and '会覆盖' in out: ok('已存在库与同名 Worker 都给出提示')
else: bad('已有资源提示不对：' + out[:400])

# 8) --account-only 只吐 ID
MODE.clear(); MODE.update({'token_ok': True})
env = dict(os.environ, CF_API_BASE=BASE, CLOUDFLARE_API_TOKEN='a' * 40)
env.pop('CLOUDFLARE_ACCOUNT_ID', None)
r = subprocess.run([sys.executable, PRE, '--account-only'], env=env, cwd=ROOT,
                   capture_output=True, text=True, timeout=60)
if r.returncode == 0 and r.stdout.strip() == ACC: ok('--account-only 输出纯 ID')
else: bad(f'--account-only 输出不对：{r.returncode} {r.stdout!r} {r.stderr!r}')

srv.shutdown()
print('\n结果：' + ('通过' if not fails else f'{len(fails)} 项失败'))
sys.exit(0 if not fails else 1)
