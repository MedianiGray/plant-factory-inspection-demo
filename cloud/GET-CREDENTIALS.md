# 拿凭据：从零到能部署（只有两步必须你本人做）

整条链路里，唯一我做不了的是**注册账号、收验证邮件、在后台点授权**——这些是身份操作。
其余全部已就绪：代码、测试、流水线、体检脚本。

下面按“最快闭环”排：先确认你已经有什么，再决定走 A 还是 B。

## 零、先确认手里有什么（30 秒）

| 手里已有的东西 | 走哪条 | 还需要 |
|---|---|---|
| Cloudflare 账号 + 能登录 | **A 建 Token** | 2 分钟，纯点鼠标 |
| 邮箱，没有 Cloudflare 账号 | 先注册（1 分钟），再走 A | 邮箱验证那一封邮件 |
| 一台能开浏览器的电脑 | **B 本地 wrangler login** | 4 分钟，不用建 Token |
| 什么都没有、也不想注册 | 隧道联调（演示级） | 见文末，只能看效果不能转正 |

注册地址：<https://dash.cloudflare.com/sign-up>（邮箱 + 密码即可）。
**免费额度足够**：Workers 免费计划 10 万次请求/天、D1 免费 5 GB 存储 + 每天 500 万行读 +
10 万行写，官方写明无需信用卡 [1][2]。这个站点一天的询盘量连零头都用不到。
如果注册过程跳出“要绑卡/要付费”，**立刻停下告诉我**，那是选了付费计划，不要付。

---

## A 路：建一个只能碰 Workers/D1 的 API Token

### A1 建 Token

1. 登录后打开 <https://dash.cloudflare.com/profile/api-tokens>
2. 点 **Create Token** → 往下找 **Create Custom Token**（不要用 Global API Key）
3. **Permissions** 加两行，别的都不要给：
   - `Account` → `Workers Scripts` → **Edit**
   - `Account` → `D1` → **Edit**
   （想在 Actions 日志里读出账号名，可再加 `Account` → `Account Settings` → `Read`）
4. **Account Resources** 选 `Include` → 你自己的账号
5. **Zone Resources** 这项目用不上，随便留空；TTL 建议 `No expiry` 或设一年
6. **Continue to summary** → **Create Token**
7. 页面上只显示一次的 40 位字符串，立刻复制

校准过的事实：Cloudflare 官方 Token 模板表里，*Edit Cloudflare Workers* 给的是 Workers Routes
Write（Zone）、Workers Scripts Write、Workers KV Storage Write、Workers Tail Read、
Workers R2 Storage Write、Account Settings Read——**没有 D1** [3]。所以照模板建出来的 Token
会在 `d1 create/migrations` 那一步 403。自定义 Token 只加两行，权限面反而更小。

### A2 Account ID：可以不用管

体检脚本会用 Token 自己列出它能访问的账号；**只有一个账号时自动采用**，流水线也会自动带下去。
所以你只配一个 `CLOUDFLARE_API_TOKEN` 就能部署。

只有当 Token 能访问**多个**账号时才要显式指定：Workers 概览页
<https://dash.cloudflare.com/?to=/:account/workers-and-pages> 右侧栏的 `Account ID`
（32 位十六进制），或地址栏 `dash.cloudflare.com/<这一串>/...`。

### A3 灌进仓库 Secrets

仓库 → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**

| Name | Value | 必填 |
|---|---|---|
| `CLOUDFLARE_API_TOKEN` | A1 复制的 40 位字符串 | **是（只需这一个）** |
| `CLOUDFLARE_ACCOUNT_ID` | A2 的 32 位十六进制 | 仅多账号时 |
| `ADMIN_TOKEN` | 自己定，≥24 位随机字符 | 建议 |

`ADMIN_TOKEN` 是 `/admin` 后台和列表接口的唯一钥匙。不配也能收询盘，但后台永远 401。

粘贴注意：不要带首尾空格、引号、换行；Secret 保存后无法回读，粘错了只能重设。

### A4 点一次部署

**Actions** → **Deploy Cloud API** → **Run workflow**（main 分支，`dry_run` 留空）。

流水线自带前置体检：凭据缺失或权限不够会在第一步就明确报出缺哪一项，不会跑到建库才炸。
成功后日志里搜 `WORKER_URL`，官网页会自动接上并在第 11 节显示绿点。

---

## B 路：本机浏览器授权，不建 Token

在**有浏览器的电脑**上（本机 Windows 或任何装了 Node 的机器），仓库目录下：

```bash
cd cloud && npx wrangler login
```

浏览器弹出一个授权页，点 **Allow** 即可（这一步只有你能点：需要登录态）。授权后 wrangler
把 OAuth 凭据存在本机，接着：

```bash
bash cloud/deploy.sh          # 建库→迁移→部署→探活→自动回写官网页
```

B 路的凭据只在**那台机器**上有效，CI 用不到；想让流水线也能自动部署，仍需 A 路的 Token。

---

## 部署前先自己体检（不用等我）

```bash
# 离线：配置、迁移幂等性、页面绑定往返——不需要任何凭据，CI 每次都在跑
python3 cloud/preflight.py --shape

# 联网：Token 是否有效、账号对不对、D1/Workers 权限够不够
CLOUDFLARE_API_TOKEN=xxx CLOUDFLARE_ACCOUNT_ID=yyy python3 cloud/preflight.py --live
```

`--live` 只读不写：不改配置、不建库、不部署。它的输出就是权限清单，缺哪项照着补。

## 常见报错对着查

| 报错 | 真正原因 | 补法 |
|---|---|---|
| `1000: Invalid API Token` | Token 不存在/撤销/复制不全 | 重建 Token，确认复制完整 40 位 |
| `6003: Invalid request headers` | Token 里混进了空格、引号、换行 | 重设 Secret，只贴纯字符串 |
| `Authentication error` / 10000 | Token 已过期或被停用 | 新建一枚，TTL 设长一点 |
| 建库时 403 / `10000` | Token 缺 `D1 → Edit` | 编辑 Token 权限，重新保存 |
| 部署时 `not authorized` | Token 缺 `Workers Scripts → Edit` | 同上 |
| `无法自动判定` / `Unable to determine account` | Token 能访问多个账号 | 按 A2 显式配 32 位 Account ID |
| Secret 显示 `***` 但对不上 | Secret 不可回读，只能重设 | 删掉重建 |

---

## 没有任何账号也能先看真效果

```bash
bash cloud/tunnel-dev.sh
```

本地真 D1 + 免注册隧道，几分钟就能在公网提交一条询盘并在后台看到它。
**这是演示级通道**：地址会变、可能有跳板页、不能当生产入口。它是“先看到闭环”，不是“上线”。

[1] Cloudflare Workers 定价页（Free 计划 10 万请求/天，官方标注 no credit card required）：
<https://developers.cloudflare.com/workers/platform/pricing/>
[2] Cloudflare D1 定价页（Free：5 GB 存储、500 万行读/天、10 万行写/天）：
<https://workers.cloudflare.com/product/d1/>
[3] Cloudflare 官方 API Token 模板权限表（Edit Cloudflare Workers 不含 D1）：
<https://developers.cloudflare.com/fundamentals/api/reference/template>
