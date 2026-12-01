#!/usr/bin/env python3
"""部署前置体检。

两种模式：
  python3 cloud/preflight.py --shape        离线，只查配置与文件形状（CI 常跑，不需要任何凭据）
  python3 cloud/preflight.py --live         联网，查 Token 是否有效、账号 ID 对不对、D1 与
                                            Workers 权限够不够（本地有凭据时用，部署前先跑一次）

它只读不写：不改 wrangler.toml、不建库、不部署。目的是把“跑到一半才炸”变成“提前一条话说清
缺什么、去哪儿补”。凭据的获取步骤见 cloud/GET-CREDENTIALS.md。
"""
import argparse, json, os, re, shutil, subprocess, sys, tempfile, urllib.error, urllib.request

CLOUD = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(CLOUD)
PAGE = os.path.join(ROOT, 'official.html')
API = os.environ.get('CF_API_BASE', 'https://api.cloudflare.com/client/v4')
fails, warns = [], []
def ok(m): print(f'  [ok]   {m}')
def bad(m, hint=''): fails.append(m); print(f'  [FAIL] {m}' + (f'\n         → {hint}' if hint else ''))
def warn(m): warns.append(m); print(f'  [warn] {m}')
def need(c, label, hint=''):
    if c: ok(label)
    else: bad(label, hint)


# ---------------------------------------------------------------- shape
def check_shape():
    print('一、文件与配置形状')

    # wrangler.toml
    try:
        import tomllib
        cfg = tomllib.load(open(os.path.join(CLOUD, 'wrangler.toml'), 'rb'))
        ok('wrangler.toml 可解析')
    except Exception as e:
        bad('wrangler.toml 解析失败', str(e)); return
    need(cfg.get('name') == 'plant-factory-inquiry', 'Worker 名为 plant-factory-inquiry', cfg.get('name'))
    need(os.path.isfile(os.path.join(CLOUD, cfg.get('main', ''))), f"入口 {cfg.get('main')} 存在")
    d1 = (cfg.get('d1_databases') or [{}])[0]
    need(d1.get('binding') == 'DB', 'D1 绑定名为 DB')
    dbid = d1.get('database_id', '')
    if dbid == '00000000-0000-4000-8000-000000000000':
        warn('database_id 仍是占位值——正常，流水线/脚本会在部署前注入真实值')
    else:
        need(bool(re.fullmatch(r'[0-9a-f-]{36}', dbid)), 'database_id 已是真实值')
    mig = d1.get('migrations_dir', 'migrations')
    mdir = os.path.join(CLOUD, mig)
    files = sorted(f for f in os.listdir(mdir) if f.endswith('.sql'))
    need(len(files) >= 1, f'迁移目录有 {len(files)} 个 SQL')
    need(files == sorted(files), '迁移文件按序号排列', files)

    # 迁移里的建表语句必须是幂等的，否则重复执行会炸
    names, defs = set(), {}
    for f in files:
        body = open(os.path.join(mdir, f), encoding='utf-8').read()
        for kw in ('CREATE TABLE', 'CREATE INDEX'):
            for m in re.finditer(kw + r'(?! IF NOT EXISTS)', body):
                bad(f'{f} 有非幂等的 {kw}', '改成 ' + kw + ' IF NOT EXISTS，重复执行才不会失败')
        for m in re.finditer(r'CREATE INDEX IF NOT EXISTS (\w+) ON (\w+) \(([^)]*)\)', body):
            name, table, cols = m.group(1), m.group(2), re.sub(r'\s+', ' ', m.group(3)).strip()
            if name in names:
                warn(f'索引名 {name} 在迁移里重复定义')
            key = (table, cols)
            if key in defs and defs[key] != name:
                warn(f'索引 {name} 与 {defs[key]} 同表同列（{table}: {cols}），纯重复，可删一条')
            names.add(name); defs.setdefault(key, name)

    # Worker 必备路由与安全项
    # worker.js 只是入口壳，真正的路由/校验/哈希/比较都在 handler.js；
    # 两块合起来才是「Worker 处理什么」的真相，缺一块会误报。
    wj = ''
    for f in ('worker.js', 'handler.js'):
        wj += open(os.path.join(CLOUD, f), encoding='utf-8').read()
    for route in ('/api/inquiry', '/api/health', '/api/inquiries', '/api/stats', '/admin'):
        need(route in wj, f'Worker 处理 {route}')
    need("crypto.subtle.digest('SHA-256'" in wj and 'ip_hash' in wj, 'IP 经 SHA-256 后只存哈希')
    need('function sameToken' in wj and 'diff |= ' in wj, '口令用逐字节累积比较，不按字符提前返回')
    crons = (cfg.get('triggers') or {}).get('crons') or []
    need(bool(crons), f'定时清理已配置：{crons}')
    need('async scheduled' in wj, 'Worker 实现了 scheduled 处理器')

    # 页面侧
    src = open(PAGE, encoding='utf-8').read()
    need(len(re.findall(r"var CLOUD = '[^']*';", src)) == 1, '官网页有且只有一个 CLOUD 常量')
    origins = (cfg.get('vars') or {}).get('ALLOWED_ORIGINS', '')
    need('https://medianigray.github.io' in origins, 'CORS 白名单含站点来源')
    need('null' not in origins.split(','), 'CORS 白名单没有 null（沙箱来源不该放行）')
    need('himegikudirtsir@outlook.com' not in src, '官网页无明文邮箱')

    # bind-url.py 往返自测：在临时副本上写地址再清空，确认只改一处
    with tempfile.TemporaryDirectory() as tmp:
        cp = os.path.join(tmp, 'official.html')
        shutil.copy(PAGE, cp)
        py = sys.executable
        subprocess.run([py, os.path.join(CLOUD, 'bind-url.py'), cp,
                        'https://example.workers.dev'], check=True, capture_output=True)
        got = open(cp, encoding='utf-8').read()
        subprocess.run([py, os.path.join(CLOUD, 'bind-url.py'), cp, ''], check=True, capture_output=True)
        # 再写回原值：真实往返（原文可能已经接了 Worker，不能假设它是空的）
        cur = (re.search(r"var CLOUD = '([^']*)';", src) or [None, ''])[1]
        subprocess.run([py, os.path.join(CLOUD, 'bind-url.py'), cp, cur], check=True, capture_output=True)
        back = open(cp, encoding='utf-8').read()
        need("var CLOUD = 'https://example.workers.dev';" in got, 'bind-url.py 能写入地址')
        need(back == src, 'bind-url.py 写入→清空→写回原值后与原文逐字一致', '往返有差异，说明改到了别处')


# ---------------------------------------------------------------- live
def api(path, token, method='GET'):
    req = urllib.request.Request(API + path, method=method,
                                 headers={'Authorization': f'Bearer {token}',
                                          'User-Agent': 'plant-factory-preflight'})
    try:
        return json.load(urllib.request.urlopen(req, timeout=25)), None
    except urllib.error.HTTPError as e:
        try:
            body = json.load(e)
        except Exception:
            body = {}
        errs = body.get('errors') or []
        return body, {'status': e.code,
                      'code': (errs[0].get('code') if errs else None),
                      'msg': '; '.join(f'{x.get("code")}: {x.get("message")}' for x in errs) or f'HTTP {e.code}'}
    except Exception as e:
        return None, {'status': 0, 'code': None, 'msg': f'网络不通：{e}'}


def discover_account(token):
    """Token 能访问的账号。只有一个就直接用，省掉手动抄 Account ID 这一步。"""
    body, err = api('/accounts', token)
    if err:
        return None, err
    accts = body.get('result') or []
    if len(accts) == 1:
        return accts[0].get('id'), None
    return accts or None, None


def check_live():
    print('二、凭据与账号权限（联网）')
    token = os.environ.get('CLOUDFLARE_API_TOKEN', '').strip()
    account = os.environ.get('CLOUDFLARE_ACCOUNT_ID', '').strip()

    if not token:
        bad('没有 CLOUDFLARE_API_TOKEN', '去 https://dash.cloudflare.com/profile/api-tokens 创建，'
            '权限至少 Account → Workers Scripts → Edit 与 Account → D1 → Edit；步骤见 cloud/GET-CREDENTIALS.md')
        return

    if not re.fullmatch(r'[A-Za-z0-9_-]{38,44}', token):
        warn(f'Token 长度 {len(token)}，真 Token 一般 40 个字符左右；若已回显占位符请重设 Secret')

    if not account:
        got, err = discover_account(token)
        if err:
            bad(f"探不出账号：{err['msg']}", 'Token 无效时无法列账号；也可手动配 CLOUDFLARE_ACCOUNT_ID')
            return
        if isinstance(got, str):
            account = got
            warn(f'未配 CLOUDFLARE_ACCOUNT_ID，已用 Token 唯一可访问的账号：{account}')
        else:
            bad(f'Token 可访问 {len(got)} 个账号，无法自动判定',
                '请显式配 CLOUDFLARE_ACCOUNT_ID；候选：' + ', '.join(f'{a.get("name")}({a.get("id")})' for a in got))
            return
    need(bool(re.fullmatch(r'[0-9a-f]{32}', account)), 'Account ID 形如 32 位十六进制',
         f'当前是 {account!r}，长度 {len(account)}')

    body, err = api('/user/tokens/verify', token)
    if err:
        hint = {1000: 'Token 无效——已撤销、复制不全，或根本不是 API Token',
                9109: 'Token 无权访问该账号',
                6003: 'Token 格式不对——多半复制时带了空格、引号或换行',
                10001: 'Token 已停用'}.get(err['code'], '对照 cloud/GET-CREDENTIALS.md 重新建一个 Token')
        bad(f"Token 校验失败：{err['msg']}", f"{hint}（HTTP {err['status']}）")
        return
    st = (body.get('result') or {}).get('status')
    need(st == 'active', f'Token 状态 {st}', '不是 active 说明被停用或过期')

    body, err = api(f'/accounts/{account}', token)
    if err:
        bad(f"账号不可读：{err['msg']}",
            f"Token 可能没勾 Account Settings → Read，或 Account ID 写错（Account ID 也能在仪表盘右栏复制）")
        return
    ok('账号可读：' + str((body.get('result') or {}).get('name', '?')))

    dbs, err = api(f'/accounts/{account}/d1/database', token)
    if err:
        bad(f"D1 列表拉不到：{err['msg']}", 'Token 缺 Account → D1 → Edit 权限')
    else:
        names = [d.get('name') for d in (dbs.get('result') or [])]
        ok(f'D1 可读，现有库：{names or "（无）"}')
        if 'plant_factory' not in names:
            warn('还没有 plant_factory 库——部署时会自动创建')

    scripts, err = api(f'/accounts/{account}/workers/scripts', token)
    if err:
        bad(f"Workers 脚本列表拉不到：{err['msg']}", 'Token 缺 Account → Workers Scripts → Edit 权限')
    else:
        exist = [s.get('id') for s in (scripts.get('result') or [])]
        if 'plant-factory-inquiry' in exist:
            warn('已存在同名 Worker，部署会覆盖它（同账号可接受）')
        else:
            ok('Workers 可读，尚未有同名 Worker')


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--shape', action='store_true', help='离线检查配置与文件形状')
    g.add_argument('--live', action='store_true', help='联网检查凭据与权限')
    g.add_argument('--account-only', action='store_true',
                   help='只把 Token 能访问的账号 ID 打到 stdout（给流水线用），探不到退出码 3')
    a = ap.parse_args()
    if a.account_only:
        token = os.environ.get('CLOUDFLARE_API_TOKEN', '').strip()
        if not token:
            print('CLOUDFLARE_API_TOKEN 为空', file=sys.stderr); sys.exit(3)
        got, err = discover_account(token)
        if err or not isinstance(got, str):
            print(f'探不到唯一账号：{err or "多个账号，请显式配置"}', file=sys.stderr); sys.exit(3)
        print(got); sys.exit(0)
    check_shape()
    if a.live:
        print()
        check_live()
    print(f'\n结果：{len(fails)} 项失败，{len(warns)} 项提醒')
    if fails:
        print('失败项都在上面逐条写了原因和补法，修完重跑即可。')
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
