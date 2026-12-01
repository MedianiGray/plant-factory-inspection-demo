#!/usr/bin/env python3
"""把真实的 D1 database_id 写进 wrangler.toml（部署前用）。"""
import io
import re
import sys

dbid = sys.argv[1]
if not re.fullmatch(r'[0-9a-f-]{36}', dbid):
    sys.exit('database_id 格式不对：%s' % dbid)
s = io.open('wrangler.toml', encoding='utf-8').read()
s, n = re.subn(r'database_id = "[^"]*"', 'database_id = "%s"' % dbid, s, count=1)
if n != 1:
    sys.exit('wrangler.toml 里没有唯一的 database_id')
io.open('wrangler.toml', 'w', encoding='utf-8').write(s)
print('database_id =', dbid)
