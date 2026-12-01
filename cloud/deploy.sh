#!/usr/bin/env bash
# 本地一条命令上线（不需要在 CI 里配 Secret）：登录 → 建库 → 迁移 → 部署 → 写回官网页
# 用法： bash cloud/deploy.sh            （首次会弹浏览器授权）
#       SKIP_LOGIN=1 bash cloud/deploy.sh（已登录时跳过 login）
set -euo pipefail
cd "$(dirname "$0")"

if [ -z "${SKIP_LOGIN:-}" ]; then
  echo "① 打开浏览器授权 Cloudflare（只需一次）"
  npx wrangler login
fi

echo "② 确认 D1 库"
npx wrangler d1 list > /tmp/dbs.txt 2>&1 || true
ID=$(grep -E '\bplant_factory\b' /tmp/dbs.txt | awk '{print $1}' | head -1 || true)
if [ -z "$ID" ]; then
  echo "   库不存在，创建中…"
  npx wrangler d1 create plant_factory 2>&1 | tee /tmp/create.txt
  ID=$(grep -oE '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}' /tmp/create.txt | head -1 || true)
fi
[ -n "$ID" ] || { echo "拿不到 database_id，停止"; exit 1; }
python3 set-db-id.py "$ID"

echo "③ 远端建表（幂等）"
npx wrangler d1 migrations apply plant_factory --remote

echo "④ 管理口令（留空则列表接口保持 401，写入不受影响）"
read -r -p "ADMIN_TOKEN（回车跳过）：" TOKEN || true
if [ -n "${TOKEN:-}" ]; then printf '%s' "$TOKEN" | npx wrangler secret put ADMIN_TOKEN; fi

echo "⑤ 部署"
npx wrangler deploy 2>&1 | tee /tmp/deploy.txt
URL=$(grep -oE 'https://[a-z0-9.-]+\.workers\.dev' /tmp/deploy.txt | head -1)
[ -n "$URL" ] || { echo "部署输出里没有 workers.dev 地址"; exit 1; }

echo "⑥ 探活 $URL/api/health"
for i in $(seq 1 10); do
  code=$(curl -s -o /dev/null -w '%{http_code}' "$URL/api/health" || true)
  [ "$code" = "200" ] && break
  sleep 2
done
[ "$code" = "200" ] || { echo "health 返回 $code，停止"; exit 1; }

echo "⑦ 把地址写回官网页"
python3 bind-url.py ../official.html "$URL"
echo "完成。接下来："
echo "  cd .. && git add official.html && git commit -m 'cloud: 官网页接入 Worker 询盘接口' && git push"
