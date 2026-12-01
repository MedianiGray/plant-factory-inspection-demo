#!/usr/bin/env python3
"""把 cloud/ 里的同一份 handler.js 打包成 Cloudflare Pages 可直接部署的目录。

为什么要有这个：国内部分网络对 *.workers.dev 的 DNS 是坏的，Worker 打不开；
Pages 的 `<项目>.pages.dev` 是另一条入口，能把同一个询盘接口再挂一遍。
逻辑只有一份（handler.js），这里做的只是复制 + 生成路由壳，避免两份代码漂移。

产物（默认 .pages-dist/）：
  index.html   一句说明 + 回主页链接
  _worker.js   高级模式入口：/api/* 与 /admin 走 handle()，其余走静态
  _lib.js      handler.js 的副本

用法：
  python3 cloud/build_pages.py            # 生成
  python3 cloud/build_pages.py --check    # 只检查产物是不是最新的（给 CI 用）
"""
import argparse
import filecmp
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'handler.js')
OUT = os.path.join(HERE, '.pages-dist')

INDEX = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>询盘接口镜像 · 数智植物工厂</title>
<style>
  :root{color-scheme:dark}
  body{margin:0;min-height:100vh;display:grid;place-items:center;background:#0a1220;color:#e6ebf2;
       font:16px/1.7 system-ui,-apple-system,"Segoe UI","Noto Sans SC",sans-serif;padding:24px}
  .card{max-width:560px;border:1px solid #1e2c44;border-radius:14px;padding:28px 30px;background:#101b2e}
  h1{font-size:20px;margin:0 0 10px}
  p{color:#93a2b8;margin:0 0 14px}
  a{color:#7db3ff}
</style></head>
<body><div class="card">
  <h1>这里是询盘接口的备用入口</h1>
  <p>同一套代码同时跑在 Cloudflare Worker 和 Pages Functions，数据落在同一个 D1 库。
     这个地址只提供服务端接口，不重复放页面内容。</p>
  <p>项目主页：<a href="https://medianigray.github.io/plant-factory-inspection-demo/">medianigray.github.io/plant-factory-inspection-demo</a></p>
  <p>接口自检：<a href="/api/health">/api/health</a>　后台：<a href="/admin">/admin</a></p>
</div></body></html>
"""

ROUTE = """// Pages「高级模式」入口：/api/* 与 /admin 交给 handler.js（与 Worker 同一份逻辑），
// 其余交给静态资源。选这个模式是因为 Pages Functions 的 functions/ 目录在
// `wrangler pages dev <dir>` 下不被识别（日志里是 "No Functions. Shimming..."），
// 而 _worker.js 在本地和线上都稳。
import { handle } from './_lib.js';

export default {
  async fetch(request, env, ctx) {
    const path = new URL(request.url).pathname;
    if (path.startsWith('/api/') || path === '/admin') return handle(request, env);
    return env.ASSETS.fetch(request);
  }
};
"""


def files():
    return {
        'index.html': INDEX,
        '_worker.js': ROUTE,
    }


def build():
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT, exist_ok=True)
    for rel, body in files().items():
        path = os.path.join(OUT, rel)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(body)
    shutil.copyfile(SRC, os.path.join(OUT, '_lib.js'))
    print(f'已生成 {OUT}')
    for rel in sorted(os.listdir(OUT)):
        print('  ', rel)


def check():
    """产物必须和 handler.js 一致：CI 里跑，抓「改了 handler 忘了重新打包」。"""
    bad = []
    if not os.path.isdir(OUT):
        bad.append('还没生成 .pages-dist（跑 python3 cloud/build_pages.py）')
    else:
        if not filecmp.cmp(SRC, os.path.join(OUT, '_lib.js'), shallow=False):
            bad.append('_lib.js 与 handler.js 不一致')
        for rel, body in files().items():
            path = os.path.join(OUT, rel)
            if not os.path.exists(path) or open(path, encoding='utf-8').read() != body:
                bad.append(f'{rel} 内容漂移')
    for b in bad:
        print(f'  [FAIL] {b}')
    print('结果：' + ('通过' if not bad else f'{len(bad)} 项失败'))
    return 1 if bad else 0


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--check', action='store_true')
    a = ap.parse_args()
    sys.exit(check() if a.check else (build() or 0))
