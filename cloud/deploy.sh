#!/usr/bin/env bash
# 本地一条命令上线（不需要在 CI 里配 Secret）：体检 → 登录 → 建库 → 迁移 → 部署 → 探活 → 写回官网页
#
# 用法：
#   bash cloud/deploy.sh                 首次会弹浏览器授权（只有你能点的那一步）
#   SKIP_LOGIN=1 bash cloud/deploy.sh    已登录时跳过 login
#   DRY_RUN=1 bash cloud/deploy.sh       只体检、建库、迁移，不部署、不改页面
#   ADMIN_TOKEN=xxx bash cloud/deploy.sh 顺带写入后台口令（不传则后台保持 401）
#
# 有 API Token 的环境可以不 login，直接：
#   CLOUDFLARE_API_TOKEN=... CLOUDFLARE_ACCOUNT_ID=... bash cloud/deploy.sh
set -euo pipefail
cd "$(dirname "$0")"

ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
step() { printf '\n\033[1m%s\033[0m\n' "$*"; }
die()  { printf '  \033[31m×\033[0m %s\n' "$*" >&2; exit 1; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*" >&2; }

# 本机到 *.workers.dev 是否被挡：连一个不存在的子域也返回 503，就是网络/ DNS 被改写，
# 不是我们的 Worker 有问题。这种情况跳过线上断言，改用 GitHub Actions 的 Cloud Smoke。
workers_reachable() {
  local probe c
  probe="https://definitely-not-exist-xyz987.workers.dev/api/health"
  c=$(curl -s -o /dev/null -w '%{http_code}' --max-time 8 "$probe" || true)
  case "$c" in 404|200|401|403) return 0 ;; *) return 1 ;; esac
}

step "① 部署前置体检（离线）"
python3 preflight.py --shape | sed 's/^/  /' || die "形状检查没过，按上面的提示改完再来"

if [ -n "${CLOUDFLARE_API_TOKEN:-}" ] && [ -z "${CLOUDFLARE_ACCOUNT_ID:-}" ]; then
  step "①a 从 Token 探账号 ID"
  CLOUDFLARE_ACCOUNT_ID=$(python3 preflight.py --account-only) || die "探不到账号 ID，请显式设置 CLOUDFLARE_ACCOUNT_ID"
  export CLOUDFLARE_ACCOUNT_ID
  ok "Account ID = $CLOUDFLARE_ACCOUNT_ID"
fi

if [ -n "${CLOUDFLARE_API_TOKEN:-}" ] && [ -n "${CLOUDFLARE_ACCOUNT_ID:-}" ]; then
  step "①b 凭据与权限（联网）"
  python3 preflight.py --live | sed 's/^/  /' || die "凭据检查没过：缺权限就按 cloud/GET-CREDENTIALS.md 补"
else
  echo "  未提供 CLOUDFLARE_API_TOKEN，跳过联网体检，走浏览器授权（wrangler login）"
fi

if [ -z "${SKIP_LOGIN:-}" ] && [ -z "${CLOUDFLARE_API_TOKEN:-}" ]; then
  step "② 浏览器授权 Cloudflare（只需一次，只有你能点）"
  npx wrangler login || die "授权未完成"
fi

step "③ 确认 D1 库"
npx wrangler d1 list > /tmp/pf-dbs.txt 2>&1 || true
ID=$(grep -E '\bplant_factory\b' /tmp/pf-dbs.txt | awk '{print $1}' | head -1 || true)
if [ -z "$ID" ]; then
  echo "  库不存在，创建中…"
  npx wrangler d1 create plant_factory 2>&1 | tee /tmp/pf-create.txt | sed 's/^/  /'
  ID=$(grep -oE '[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}' /tmp/pf-create.txt | head -1 || true)
fi
[ -n "$ID" ] || { cat /tmp/pf-dbs.txt; die "拿不到 database_id"; }
ok "database_id = $ID"
python3 set-db-id.py "$ID" | sed 's/^/  /'

step "④ 远端建表（幂等，重复跑不报错）"
npx wrangler d1 migrations apply plant_factory --remote 2>&1 | sed 's/^/  /'

if [ -n "${DRY_RUN:-}" ]; then
  step "DRY_RUN：已建库并迁移，未部署、未改页面"
  exit 0
fi

if [ -n "${ADMIN_TOKEN:-}" ]; then
  step "⑤ 写入后台口令"
  printf '%s' "$ADMIN_TOKEN" | npx wrangler secret put ADMIN_TOKEN > /dev/null
  ok "ADMIN_TOKEN 已写入（${#ADMIN_TOKEN} 字符）"
else
  echo "  未传 ADMIN_TOKEN：后台与列表接口会保持 401，询盘写入不受影响"
fi

step "⑥ 部署 Worker"
npx wrangler deploy 2>&1 | tee /tmp/pf-deploy.txt | sed 's/^/  /'
URL=$(grep -oE 'https://[a-z0-9.-]+\.workers\.dev' /tmp/pf-deploy.txt | head -1 || true)
[ -n "$URL" ] || die "部署输出里没有 workers.dev 地址（看上面日志）"
ok "Worker 地址 = $URL"

if ! workers_reachable; then
  warn "本机到 *.workers.dev 不通（连不存在的子域也返回 503）：这是网络/DNS 层面的事，不是部署失败"
  warn "已跳过 ⑦ 的线上断言；改由 GitHub Actions 的 Cloud Smoke 做外部视角验证"
  warn "  仓库 → Actions → Cloud Smoke（改动 .github/workflows/cloud-smoke.yml 或手动 Run workflow）"
else
  step "⑦ 上线断言"
  code=000
  for _ in $(seq 1 10); do
    code=$(curl -s -o /dev/null -w '%{http_code}' "$URL/api/health" || true)
    [ "$code" = "200" ] && break
    sleep 2
  done
  [ "$code" = "200" ] || die "/api/health 未返回 200（实际 $code）"
  ok "健康检查 200"

  curl -s -X OPTIONS -H "Origin: https://medianigray.github.io" -D /tmp/pf-h1 -o /dev/null "$URL/api/inquiry"
  grep -qi "access-control-allow-origin: https://medianigray.github.io" /tmp/pf-h1 \
    || die "白名单来源没有 CORS 头"
  ok "白名单来源有 CORS 头"

  curl -s -X OPTIONS -H "Origin: https://evil.example" -D /tmp/pf-h2 -o /dev/null "$URL/api/inquiry"
  if grep -qi 'access-control-allow-origin' /tmp/pf-h2; then die "陌生来源也被反射了"; fi
  ok "陌生来源没有 CORS 头"

  code=$(curl -s -o /dev/null -w '%{http_code}' -X POST -H 'Content-Type: application/json' \
         -H "Origin: https://medianigray.github.io" -d '{"name":"a"}' "$URL/api/inquiry")
  [ "$code" = "422" ] || die "缺字段应 422，实际 $code"
  ok "入参校验 422"

  code=$(curl -s -o /dev/null -w '%{http_code}' "$URL/admin")
  [ "$code" = "200" ] || die "后台页未返回 200（实际 $code）"
  ok "后台页 200"
fi

step "⑧ 把地址写回官网页"
python3 bind-url.py ../official.html "$URL" | sed 's/^/  /'
echo
echo "完成。官网页刷新后第 11 节会显示绿点「接口：已接通」。接着提交这一版："
echo "  cd .. && git add official.html cloud/wrangler.toml && \\"
echo "  git commit -m 'cloud: 官网页接入 Worker 询盘接口' && git push"
