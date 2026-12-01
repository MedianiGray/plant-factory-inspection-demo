# 云端询盘接收端（Cloudflare Worker + D1）

官网页联系卡的「三项生成一条需求」原来只能跳 GitHub Issue（需登录）。这一层把它变成真正可接收的云端接口：任何人填完三项，直接落库，不需要账号。

## 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/inquiry` | 入参 `{name, contact, spec}`，校验 → 限流 → 落库，返回 `201 {ok, id}` |
| GET | `/api/health` | 存活探测，返回 `{ok, ts}` |
| GET | `/api/inquiries` | 需 `Authorization: Bearer <ADMIN_TOKEN>`，返回最近 20 条 |
| GET | `/api/inquiries?format=csv` | 同上鉴权，导出最多 500 条 CSV（带 BOM，Excel 直开） |
| cron | 每日 03:00 | 删除 90 天前的记录 |

## 行为约定

- **校验**：称呼 ≤40、联系方式 ≤90、棚型 ≤240；联系方式须像邮箱/微信号/手机号，否则 `422 bad_contact`
- **限流**：同一 IP 哈希 1 小时内最多 5 条，超出 `429 rate_limited`
- **蜜罐**：隐藏字段 `hp` 被填 → `400`
- **隐私**：不存原始 IP，只存 `sha256(ip|salt)` 前 16 位十六进制；不返回内部错误细节
- **CORS**：只反射 `ALLOWED_ORIGINS` 白名单里的来源，陌生源没有 `Access-Control-Allow-Origin`

## 本地跑（不需要账号）

```bash
cd cloud
npm i
npx wrangler d1 execute plant_factory --local --file=migrations/0001_init.sql
npx wrangler dev --local --port 8788
```

验证过的用例（本地 D1 实测）：正常提交 201、缺字段 422、联系方式非法 422、超长 422、蜜罐 400、第 6 次 429、陌生源无 CORS 头、无 token 列表 401、落库条数与提交数一致。

## 部署（需要 Cloudflare 账号，这一步绕不开）

```bash
npx wrangler login                      # 或设置 CLOUDFLARE_API_TOKEN
npx wrangler d1 create plant_factory    # 拿到 database_id，填进 wrangler.toml
npx wrangler d1 execute plant_factory --remote --file=migrations/0001_init.sql
npx wrangler secret put ADMIN_TOKEN     # 列表接口用
npx wrangler secret put IP_SALT         # 换掉开发盐
npx wrangler deploy
```

部署后把返回的 `https://plant-factory-inquiry.<子域>.workers.dev` 填到 `official.html` 里的：

```js
var CLOUD = '';   // ← 填这里
```

页面逻辑：`CLOUD` 为空 → 保持原状（跳 GitHub Issue，无需任何后端）；填了 → 先 POST 到接口，成功显示「已收到」，失败自动回落到 Issue 通道，不会出现“点了没反应”。

同时把 `wrangler.toml` 里 `ALLOWED_ORIGINS` 保留 `https://medianigray.github.io` 即可。
