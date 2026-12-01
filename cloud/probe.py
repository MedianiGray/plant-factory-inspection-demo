#!/usr/bin/env python3
"""公开地址验收探针：对一个已经在跑的询盘接口做黑盒验收。

它不看代码、不读数据库，只从外面按访客的方式打接口——所以对 workers.dev、隧道地址、
本机 wrangler dev 都同样适用。部署完跑一遍，绿了才算“真的能用”。

  python3 cloud/probe.py --base https://xxx.workers.dev --origin https://medianigray.github.io
  python3 cloud/probe.py --base https://xxx.workers.dev --origin https://medianigray.github.io --token 口令
  python3 cloud/probe.py --base https://站点/.../official.html --page-only        # 只查页面绑定
  python3 cloud/probe.py --local-dev                                            # 自己起本地服务全量跑

默认不测限流（会往库里写 6 条真实记录），要测加 --rate。
"""
import argparse, json, os, re, shutil, signal, subprocess, sys, time, urllib.error, urllib.request

CLOUD = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(CLOUD)
ORIGIN_DEFAULT = 'https://medianigray.github.io'

res = {'ok': 0, 'fail': [], 'skip': []}
def ok(m): res['ok'] += 1; print(f'  [ok]   {m}')
def bad(m, extra=''): res['fail'].append(m); print(f'  [FAIL] {m}' + (f'\n         → {extra}' if extra else ''))
def skip(m, why): res['skip'].append(m); print(f'  [skip] {m}（{why}）')
def need(c, label, extra=''):
    ok(label) if c else bad(label, extra)


def req(base, path, method='GET', body=None, headers=None, timeout=20):
    url = base.rstrip('/') + path
    data = json.dumps(body).encode() if body is not None else None
    h = {'User-Agent': 'plant-factory-probe'}
    if body is not None: h['Content-Type'] = 'application/json'
    h.update(headers or {})
    r = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        resp = urllib.request.urlopen(r, timeout=timeout)
        return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()
    except Exception as e:
        return 0, {}, str(e).encode()


def hdr(headers, name):
    for k, v in headers.items():
        if k.lower() == name.lower(): return v
    return ''


def probe_api(base, origin, token, rate):
    print('一、存活与跨域')
    st, h, b = req(base, '/api/health')
    need(st == 200, f'/api/health 200（实际 {st}）', b[:200].decode('utf-8', 'ignore'))
    if st == 200:
        try:
            ok('健康响应是 JSON' if json.loads(b).get('ok') is not False else '健康响应 ok=false')
        except Exception:
            bad('健康响应不是 JSON')

    st, h, _ = req(base, '/api/inquiry', 'OPTIONS', headers={'Origin': origin})
    need(hdr(h, 'access-control-allow-origin') == origin,
         f'白名单来源反射 CORS（{hdr(h, "access-control-allow-origin") or "无"}）')

    st, h, _ = req(base, '/api/inquiry', 'OPTIONS', headers={'Origin': 'https://evil.example'})
    need(hdr(h, 'access-control-allow-origin') == '',
         f'陌生来源没有 CORS 头（实际 {hdr(h, "access-control-allow-origin") or "无"}）')

    print('二、入参把关')
    st, _, _ = req(base, '/api/inquiry', 'POST', {'name': 'x'}, {'Origin': origin})
    need(st == 422, f'缺字段 422（实际 {st}）')
    st, _, _ = req(base, '/api/inquiry', 'POST',
                   {'name': 'x', 'contact': '不是联系方式@#$', 'spec': '叶菜'}, {'Origin': origin})
    need(st == 422, f'联系方式非法 422（实际 {st}）')
    st, _, _ = req(base, '/api/inquiry', 'POST',
                   {'name': 'x' * 41, 'contact': 'a@b.cn', 'spec': '叶菜'}, {'Origin': origin})
    need(st == 422, f'超长称呼 422（实际 {st}）')
    st, _, _ = req(base, '/api/inquiry', 'POST',
                   {'name': 'bot', 'contact': 'a@b.cn', 'spec': '叶菜', 'hp': '1'}, {'Origin': origin})
    need(st == 400, f'蜜罐被填 400（实际 {st}）')

    print('三、正常投递')
    st, _, b = req(base, '/api/inquiry', 'POST',
                   {'name': '探针', 'contact': 'probe@example.com', 'spec': '探针自测，可删'},
                   {'Origin': origin})
    need(st == 201, f'合法提交 201（实际 {st}）', b[:200].decode('utf-8', 'ignore'))
    if st == 201:
        try: need(bool(json.loads(b).get('id')), '返回里有 id')
        except Exception: bad('201 响应不是 JSON')

    print('四、鉴权与后台')
    for path, name in (('/api/inquiries', '列表'), ('/api/stats', '统计')):
        st, _, _ = req(base, path)
        need(st == 401, f'无口令访问{name} 401（实际 {st}）')
    if token:
        st, _, b = req(base, '/api/inquiries', headers={'Authorization': f'Bearer {token}'})
        need(st == 200, f'带口令访问列表 200（实际 {st}）', b[:160].decode('utf-8', 'ignore'))
        st, h, b = req(base, '/api/inquiries?format=csv&limit=200',
                       headers={'Authorization': f'Bearer {token}'})
        need(st == 200 and hdr(h, 'content-type').startswith('text/csv'),
             f'CSV 导出 text/csv（实际 {st} / {hdr(h, "content-type") or "无"}）')
        if st == 200:
            need(b.startswith(b'\xef\xbb\xbf'), 'CSV 带 BOM（Excel 直开不乱码）')
            need(b'"id"' in b or b'"created_at"' in b, 'CSV 有表头')
        st, _, _ = req(base, '/api/inquiries', headers={'Authorization': 'Bearer wrong-token'})
        need(st == 401, f'错口令 401（实际 {st}）')
    else:
        skip('带口令的列表/CSV 断言', '没传 --token')

    st, h, b = req(base, '/admin')
    need(st == 200, f'后台页 200（实际 {st}）')
    need('default-src' in hdr(h, 'content-security-policy'), f'后台页带 CSP（{hdr(h, "content-security-policy") or "无"}）')
    need(hdr(h, 'x-frame-options') == 'DENY', f'后台页禁被嵌套（{hdr(h, "x-frame-options") or "无"}）')

    print('五、兜底')
    st, _, _ = req(base, '/no-such-route')
    need(st == 404, f'未知路由 404（实际 {st}）')

    if rate:
        print('六、限流（会写入多条记录）')
        codes = []
        for i in range(6):
            st, _, _ = req(base, '/api/inquiry', 'POST',
                           {'name': f'r{i}', 'contact': 'probe@example.com', 'spec': '限流自测'},
                           {'Origin': origin})
            codes.append(st)
        need(429 in codes, f'连续提交出现 429（实测 {codes}）',
             '没出现 429：可能阈值不是 5/小时，或 IP 哈希盐值在变')
    else:
        skip('限流断言', '未加 --rate（避免往真实库里灌记录）')


def probe_page(page_url, base):
    print(f'七、页面绑定（{page_url}）')
    if os.path.isfile(page_url):          # 也接受本地文件，方便提交前就验收
        src = open(page_url, encoding='utf-8').read()
    else:
        st, _, b = req(page_url, '')
        if st != 200:
            bad(f'页面拉不到（实际 {st}）', '站点可能是 Pages 冷启动，重试一次再判')
            return
        src = b.decode('utf-8', 'ignore')
    m = re.search(r"var CLOUD = '([^']*)';", src)
    if not m:
        bad('页面里找不到 CLOUD 常量')
        return
    got = m.group(1)
    if not got:
        bad('页面还没接云端（CLOUD 为空）', '跑 bind-url.py 写地址，或部署流水线的回写步骤')
    elif base and got.rstrip('/') != base.rstrip('/'):
        bad(f'页面指向 {got}，与本次验收的 {base} 不一致')
    else:
        ok(f'页面已指向 {got}')
    need('himegikudirtsir@outlook.com' not in src, '页面无明文邮箱')


# ------------------------------------------------------------------ 本地自起服务
def local_dev(port, persist):
    env = dict(os.environ, CI='1', WRANGLER_SEND_METRICS='false')
    shutil.rmtree(persist, ignore_errors=True)
    for mig in ('0001_init.sql', '0002_indexes.sql'):
        subprocess.run(['npx', '--no-install', 'wrangler', 'd1', 'execute', 'plant_factory',
                        '--local', f'--persist-to={persist}', f'--file=migrations/{mig}'],
                       cwd=CLOUD, env=env, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    p = subprocess.Popen(['npx', '--no-install', 'wrangler', 'dev', '--local', '--port', str(port),
                          f'--persist-to={persist}',
                          '--var', f'ALLOWED_ORIGINS:{ORIGIN_DEFAULT},http://127.0.0.1:{port}',
                          '--var', 'ADMIN_TOKEN:probe-token', '--test-scheduled'],
                         cwd=CLOUD, env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         preexec_fn=os.setsid)
    base = f'http://127.0.0.1:{port}'
    for _ in range(90):
        st, _, _ = req(base, '/api/health')
        if st == 200: return p, base
        time.sleep(1)
    raise SystemExit('本地服务 90 秒内没起来')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base', help='接口根地址，如 https://xxx.workers.dev')
    ap.add_argument('--origin', default=ORIGIN_DEFAULT, help='站点来源（CORS 白名单里那个）')
    ap.add_argument('--token', help='后台口令；不给就跳过鉴权相关断言')
    ap.add_argument('--page', help='官网页完整地址；给了就顺带查页面是否已绑定该接口')
    ap.add_argument('--page-only', action='store_true', help='只查页面绑定，不打接口')
    ap.add_argument('--rate', action='store_true', help='额外测限流（会写 6 条记录）')
    ap.add_argument('--local-dev', action='store_true', help='自己起本地 wrangler dev + 本地 D1 后全量跑')
    a = ap.parse_args()

    proc = None
    try:
        if a.local_dev:
            port = int(os.environ.get('PROBE_PORT', '8791'))
            print(f'· 起本地服务 :{port}')
            proc, base = local_dev(port, '/tmp/d1-probe')
            a.base, a.origin, a.token = base, f'http://127.0.0.1:{port}', 'probe-token'
            print(f'· 就绪 {base}')
        if not a.page_only:
            if not a.base:
                ap.error('要么给 --base，要么加 --local-dev')
            probe_api(a.base, a.origin, a.token, a.rate)
        if a.page:
            print()
            probe_page(a.page, a.base)
    finally:
        if proc is not None:
            try: os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except Exception: pass

    print(f"\n结果：{res['ok']} 项通过，{len(res['fail'])} 项失败，{len(res['skip'])} 项跳过")
    if res['fail']:
        print('失败项：' + '；'.join(res['fail']))
    sys.exit(1 if res['fail'] else 0)


if __name__ == '__main__':
    main()
