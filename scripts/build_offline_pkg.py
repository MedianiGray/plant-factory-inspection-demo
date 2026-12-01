#!/usr/bin/env python3
"""重建 / 校验离线包 download/plant-factory-demo-1.6.0.zip。

离线包 = 仓库根 index.html（单文件三维演示）+ 包内另外两个说明文件。
以前这两边是手工同步的，实测已经漂过一次（包里的 index.html 比仓库旧 735 B），
所以这里把"包内容 == 仓库内容"变成可执行的检查。

用法：
  python3 scripts/build_offline_pkg.py            # 重新打包（保留包内说明文件原样）
  python3 scripts/build_offline_pkg.py --check    # 只校验：包内 index.html 与仓库一致、
                                                 # 页面声明的体积与实际文件一致
  python3 scripts/build_offline_pkg.py --check -v # 附带打印体积与哈希
"""
import hashlib
import os
import re
import shutil
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ZIPREL = 'download/plant-factory-demo-1.6.0.zip'
ZPATH = os.path.join(ROOT, ZIPREL)
SRC = os.path.join(ROOT, 'index.html')
OFFICIAL = os.path.join(ROOT, 'official.html')

# 固定时间戳：同一个 index.html 重打包出来的字节完全一致，便于比对与缓存
STAMP = (2026, 12, 1, 16, 0, 0)


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def pack():
    """用仓库 index.html 重建包，其余条目（中文名说明文件）逐字保留。"""
    if not os.path.exists(ZPATH):
        sys.exit(f'找不到原包：{ZPATH}（首建请先手工准备包内说明文件）')
    src = zipfile.ZipFile(ZPATH)
    infos = src.infolist()
    names = [i.filename for i in infos]
    html_index = [i for i in names if i.lower().endswith('.html')]
    if len(html_index) != 1:
        sys.exit(f'包内 HTML 条目应只有 1 个，实际 {html_index}')

    tmp = ZPATH + '.tmp'
    data = open(SRC, 'rb').read()
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as out:
        for i in infos:
            zi = zipfile.ZipInfo(i.filename, date_time=STAMP)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = i.external_attr
            if i.filename == html_index[0]:
                out.writestr(zi, data)
            else:
                out.writestr(zi, src.read(i))
    src.close()
    shutil.move(tmp, ZPATH)
    print(f'已重建 {ZIPREL}')
    print(f'  index.html {len(data):,} B')
    print(f'  包体积     {os.path.getsize(ZPATH):,} B')
    print(f'  sha256     {sha256(ZPATH)}')


def check(verbose=False):
    fails = []
    if not os.path.exists(ZPATH):
        sys.exit(f'缺包：{ZPATH}')
    with zipfile.ZipFile(ZPATH) as z:
        bad = z.testzip()
        if bad:
            fails.append(f'包损坏，首个坏条目 {bad}')
        html = [n for n in z.namelist() if n.lower().endswith('.html')]
        if len(html) != 1:
            fails.append(f'包内 HTML 条目应为 1 个，实际 {html}')
        else:
            packed = z.read(html[0])
            repo = open(SRC, 'rb').read()
            if packed != repo:
                fails.append(f'包内 index.html 与仓库不一致（包 {len(packed):,} B / 仓库 {len(repo):,} B）')

    isz, zsz = os.path.getsize(SRC), os.path.getsize(ZPATH)
    txt = open(OFFICIAL, encoding='utf-8').read()
    for label, size in (('演示单文件', isz), ('离线包', zsz)):
        comma = f'{size:,} 字节'
        if comma not in txt:
            fails.append(f'页面未声明{label}体积 {comma}（实际文件已变，页面没跟上）')
    if sha256(ZPATH)[:16] not in re.sub(r'[^0-9a-f]', '', txt.lower()):
        fails.append('页面校验值前 16 位与离线包实际哈希不符')

    if verbose:
        print(f'index.html {isz:,} B · sha256 {sha256(SRC)[:16]}')
        print(f'包         {zsz:,} B · sha256 {sha256(ZPATH)[:16]}')
    for f in fails:
        print('[FAIL] ' + f)
    print('离线包校验：' + ('通过' if not fails else f'{len(fails)} 项失败'))
    return 0 if not fails else 1


if __name__ == '__main__':
    if '--check' in sys.argv:
        sys.exit(check('-v' in sys.argv))
    pack()
