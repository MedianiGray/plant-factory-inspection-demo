#!/usr/bin/env python3
"""云端接口回归测试：起本地 wrangler（miniflare + 本地 D1），逐条打接口并断言状态码。"""
import json, os, shutil, signal, subprocess, sys, time, urllib.request, urllib.error
from urllib.parse import quote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CLOUD = os.path.join(ROOT, 'cloud')
PORT = 8790
BASE = f'http://127.0.0.1:{PORT}'
PERSIST = '/tmp/d1-ci'

env = dict(os.environ, CI='1', WRANGLER_SEND_METRICS='false')
fails = []

def prep():
    shutil.rmtree(PERSIST, ignore_errors=True)
    print('· 建本地 D1 表')
    subprocess.run(['npx', '--no-install', 'wrangler', 'd1', 'execute', 'plant_factory',
                    '--local', f'--persist-to={PERSIST}', '--file=migrations/0001_init.sql'],
                   cwd=CLOUD, env=env, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(['npx', '--no-install', 'wrangler', 'd1', 'execute', 'plant_factory',
                    '--local', f'--persist-to={PERSIST}', '--file=migrations/0002_indexes.sql'],
                   cwd=CLOUD, env=env, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def start():
    print('· 启动 worker')
    p = subprocess.Popen(['npx', '--no-install', 'wrangler', 'dev', '--local', '--port', str(PORT),
                          f'--persist-to={PERSIST}',
                          '--var', f'ALLOWED_ORIGINS:http://127.0.0.1:{PORT},https://medianigray.github.io',
                          '--var', 'ADMIN_TOKEN:ci-token', '--test-scheduled'],
                         cwd=CLOUD, env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         preexec_fn=os.setsid)
    for _ in range(90):
        try:
            if urllib.request.urlopen(BASE + '/api/health', timeout=2).status == 200:
                return p
        except Exception:
            time.sleep(1)
    raise SystemExit('worker 未在 90s 内就绪')

def post(payload, origin=None):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(BASE + '/api/inquiry', data=data, method='POST',
                                 headers={'Content-Type': 'application/json',
                                          **({'Origin': origin} if origin else {})})
    try:
        r = urllib.request.urlopen(req, timeout=10)
        return r.status, json.loads(r.read() or b'{}')
    except urllib.error.HTTPError as e:
        try: body = json.loads(e.read() or b'{}')
        except Exception: body = {}
        return e.code, body

def expect(name, got, want):
    if got == want: print(f'[ok] {name} → {got}')
    else: fails.append(name); print(f'[FAIL] {name} → {got}，预期 {want}')

def main():
    prep()
    proc = start()
    try:
        code, body = post({'name': '覃', 'contact': 'a@b.co', 'spec': '6 层 · 120 ㎡ · 生菜'})
        expect('正常提交', code, 201)
        if body.get('id'): print(f'[ok] 返回 id {body["id"][:8]}…')
        else: fails.append('返回 id'); print('[FAIL] 无 id')

        expect('缺字段', post({'name': 'x', 'contact': '', 'spec': ''})[0], 422)
        expect('联系非法', post({'name': 'x', 'contact': 'abc', 'spec': 'y'})[0], 422)
        expect('超长棚型', post({'name': 'x', 'contact': 'a@b.co', 'spec': '长' * 300})[0], 422)
        expect('微信号带前缀可接受', post({'name': 'x', 'contact': '微信：wang_agri', 'spec': 'y'})[0], 201)
        expect('手机带前缀可接受', post({'name': 'x', 'contact': '手机 13800138000', 'spec': 'y'})[0], 201)
        expect('蜜罐', post({'name': 'bot', 'contact': 'a@b.co', 'spec': 'x', 'hp': '1'})[0], 400)

        for i in range(4):
            post({'name': f'n{i}', 'contact': f'a{i}@b.co', 'spec': 's'})
        expect('第 6 次限流', post({'name': 'n6', 'contact': 'a6@b.co', 'spec': 's'})[0], 429)

        # CORS
        req = urllib.request.Request(BASE + '/api/inquiry', method='OPTIONS',
                                     headers={'Origin': f'http://127.0.0.1:{PORT}'})
        try:
            r = urllib.request.urlopen(req, timeout=10); h = dict(r.headers)
        except urllib.error.HTTPError as e:
            h = dict(e.headers)
        expect('白名单源有 CORS 头', 'Access-Control-Allow-Origin' in h, True)

        req2 = urllib.request.Request(BASE + '/api/inquiry', method='OPTIONS',
                                      headers={'Origin': 'https://evil.example'})
        try:
            r2 = urllib.request.urlopen(req2, timeout=10); h2 = dict(r2.headers)
        except urllib.error.HTTPError as e:
            h2 = dict(e.headers)
        expect('陌生源无 CORS 头', 'Access-Control-Allow-Origin' in h2, False)

        # 未授权列表
        try:
            urllib.request.urlopen(BASE + '/api/inquiries', timeout=10); code3 = 200
        except urllib.error.HTTPError as e:
            code3 = e.code
        expect('无 token 列表', code3, 401)

        # 授权列表 + CSV
        def admin(path):
            req = urllib.request.Request(BASE + path, headers={'Authorization': 'Bearer ci-token'})
            r = urllib.request.urlopen(req, timeout=10)
            return r.status, r.headers.get('Content-Type', ''), r.read()

        code4, ctype, raw = admin('/api/inquiries')
        expect('带 token 列表', code4, 200)
        items = json.loads(raw).get('items', [])
        print(f'[ok] 列表条数 {len(items)}')

        code5, ctype5, raw5 = admin('/api/inquiries?format=csv')
        expect('CSV 导出', code5, 200)
        expect('CSV Content-Type', ctype5.split(';')[0], 'text/csv')
        body = raw5.decode('utf-8')
        expect('CSV 带 BOM', body.startswith('\ufeff'), True)
        expect('CSV 表头', body.splitlines()[0].strip('\ufeff'), '"id","name","contact","spec","created_at"')

        # 分页 / 搜索 / 统计 / 后台页
        code_l, _, raw_l = admin('/api/inquiries?limit=2')
        expect('limit=2 生效', len(json.loads(raw_l)['items']), 2)
        _, _, raw_q = admin('/api/inquiries?q=' + quote('6 层'))
        expect('搜索命中', any('6 层' in r['spec'] for r in json.loads(raw_q)['items']), True)
        _, _, raw_q0 = admin('/api/inquiries?q=zzz-not-exist')
        expect('搜索落空', len(json.loads(raw_q0)['items']), 0)
        _, _, raw_c = admin('/api/inquiries?format=csv&q=' + quote('6 层'))
        expect('CSV 支持过滤', '6 层' in raw_c.decode('utf-8'), True)

        def code_of(path, headers=None):
            req = urllib.request.Request(BASE + path, headers=headers or {})
            try:
                return urllib.request.urlopen(req, timeout=10).status
            except urllib.error.HTTPError as e:
                return e.code

        expect('无 token 统计', code_of('/api/stats'), 401)
        expect('错误 token 列表', code_of('/api/inquiries', {'Authorization': 'Bearer wrong'}), 401)
        _, _, raw_s = admin('/api/stats')
        st = json.loads(raw_s)
        expect('统计可读', st.get('ok'), True)
        expect('累计条数 > 0', st.get('total', 0) > 0, True)
        expect('近 7 日有数据', isinstance(st.get('last7'), list), True)

        req_adm = urllib.request.Request(BASE + '/admin')
        r_adm = urllib.request.urlopen(req_adm, timeout=10)
        expect('后台页 200', r_adm.status, 200)
        expect('后台页 Content-Type', r_adm.headers.get('Content-Type','').split(';')[0], 'text/html')
        expect('后台页带 CSP', 'Content-Security-Policy' in dict(r_adm.headers), True)
        expect('后台页禁 iframe', r_adm.headers.get('X-Frame-Options'), 'DENY')
        expect('未知路由 404', code_of('/api/nope'), 404)

        # 过期清理：插一条 120 天前的记录，触发 scheduled 后应被删掉
        old_date = '2026-07-01T00:00:00.000Z'
        subprocess.run(['npx', '--no-install', 'wrangler', 'd1', 'execute', 'plant_factory', '--local',
                        f'--persist-to={PERSIST}', '--command',
                        f"INSERT OR REPLACE INTO inquiries (id,name,contact,spec,ip_hash,created_at) "
                        f"VALUES ('legacy','old-row','a@b.co','s','h','{old_date}')"],
                       cwd=CLOUD, env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _, _, raw6 = admin('/api/inquiries?format=csv')
        expect('清理前含过期行', 'legacy' in raw6.decode('utf-8'), True)
        urllib.request.urlopen(BASE + '/__scheduled?cron=0+3+*+*+*', timeout=10).read()
        time.sleep(1)
        _, _, raw7 = admin('/api/inquiries?format=csv')
        expect('清理后过期行已删', 'legacy' in raw7.decode('utf-8'), False)
    finally:
        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)

    print('\n结果：' + ('通过' if not fails else f'{len(fails)} 项失败：{fails}'))
    sys.exit(0 if not fails else 1)

main()
