#!/usr/bin/env python3
"""直接查 D1 里的询盘，不经过 workers.dev。

适用场景：本机 / 校园网对 *.workers.dev 的 DNS 被改写，页面和 /admin 都打不开，
但 api.cloudflare.com 是通的。这个脚本走 Cloudflare 的 D1 HTTP API 读数据。

用法：
  python3 cloud/inbox.py                 # 打印最近 20 条
  python3 cloud/inbox.py --limit 200     # 更多
  python3 cloud/inbox.py --csv out.csv   # 导出 CSV（Excel 可直接开）
  python3 cloud/inbox.py --purge         # 删掉 90 天前的（等同每日定时任务做的事）

凭据：~/.cloudflare/token（Account 级 API Token，权限 Account→D1→Edit）。
"""
import argparse
import csv
import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

ACCOUNT_ID = os.environ.get('CLOUDFLARE_ACCOUNT_ID', '9b541232809822d0a0af2a7150310e47')
DB_ID = os.environ.get('D1_DATABASE_ID', 'cb811f61-b087-4cfb-bdcd-fda6267ecbe5')
TOKEN_PATH = os.path.expanduser('~/.cloudflare/token')
API = 'https://api.cloudflare.com/client/v4/accounts/{acc}/d1/database/{db}/query'


def token():
    t = os.environ.get('CLOUDFLARE_API_TOKEN') or ''
    if not t and os.path.exists(TOKEN_PATH):
        t = open(TOKEN_PATH, encoding='utf-8').read().strip()
    if not t:
        sys.exit('找不到 API Token：~/.cloudflare/token 或 CLOUDFLARE_API_TOKEN')
    return t


def query(sql, params=None):
    body = {'sql': sql}
    if params:
        body['params'] = params
    req = urllib.request.Request(
        API.format(acc=ACCOUNT_ID, db=DB_ID),
        data=json.dumps(body).encode(),
        headers={'Authorization': f'Bearer {token()}', 'Content-Type': 'application/json'},
        method='POST',
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        d = json.load(r)
    if not d.get('success'):
        sys.exit(f'Cloudflare API 报错：{d.get("errors")}')
    return d['result'][0]


def local(ts):
    """D1 里存的是 UTC ISO 串，转成本机时区给人看。"""
    try:
        dt = datetime.fromisoformat(ts.replace('Z', '+00:00'))
        return dt.astimezone().strftime('%Y-%m-%d %H:%M')
    except Exception:
        return ts or ''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=20)
    ap.add_argument('--csv')
    ap.add_argument('--purge', action='store_true')
    a = ap.parse_args()

    if a.purge:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
        r = query('DELETE FROM inquiries WHERE created_at < ?1', [cutoff])
        print(f'已删 {r.get("meta", {}).get("changes", 0)} 条 90 天前的记录')
        return

    rows = query(
        'SELECT id, name, contact, spec, created_at FROM inquiries ORDER BY id DESC LIMIT ?1',
        [a.limit],
    )['results']

    if a.csv:
        with open(a.csv, 'w', encoding='utf-8-sig', newline='') as f:
            w = csv.writer(f)
            w.writerow(['时间', '称呼', '联系方式', '需求', 'id'])
            for r in rows:
                w.writerow([local(r['created_at']), r['name'], r['contact'], r['spec'], r['id']])
        print(f'已导出 {len(rows)} 条到 {a.csv}')
        return

    if not rows:
        print('暂无询盘')
        return
    print(f'共 {len(rows)} 条（新→旧）')
    for r in rows:
        print(f'\n[{local(r["created_at"])}] {r["name"]}  <{r["contact"]}>')
        print(f'  {r["spec"]}')


if __name__ == '__main__':
    main()
