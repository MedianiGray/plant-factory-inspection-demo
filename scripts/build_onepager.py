#!/usr/bin/env python3
"""生成 A4 单页方案（print/onepager.html）并渲染成 download/plant-factory-onepager-a4.pdf。

页面自带二维码（base64 内联），不依赖任何外部资源，换机器也能重出一份一样的。
数值全部取自官网页第 05 节参数表，这里不新增任何未经核实的数字。

用法：
    python3 scripts/build_onepager.py            # 只重出 HTML
    python3 scripts/build_onepager.py --pdf      # 顺带渲染 PDF（需要 Chrome/Chromium）
"""
import base64, os, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_HTML = os.path.join(ROOT, 'print', 'onepager.html')
OUT_PDF = os.path.join(ROOT, 'download', 'plant-factory-onepager-a4.pdf')
SITE = 'https://medianigray.github.io/plant-factory-inspection-demo/official.html'

import qrcode
qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=1)
qr.add_data(SITE); qr.make(fit=True)
buf = tempfile.NamedTemporaryFile(suffix='.png', delete=False)
qr.make_image(fill_color='#0b1420', back_color='white').save(buf.name)
QR_B64 = base64.b64encode(open(buf.name, 'rb').read()).decode()
os.unlink(buf.name)

FACTS = [
    ('场景', '数字农业创新实训中心 · 95 ㎡ 高架叶菜 NFT'),
    ('建成', '2026 年 3 月'),
    ('投入', '约 132 万元'),
    ('空间利用率', '同样占地约 3–5 倍于平面栽培'),
    ('叶菜周期', '25–40 天（品种与季节而定）'),
    ('栽培方式', 'NFT 浅液流，单层净高 ≥ 1.7 m'),
    ('补光', '全光谱 LED，无级调光'),
    ('视频', '最多 9 路分屏，500 ms 内完成切换'),
    ('通信', '4G DTU，Modbus / MQTT'),
    ('告警', '两级：预警与越限'),
    ('巡检', '15 个固定点位（3 行 5 列）+ 1 台巡检车 + 6 步闭环'),
    ('外部依赖', '0 项：渲染库整段内嵌，断网可演示'),
]

HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<title>数智植物工厂 · 一页方案</title>
<style>
  @page{size:A4;margin:0}
  *{box-sizing:border-box;margin:0;padding:0}
  html,body{background:#fff;color:#0b1420}
  body{font:400 9.6pt/1.55 "Noto Serif CJK SC","Songti SC",serif;-webkit-print-color-adjust:exact;print-color-adjust:exact}
  .sheet{width:210mm;min-height:297mm;padding:11mm 14mm 7mm;display:flex;flex-direction:column}
  .rule{height:3px;background:#1b63e8;width:100%}
  .top{display:flex;justify-content:space-between;align-items:flex-end;padding:7.5mm 0 4mm;border-bottom:1px solid #d9e1ec}
  .top h1{font-size:20pt;letter-spacing:.5px;font-weight:700}
  .top h1 span{display:block;font-size:9pt;letter-spacing:2px;color:#5f6f85;font-weight:400;margin-top:3mm}
  .top .meta{text-align:right;font-family:"SFMono-Regular",Consolas,monospace;font-size:7.6pt;color:#5f6f85;line-height:1.9}
  .lead{padding:4mm 0 3mm;font-size:10pt;line-height:1.7;color:#1b2a3d}
  .lead b{color:#1b63e8}
  .stats{display:grid;grid-template-columns:repeat(4,1fr);gap:0;border:1px solid #d9e1ec;border-radius:2mm;overflow:hidden;margin:1mm 0 6mm}
  .stats div{padding:4.4mm 3mm;border-right:1px solid #d9e1ec}
  .stats div:last-child{border-right:0}
  .stats .n{font-family:"SFMono-Regular",Consolas,monospace;font-size:17pt;color:#0b1420;letter-spacing:-.5px}
  .stats .k{font-size:7.4pt;color:#5f6f85;letter-spacing:.6px;margin-top:1mm}
  .cols{display:grid;grid-template-columns:1.62fr 1fr;gap:7mm;flex:1}
  h2{font-size:10.2pt;letter-spacing:.4px;padding-bottom:2mm;border-bottom:1px solid #0b1420;margin-bottom:2.5mm}
  table{width:100%;border-collapse:collapse}
  tr{border-bottom:1px solid #e6ecf3}
  tr:last-child{border-bottom:0}
  th{width:26mm;text-align:left;font-weight:400;color:#5f6f85;padding:1.85mm 0;vertical-align:top;font-size:8.7pt}
  td{padding:1.85mm 0;font-size:9.1pt;line-height:1.5}
  .give{margin-top:4mm}
  .give ol{list-style:none;counter-reset:g}
  .give li{counter-increment:g;padding:1.55mm 0 1.55mm 7mm;position:relative;font-size:8.9pt;line-height:1.55;border-bottom:1px dashed #e6ecf3}
  .give li::before{content:counter(g);position:absolute;left:0;top:1.2mm;font-family:Consolas,monospace;font-size:7.4pt;color:#1b63e8;
    border:1px solid #bcd0f5;border-radius:1mm;width:4.4mm;height:4.4mm;line-height:4.4mm;text-align:center}
  .side{display:flex;flex-direction:column;gap:4mm}
  .card{border:1px solid #d9e1ec;border-radius:2mm;padding:4mm}
  .card h3{font-size:8.8pt;letter-spacing:.4px;margin-bottom:2.4mm;color:#0b1420}
  .qr{width:34mm;height:34mm;display:block;margin:0 auto 2.4mm}
  .card p{font-size:8.2pt;line-height:1.6;color:#38495e;text-align:center}
  .mono{font-family:"SFMono-Regular",Consolas,monospace;font-size:7.6pt;color:#1b63e8;word-break:break-all;text-align:center}
  .who{font-size:8.2pt;line-height:1.75;color:#38495e}
  .links{margin-top:3.5mm;padding:2.6mm 4mm;border:1px solid #d9e1ec;border-left:3px solid #1b63e8;border-radius:1mm;
    font-size:8pt;color:#38495e;letter-spacing:.2px}
  .links b{font-family:Consolas,monospace;font-weight:400;color:#0b1420}
  .foot{margin-top:4mm;padding-top:2.6mm;border-top:1px solid #d9e1ec;display:flex;justify-content:space-between;
    font-size:7.2pt;color:#7b8899;letter-spacing:.3px}
</style>
</head>
<body>
<div class="sheet">
  <div class="rule"></div>
  <div class="top">
    <h1>数智植物工厂<span>巡检 · 环控 · 演示　一页方案</span></h1>
    <div class="meta">A4 / 单页 / 2026-12<br/>广西农业职业技术大学</div>
  </div>

  <p class="lead">95 ㎡ 高架叶菜 <b>NFT</b> 场景：<b>15 个固定点位</b> + 1 台巡检车，6 步走完一轮；
    渲染库整段内嵌，<b>外部依赖 0 项</b>，断网也能演示。</p>

  <div class="stats">
    <div><div class="n">95 ㎡</div><div class="k">场景面积</div></div>
    <div><div class="n">15</div><div class="k">固定巡检点位</div></div>
    <div><div class="n">6</div><div class="k">步闭环</div></div>
    <div><div class="n">0</div><div class="k">外部依赖</div></div>
  </div>

  <div class="cols">
    <div>
      <h2>关键参数（每一个都有出处）</h2>
      <table>%TABLE%</table>
      <div class="give">
        <h2>能给你的三样</h2>
        <ol>
          <li>一页方案：就是这个页面，按你的棚型换掉点位表即可，不用重做系统。</li>
          <li>数字出处：每个参数的来源与页码标在官网页第 05 节，能逐条对。</li>
          <li>现场演示：一次现场走完 6 步闭环；来不了就按链接看录像与三维页。</li>
        </ol>
      </div>
    </div>

    <div class="side">
      <div class="card">
        <h3>扫一下看官网页</h3>
        <img class="qr" alt="官网页二维码" src="data:image/png;base64,%QR%"/>
        <p class="mono">medianigray.github.io<br/>plant-factory-inspection-demo</p>
      </div>
      <div class="card">
        <h3>联系</h3>
        <div class="who">覃祖悦 · 学习委员<br/>
        网络工程技术（本）2502<br/>
        广西农业职业技术大学 · 信息工程学院<br/>
        邮箱 himegikudirtsir@outlook.com</div>
      </div>
      <div class="card">
        <h3>一句话边界</h3>
        <p style="text-align:left">点位、阈值、记录字段各是一张表，换棚只改表；
        三维场景要按新架体重搭一次。这里给的是演示与方案，不是成套设备供货。</p>
      </div>
    </div>
  </div>

  <div class="links">官网页 <b>official.html</b>　·　三维演示 <b>index.html</b>　·　离线包 <b>download/plant-factory-demo-1.6.0.zip</b></div>
  <div class="foot"><span>课程学习与交流用途 · 图示为示意</span><span>参数口径与官网页第 05 节一致</span></div>
</div>
</body>
</html>
"""

rows = '\n'.join(f'        <tr><th>{k}</th><td>{v}</td></tr>' for k, v in FACTS)
html = HTML.replace('%TABLE%', rows).replace('%QR%', QR_B64)
os.makedirs(os.path.dirname(OUT_HTML), exist_ok=True)
open(OUT_HTML, 'w', encoding='utf-8').write(html)
print(f'HTML -> {OUT_HTML} ({len(html.encode())} B)')

if '--pdf' in sys.argv:
    chrome = os.environ.get('CHROME_BIN') or 'chromium'
    os.makedirs(os.path.dirname(OUT_PDF), exist_ok=True)
    subprocess.run([chrome, '--headless=new', '--no-sandbox', '--disable-gpu',
                    '--force-device-scale-factor=1', '--no-pdf-header-footer',
                    '--user-data-dir=/tmp/onepager-prof',
                    '--print-to-pdf=' + OUT_PDF,
                    'file://' + OUT_HTML], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    data = open(OUT_PDF, 'rb').read()
    pages = data.count(b'/Type /Page') - data.count(b'/Type /Pages')
    print(f'PDF -> {OUT_PDF} ({len(data)} B, {pages} 页)')
