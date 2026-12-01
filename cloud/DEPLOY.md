# 云端上线清单（约 5 分钟，只需你本人点两下）

代码、测试、部署流水线都已就绪，卡住的只有一件事：**Cloudflare 账号凭据**。
下面三步全在网页上完成，不装工具、不改代码。

## 1. 建一个 API Token（不是全局 Key）

1. 打开 <https://dash.cloudflare.com/profile/api-tokens> → **Create Token**
2. 选 **Create Custom Token**（官方模板 *Edit Cloudflare Workers* **不含 D1 编辑权**，用它建库会 403）
3. Permissions 只加两行：`Account → Workers Scripts → Edit`、`Account → D1 → Edit`
4. Account Resources 选 `Include` → 你自己的账号；Zone Resources 留空
5. Create → 页面只显示一次，复制那串 40 位字符

> 为什么不用 Global API Key：Global Key 等于账号全权限，泄露就是全部资源失守；
> 这个 Token 只能改 Workers/D1，泄露损失面小得多，且随时可吊销。

**Account ID** 在 Workers 概览页 <https://dash.cloudflare.com/?to=/:account/workers-and-pages>
右侧栏，也可从浏览器地址栏 `dash.cloudflare.com/<这一串>/...` 直接复制。

> 更细的分步（含报错对照表、免费额度说明、B 路浏览器授权）：见 [`GET-CREDENTIALS.md`](GET-CREDENTIALS.md)。

## 2. 灌进仓库 Secrets

网页路径：仓库 → Settings → Secrets and variables → Actions → New repository secret

| Name | Value |
| --- | --- |
| `CLOUDFLARE_API_TOKEN` | 第 1 步复制的 Token（必需，配这一个就能跑） |
| `CLOUDFLARE_ACCOUNT_ID` | 只有 Token 能访问多个账号时才需要；否则流水线自动探出 |
| `ADMIN_TOKEN` | 自己定一串口令（至少 24 位随机字符，别用弱口令） |

`ADMIN_TOKEN` 是后台 `/admin` 和 `/api/inquiries` 的唯一钥匙；不填流水线会跳过，
填了才会自动写入 Worker 的 Secret。

## 2.5 先自己体检（可选，30 秒）

```bash
python3 cloud/preflight.py --shape     # 不需要凭据：配置、迁移幂等性、页面绑定往返
CLOUDFLARE_API_TOKEN=... CLOUDFLARE_ACCOUNT_ID=... python3 cloud/preflight.py --live
```

`--live` 只读不写：它会把“Token 有效吗、账号 ID 对吗、D1 与 Workers 权限够不够”逐条报出来，
缺哪项照着补。流水线里也内置了同一套体检，缺凭据会在第一步就停，不会跑到建库才炸。

## 3. 点一次部署

仓库 → Actions → **Deploy Cloud API** → Run workflow（分支 main，`dry_run` 留空）。

流水线会自动做完这些，不需要人工介入：

1. `wrangler d1 create plant_factory`（已存在则跳过）
2. 把真实 `database_id` 写进 `wrangler.toml`（原来那串全 0 占位在这里被替换）
3. `d1 migrations apply --remote`（建表 + 索引）
4. 写入 `ADMIN_TOKEN` Secret
5. `wrangler deploy`，捕获 `*.workers.dev` 地址
6. 三条上线断言：`/api/health` 200、白名单源有 CORS 头、陌生源没有、缺字段 422
7. 自动把地址回写进 `official.html` 的 `var CLOUD = ''`，并提交一版

跑完在 Actions 日志里搜 `PUBLIC_URL=`，就是你的接口地址；
官网页刷新后第 11 节上方会出现绿点「接口：已接通」。

## 回滚

- 接口出问题：官网页把 `var CLOUD` 改回空字符串，表单立刻退回 GitHub Issue 通道，站不瘫。
- 数据误删：D1 控制台可导出 SQL；`0001_init.sql` 里有表结构，重建一条命令。
- Token 泄露：在 Cloudflare 页面 Revoke 该 Token，再新建一个换进 Secrets。

## 没有账号也想先看效果

```bash
bash cloud/tunnel-dev.sh
```

本地真 D1 + 免注册隧道，几分钟内就能在公网地址上提交一条询盘、进后台看到它。
隧道是演示级通道（可能有跳板页、地址会变），验证完就按上面三步转正。
