#!/usr/bin/env bash
# 没有 Cloudflare 账号时，也能把后端跑到公网上先验证一遍。
#
#   bash cloud/tunnel-dev.sh            # 默认端口 8787
#   PORT=9000 bash cloud/tunnel-dev.sh
#
# 做三件事：
#   1) 本地起 wrangler dev（真 D1，数据落在 .tunnel-d1/）
#   2) 依次尝试三家免注册隧道，谁先通就用谁
#   3) 打印公网地址，并给出把它写进官网页的命令
#
# 注意：隧道是**演示级**通道，不是生产部署。生产上线仍然要 Cloudflare 账号，
# 见 cloud/DEPLOY.md。

set -euo pipefail
cd "$(dirname "$0")"

PORT="${PORT:-8787}"
PERSIST="${PERSIST:-.tunnel-d1}"
ADMIN_TOKEN="${ADMIN_TOKEN:-tunnel-token}"
ORIGINS="${ORIGINS:-https://medianigray.github.io,http://127.0.0.1:8795}"
LOG=$(mktemp -d)

command -v npx >/dev/null || { echo "需要 Node/npx"; exit 1; }
[ -d node_modules ] || npm ci

echo "▸ 建本地库并跑迁移"
npx --no-install wrangler d1 execute plant_factory --local --persist-to="$PERSIST" \
  --file=migrations/0001_init.sql >/dev/null 2>&1 || true
npx --no-install wrangler d1 execute plant_factory --local --persist-to="$PERSIST" \
  --file=migrations/0002_indexes.sql >/dev/null 2>&1 || true

echo "▸ 启动 Worker :$PORT"
CI=1 WRANGLER_SEND_METRICS=false npx --no-install wrangler dev --local --port "$PORT" \
  --persist-to="$PERSIST" --var "ALLOWED_ORIGINS:$ORIGINS" --var "ADMIN_TOKEN:$ADMIN_TOKEN" \
  >"$LOG/worker.log" 2>&1 &
WPID=$!
cleanup() { kill $WPID ${TPID:-0} 2>/dev/null || true; }
trap cleanup EXIT

for _ in $(seq 1 30); do
  curl -sf --max-time 2 "http://127.0.0.1:$PORT/api/health" >/dev/null && break
  sleep 1
done
curl -sf --max-time 3 "http://127.0.0.1:$PORT/api/health" >/dev/null || {
  echo "本地 Worker 没起来，看 $LOG/worker.log"; tail -20 "$LOG/worker.log"; exit 1; }
echo "  本地 http://127.0.0.1:$PORT/api/health 已通"

URL=""
if command -v cloudflared >/dev/null; then
  echo "▸ 试 Cloudflare 快速隧道（免账号，不插页）"
  cloudflared tunnel --no-autoupdate --url "http://127.0.0.1:$PORT" \
    --logfile "$LOG/cf.log" --loglevel info >/dev/null 2>&1 &
  TPID=$!
  for _ in $(seq 1 20); do
    URL=$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' "$LOG/cf.log" 2>/dev/null | head -1 || true)
    [ -n "$URL" ] && break
    sleep 2
  done
  if [ -z "$URL" ]; then
    kill $TPID 2>/dev/null || true; TPID=0
    echo "  快速隧道没拿到地址（常见：provisioning 503，服务端排队），换下一家"
  fi
fi

if [ -z "$URL" ] && command -v ssh >/dev/null; then
  echo "▸ 试 pinggy（免账号；浏览器访问会被插一个跳板页）"
  ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ServerAliveInterval=30 \
      -p 443 -R0:"localhost:$PORT" a.pinggy.io >"$LOG/pg.log" 2>&1 &
  TPID=$!
  for _ in $(seq 1 20); do
    URL=$(grep -oE 'https://[a-z0-9-]+\.(run\.pinggy-free\.link|free\.pinggy\.net)' "$LOG/pg.log" 2>/dev/null | head -1 || true)
    [ -n "$URL" ] && break
    sleep 1
  done
fi

[ -n "$URL" ] || { echo "三家隧道都没连上，网络策略可能挡了出站 443/22"; exit 1; }

echo
echo "公网地址：$URL"
curl -sf --max-time 20 "$URL/api/health" >/dev/null && echo "  该地址 /api/health 已从公网拿到 200"
echo
echo "▸ 从公网跑一遍黑盒验收（22 条）"
python3 probe.py --base "$URL" --origin https://medianigray.github.io --token "$ADMIN_TOKEN" \
  || echo "  探针有失败项：见上；隧道拦截页会让浏览器侧读不到 JSON，属通道限制"
echo
echo "下一步（二选一）："
echo "  python3 cloud/bind-url.py \"$URL\"            # 把地址写进官网页的 CLOUD 常量"
echo "  浏览器打开 $URL/admin，口令 $ADMIN_TOKEN     # 看后台和导出 CSV"
echo
echo "浏览器访问若只看到一段英文跳板页：那是免费隧道的拦截页，"
echo "加请求头 X-Pinggy-No-Screen: true 可跳过；正常站点不会这样，"
echo "所以这条通道只用于联调。生产部署见 cloud/DEPLOY.md。"
echo
echo "按 Ctrl+C 结束（隧道与 Worker 一起退出）"
wait $WPID
