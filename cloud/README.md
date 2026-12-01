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

两种方式，二选一。

### A. 全自动（推荐）：GitHub Actions

在仓库 Settings → Secrets and variables → Actions 加两个 Secret：

| 名称 | 内容 | 必填 |
| --- | --- | --- |
| `CLOUDFLARE_API_TOKEN` | dash.cloudflare.com → My Profile → API Tokens → 模板 “Edit Cloudflare Workers” | 是 |
| `CLOUDFLARE_ACCOUNT_ID` | 同一页面右侧 Account ID | 是 |
| `ADMIN_TOKEN` | 自己定的长随机串，用于读列表/导出 CSV | 否（不填则列表接口恒 401） |

然后 Actions → **Deploy Cloud API** → Run workflow。它会依次：建库（已存在就跳过）→ 把真实 `database_id` 写进 `wrangler.toml` → 远端迁移 → 部署 → 健康检查/入参校验/跨域白名单三项断言 → 自动把 Worker 地址写回 `official.html` 并提交。勾 `dry_run` 则只做建库与迁移。

### B. 本地一条命令

```bash
bash cloud/deploy.sh          # 首次弹浏览器授权，之后 SKIP_LOGIN=1 复用登录态
```

脚本做的事与 A 相同（登录 → 建库 → 迁移 → 部署 → 探活 → 写回官网页），最后提示你提交页面改动。

### 凭据与安全

- `IP_SALT` 目前写在 `wrangler.toml` 的 `vars`（开发盐）。正式用请在 Cloudflare 后台改成 secret：`npx wrangler secret put IP_SALT`。
- `ALLOWED_ORIGINS` 只放 `https://medianigray.github.io` 与本地调试地址；**已移除 `null`**，避免任意 `file://` 页面或沙箱 iframe 借空来源绕过白名单。

页面逻辑：`CLOUD` 为空 → 保持原状（跳 GitHub Issue，无需任何后端）；填了 → 先 POST 到接口，成功显示「已收到」，失败自动回落到 Issue 通道，不会出现“点了没反应”。
