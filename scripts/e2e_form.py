#!/usr/bin/env python3
"""端到端：真浏览器打开线上官网页 → 填三项 → 点「生成需求」→ 断言出现「已收到」。

为什么要有这一步：curl 打接口只能证明「接口活着」，证明不了「页面的表单真的接得上」。
页面里那段 JS（校验、蜜罐字段、fetch、状态行）只有真跑一遍才知道对不对。

本机网络到不了 *.workers.dev，所以这个脚本主要给 GitHub Actions 跑：
    PAGE_URL=https://medianigray.github.io/plant-factory-inspection-demo/official.html \
    WORKER=https://plant-factory-inquiry.3534226279.workers.dev \
    python3 scripts/e2e_form.py

本地也可以拿 stub 页面跑（见 scripts/ui_test.py 的做法）。
"""
import os
import sys
import time

from playwright.sync_api import sync_playwright

PAGE_URL = os.environ.get('PAGE_URL', 'https://medianigray.github.io/plant-factory-inspection-demo/official.html')
WORKER = os.environ.get('WORKER', '').rstrip('/')
SHOT = os.environ.get('SHOT', '')

fails = []


def ok(m):
    print(f'[ok] {m}')


def bad(m):
    fails.append(m)
    print(f'[FAIL] {m}')


def launch(p):
    """优先用系统自带的 Chrome（GitHub runner 上就有），没有再退回 Playwright 自带的。"""
    for kw in ({'channel': 'chrome'}, {'channel': 'msedge'}, {}):
        try:
            return p.chromium.launch(args=['--no-sandbox'], **kw)
        except Exception as e:  # noqa: BLE001
            last = e
    raise last


def main():
    with sync_playwright() as p:
        b = launch(p)
        pg = b.new_page(viewport={'width': 1180, 'height': 900})
        reqs = []
        pg.on('request', lambda r: reqs.append(r.url) if '/api/' in r.url else None)

        pg.goto(f'{PAGE_URL}?e2e={int(time.time())}', wait_until='domcontentloaded')
        pg.wait_for_selector('#f-name', timeout=15000)
        ok('页面打开，表单在')

        # 状态行：如果这台机器能连上 Worker，应显示「已接通」
        state = pg.eval_on_selector('#cloud-state', 'e => [e.hidden, e.textContent]')
        if state[0]:
            print('[info] 状态行隐藏（探测没通或还在探测）')
        else:
            print(f'[info] 状态行：{state[1]}')

        pg.fill('#f-name', '端到端体检')
        pg.fill('#f-contact', 'e2e@example.com')
        pg.fill('#f-spec', '[自检] 真浏览器提交，2 小时后自动清')

        # 蜜罐必须保持空——页面上本来就是空
        pg.click('button[type=submit]')
        tip = pg.wait_for_function(
            "() => { const t = document.getElementById('ask-tip');"
            " return t && /已收到|通道|没接通|还差/.test(t.textContent); }",
            timeout=20000,
        )
        text = pg.eval_on_selector('#ask-tip', 'e => e.textContent')
        print(f'[info] 提交后提示：{text}')

        if '已收到' in text:
            ok('浏览器提交成功，页面显示“已收到”')
        else:
            bad(f'提交没有成功：{text}')

        api_calls = [u for u in reqs if '/api/' in u]
        if WORKER:
            hit = [u for u in api_calls if WORKER in u]
            if hit:
                ok(f'请求确实打到 {WORKER}（{len(hit)} 次）')
            else:
                bad(f'没有请求打到 {WORKER}，实际：{api_calls}'[:200])
        else:
            print(f'[info] 本次 API 请求：{api_calls}')

        if SHOT:
            pg.query_selector('#contact').screenshot(path=SHOT)
            print(f'[info] 截图已存 {SHOT}')

        b.close()

    print('\n结果：' + ('通过' if not fails else f'{len(fails)} 项失败'))
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
