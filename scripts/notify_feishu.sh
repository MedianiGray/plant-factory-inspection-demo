#!/usr/bin/env bash
# 把体检结论推一条到飞书群（自定义机器人 webhook）。
#
#   FEISHU_WEBHOOK=https://open.feishu.cn/open-apis/bot/v2/hook/xxx \
#   RUN_URL=https://... \
#   bash scripts/notify_feishu.sh .verify/live-audit.log "线上体检失败"
#
# 没配 FEISHU_WEBHOOK 就直接跳过（退出码 0），不会让流水线因为“没配通知”而红。
set -euo pipefail

LOG="${1:?用法：notify_feishu.sh <日志文件> [标题]}"
TITLE="${2:-线上体检失败}"
WEBHOOK="${FEISHU_WEBHOOK:-}"

if [ -z "$WEBHOOK" ]; then
  echo "未配 FEISHU_WEBHOOK，跳过推送（结论仍会写进 issue 与 job 摘要）"
  exit 0
fi

[ -f "$LOG" ] || { echo "日志文件不存在：$LOG"; exit 1; }

tail_text=$(tail -n 14 "$LOG" | tr -d '\r' || true)
summary=$(tail -n 3 "$LOG" | tr -d '\r' || true)
text=$(printf '%s\n\n%s\n\n详情：%s' "$TITLE" "$tail_text" "${RUN_URL:-（无链接）}")

tmp=$(mktemp)
if command -v jq >/dev/null 2>&1; then
  jq -n --arg t "$text" '{msg_type:"text", content:{text:$t}}' > "$tmp"
else
  python3 - "$text" > "$tmp" <<'PY'
import json, sys
print(json.dumps({"msg_type": "text", "content": {"text": sys.argv[1]}}, ensure_ascii=False))
PY
fi

# 飞书 webhook 成功返回 {"code":0,...}；非 0 视为失败，但不让流水线因此二连红
resp=$(curl -sS --max-time 20 -X POST -H 'Content-Type: application/json' --data @"$tmp" "$WEBHOOK" || true)
rm -f "$tmp"

if printf '%s' "$resp" | grep -Eq '"code"\s*:\s*0|"StatusCode"\s*:\s*0'; then
  echo "已推送：$summary"          # 飞书 v2 机器人回 {"StatusCode":0}，旧版回 {"code":0}
else
  echo "推送返回异常：${resp:0:200}"; exit 1
fi
