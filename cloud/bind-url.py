#!/usr/bin/env python3
"""把 Worker 地址写进官网页的 CLOUD 常量；传空字符串则恢复为“不走云端”。"""
import io
import re
import sys

page, url = sys.argv[1], sys.argv[2]
src = io.open(page, encoding='utf-8').read()
pat = re.compile(r"var CLOUD = '[^']*';")
if len(pat.findall(src)) != 1:
    sys.exit('页面里 CLOUD 常量不止一处或不存在，拒绝自动改写')
src = pat.sub("var CLOUD = '%s';" % url, src, count=1)
io.open(page, 'w', encoding='utf-8').write(src)
print('CLOUD =', url or '(空)')
