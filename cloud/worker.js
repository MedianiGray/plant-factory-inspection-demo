/**
 * 询盘接收端 · Cloudflare Worker + D1
 * 公开路由：
 *   POST /api/inquiry   三项入参 → 校验 → 限流 → 落库
 *   GET  /api/health    存活探测
 * 鉴权路由（Bearer ADMIN_TOKEN）：
 *   GET /api/inquiries?limit=&offset=&q=&since=&format=csv
 *   GET /api/stats      总量 / 近 7 日 / 独立来源
 *   GET /admin          后台页（HTML 外壳公开，数据仍要口令）
 * 设计约束：不存原始 IP，只存加盐哈希；不回显字段，错误不泄露内部状态。
 */

const LIMITS = { name: 40, contact: 90, spec: 240 };
const RATE = { window: 3600, max: 5 };
const PAGE_MAX = 200;
const RETENTION_DAYS = 90;

const SEC_HEADERS = {
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'no-referrer',
  'X-Frame-Options': 'DENY',
  'Permissions-Policy': 'geolocation=(), camera=(), microphone=()'
};

function cors(origin, env) {
  const allow = (env.ALLOWED_ORIGINS || '').split(',').map(s => s.trim()).filter(Boolean);
  if (!origin) return {};
  if (allow.includes(origin)) {
    return {
      'Access-Control-Allow-Origin': origin,
      'Access-Control-Allow-Methods': 'POST, GET, OPTIONS',
      'Access-Control-Allow-Headers': 'Content-Type, Authorization',
      'Access-Control-Max-Age': '86400',
      'Vary': 'Origin'
    };
  }
  return {};
}

const json = (data, status, extra = {}) =>
  new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store', ...SEC_HEADERS, ...extra }
  });

async function hashIp(ip, salt) {
  const buf = new TextEncoder().encode(`${ip}|${salt}`);
  const dig = await crypto.subtle.digest('SHA-256', buf);
  return [...new Uint8Array(dig)].slice(0, 16).map(b => b.toString(16).padStart(2, '0')).join('');
}

function clean(s) {
  return String(s || '').replace(/[\u0000-\u001f<>]/g, ' ').trim();
}

function validContact(raw) {
  // 允许用户写“微信：xxx / wx xxx / 手机 138…”，先把标签剥掉再判断
  const s = String(raw || '')
    .replace(/^\s*(微信|wechat|wx|vx|qq|邮箱|email|e-?mail|手机|电话|tel|phone)\s*[:：]?\s*/i, '')
    .trim();
  if (/[^\s@]+@[^\s@]+\.[^\s@]{2,}/.test(s)) return true;          // 邮箱
  if (/^[A-Za-z0-9_-]{4,}$/.test(s)) return true;                      // 微信号/账号
  if (/\d{6,}/.test(s)) return true;                                   // 手机号
  return false;
}

/** 定时比较，避免按字符提前返回泄露口令长度/前缀 */
function sameToken(given, expected) {
  if (!expected) return false;
  const a = new TextEncoder().encode(given), b = new TextEncoder().encode(expected);
  if (a.length !== b.length) {
    // 长度不同也走一遍比较，耗时接近
    let diff = 1;
    for (let i = 0; i < b.length; i++) diff |= b[i] ^ (a[i % (a.length || 1)] || 0);
    return false;
  }
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a[i] ^ b[i];
 return diff === 0;
}

function authed(request, env) {
  const h = request.headers.get('Authorization') || '';
  const m = h.match(/^Bearer\s+(.+)$/i);
  return !!m && sameToken(m[1].trim(), env.ADMIN_TOKEN || '');
}

function clampInt(v, def, min, max) {
  const n = parseInt(v, 10);
  if (Number.isNaN(n)) return def;
  return Math.min(max, Math.max(min, n));
}

function csvCell(v) {
  return '"' + String(v ?? '').replace(/"/g, '""') + '"';
}

function csvBody(rows) {
  const head = ['id', 'name', 'contact', 'spec', 'created_at'].map(csvCell).join(',');
  const body = rows.map(r => [r.id, r.name, r.contact, r.spec, r.created_at].map(csvCell).join(','));
  // BOM 让 Excel 正确识别 UTF-8
  return '\ufeff' + [head, ...body].join('\r\n');
}

export default {
  async scheduled(event, env, ctx) {
    const cutoff = new Date(Date.now() - RETENTION_DAYS * 86400_000).toISOString();
    const info = await env.DB.prepare('DELETE FROM inquiries WHERE created_at < ?1').bind(cutoff).run();
    console.log(`cleanup: deleted ${(info.meta && info.meta.changes) || 0} rows older than ${cutoff}`);
    // 自检行（GitHub Actions 每次云体检会写一条）只留 2 小时，免得污染真实询盘
    const smokeCut = new Date(Date.now() - 2 * 3600_000).toISOString();
    const s2 = await env.DB.prepare(
      "DELETE FROM inquiries WHERE created_at < ?1 AND spec LIKE '[自检]%'"
    ).bind(smokeCut).run();
    console.log(`cleanup: deleted ${(s2.meta && s2.meta.changes) || 0} self-test rows older than ${smokeCut}`);
  },

  async fetch(request, env) {
    const url = new URL(request.url);
    const origin = request.headers.get('Origin') || '';
    const headers = cors(origin, env);

    if (request.method === 'OPTIONS') return new Response(null, { status: 204, headers });

    if (url.pathname === '/api/health' && request.method === 'GET') {
      return json({ ok: true, ts: new Date().toISOString() }, 200, headers);
    }

    if (url.pathname === '/api/inquiry' && request.method === 'POST') {
      let body;
      try { body = await request.json(); }
      catch { return json({ ok: false, error: 'invalid_json' }, 400, headers); }

      // 蜜罐：真人看不见这个字段，填了就是脚本
      if (body.hp) return json({ ok: false }, 400, headers);

      const name = clean(body.name), contact = clean(body.contact), spec = clean(body.spec);
      if (!name || !contact || !spec) return json({ ok: false, error: 'missing_field' }, 422, headers);
      if (name.length > LIMITS.name || contact.length > LIMITS.contact || spec.length > LIMITS.spec)
        return json({ ok: false, error: 'too_long' }, 422, headers);
      if (!validContact(contact)) return json({ ok: false, error: 'bad_contact' }, 422, headers);

      const ip = request.headers.get('CF-Connecting-IP') || '0.0.0.0';
      const salt = env.IP_SALT || 'dev-salt';
      const ipHash = await hashIp(ip, salt);

      const since = new Date(Date.now() - RATE.window * 1000).toISOString();
      const { results } = await env.DB.prepare(
        'SELECT COUNT(*) AS n FROM inquiries WHERE ip_hash = ?1 AND created_at >= ?2'
      ).bind(ipHash, since).all();
      const n = (results && results[0] && results[0].n) || 0;
      if (n >= RATE.max) return json({ ok: false, error: 'rate_limited' }, 429, headers);

      const id = crypto.randomUUID();
      const createdAt = new Date().toISOString();
      await env.DB.prepare(
        'INSERT INTO inquiries (id, name, contact, spec, ip_hash, created_at) VALUES (?1, ?2, ?3, ?4, ?5, ?6)'
      ).bind(id, name, contact, spec, ipHash, createdAt).run();

      return json({ ok: true, id, received_at: createdAt }, 201, headers);
    }

    if (url.pathname === '/api/inquiries' && request.method === 'GET') {
      if (!authed(request, env)) return json({ ok: false, error: 'unauthorized' }, 401, headers);

      const wantCsv = url.searchParams.get('format') === 'csv';
      const limit = clampInt(url.searchParams.get('limit'), wantCsv ? 500 : 20, 1, PAGE_MAX);
      const offset = clampInt(url.searchParams.get('offset'), 0, 0, 1e6);
      const q = clean(url.searchParams.get('q') || '').slice(0, 60);
      const since = clean(url.searchParams.get('since') || '').slice(0, 32);

      const where = [];
      const args = [];
      if (q) { where.push('(name LIKE ?' + (args.length + 1) + ' OR contact LIKE ?' + (args.length + 1) + ' OR spec LIKE ?' + (args.length + 1) + ')'); args.push('%' + q + '%'); }
      if (/^\d{4}-\d{2}-\d{2}/.test(since)) { where.push('created_at >= ?' + (args.length + 1)); args.push(since); }

      const sql = `SELECT id, name, contact, spec, created_at FROM inquiries`
        + (where.length ? ' WHERE ' + where.join(' AND ') : '')
        + ' ORDER BY created_at DESC LIMIT ' + limit + ' OFFSET ' + offset;

      const stmt = env.DB.prepare(sql);
      const { results } = await (args.length ? stmt.bind(...args) : stmt).all();

      if (wantCsv) {
        return new Response(csvBody(results), {
          status: 200,
          headers: { 'Content-Type': 'text/csv; charset=utf-8',
                     'Content-Disposition': 'attachment; filename="inquiries.csv"',
                     'Cache-Control': 'no-store', ...SEC_HEADERS, ...headers }
        });
      }
      return json({ ok: true, count: results.length, limit, offset, items: results }, 200, headers);
    }

    if (url.pathname === '/api/stats' && request.method === 'GET') {
      if (!authed(request, env)) return json({ ok: false, error: 'unauthorized' }, 401, headers);
      const total = await env.DB.prepare('SELECT COUNT(*) AS n FROM inquiries').all();
      const uniq = await env.DB.prepare('SELECT COUNT(DISTINCT ip_hash) AS n FROM inquiries').all();
      const daily = await env.DB.prepare(
        `SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS n FROM inquiries
         WHERE created_at >= ?1 GROUP BY day ORDER BY day`
      ).bind(new Date(Date.now() - 7 * 86400_000).toISOString()).all();
      return json({
        ok: true,
        total: (total.results && total.results[0] && total.results[0].n) || 0,
        sources: (uniq.results && uniq.results[0] && uniq.results[0].n) || 0,
        last7: daily.results || []
      }, 200, headers);
    }

    if (url.pathname === '/admin' && request.method === 'GET') {
      return new Response(ADMIN_HTML, {
        status: 200,
        headers: {
          'Content-Type': 'text/html; charset=utf-8',
          'Cache-Control': 'no-store',
          ...SEC_HEADERS,
          'Content-Security-Policy':
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'"
        }
      });
    }

    return json({ ok: false, error: 'not_found' }, 404, headers);
  }
};

const ADMIN_HTML = `<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>询盘后台 · 数控植物工厂</title>
<style>
:root{--bg:#0a1220;--card:#101b2e;--line:#1e2c44;--txt:#e6ebf2;--dim:#93a2b8;--acc:#7db3ff}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--txt);font:15px/1.6 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:1100px;margin:0 auto;padding:28px 20px 64px}
h1{font-size:20px;margin:0 0 4px}
.sub{color:var(--dim);font-size:13px;margin-bottom:20px}
.bar{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:16px}
input,button{font:inherit;border-radius:8px;border:1px solid var(--line);background:#0e1a2c;color:var(--txt);padding:9px 12px}
input:focus{outline:2px solid var(--acc);outline-offset:2px}
button{cursor:pointer;background:#16233a}
button.primary{background:#1d3a6b;border-color:#2b5aa6}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin:18px 0}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px}
.card b{display:block;font-size:24px;letter-spacing:.5px}
.card span{color:var(--dim);font-size:12px}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);border-radius:12px;overflow:hidden}
th,td{padding:11px 12px;text-align:left;font-size:13px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--dim);font-weight:500;background:#0d1728}
td.spec{max-width:420px}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;color:var(--dim)}
.msg{color:var(--dim);font-size:13px;min-height:20px}
.hint{color:var(--dim);font-size:12px;margin-top:14px}
</style></head><body><div class="wrap">
<h1>询盘后台</h1>
<div class="sub">数控植物工厂 · 官网页咨询入口</div>
<div class="bar">
  <input id="tok" type="password" placeholder="管理口令（ADMIN_TOKEN）" style="min-width:280px;flex:1" autocomplete="off">
  <input id="q" placeholder="搜索称呼/联系方式/需求" style="min-width:200px;flex:1">
  <button class="primary" id="load">查询</button>
  <button id="csv">导出 CSV</button>
</div>
<div class="msg" id="msg"></div>
<div class="cards">
  <div class="card"><b id="c-total">–</b><span>累计询盘</span></div>
  <div class="card"><b id="c-src">–</b><span>独立来源</span></div>
  <div class="card"><b id="c-day">–</b><span>近 7 日</span></div>
</div>
<table><thead><tr><th style="width:150px">时间</th><th style="width:130px">称呼</th><th style="width:180px">联系方式</th><th>需求</th></tr></thead>
<tbody id="rows"><tr><td colspan="4" class="msg">输入口令后点“查询”。</td></tr></tbody></table>
<div class="hint">口令只存在本页内存，刷新即失效；接口不记录原始 IP，只存加盐哈希前 16 位。记录保留 90 天后自动清理。</div>
</div>
<script>
var el = function(id){ return document.getElementById(id); };
var token = '';
function msg(t){ el('msg').textContent = t || ''; }
function fmt(iso){ return iso ? iso.replace('T',' ').slice(0,19) : ''; }
function esc(s){ return String(s==null?'':s).replace(/[&<>"']/g, function(c){
  return ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]; }); }

async function api(path){
  var r = await fetch(path, { headers: { Authorization: 'Bearer ' + token } });
  if (r.status === 401) throw new Error('口令不对或未配置 ADMIN_TOKEN');
  if (!r.ok) throw new Error('接口返回 ' + r.status);
  return r.json();
}

async function load(){
  token = el('tok').value.trim();
  if (!token){ msg('先填口令'); return; }
  msg('查询中…');
  try {
    var q = el('q').value.trim();
    var data = await api('/api/inquiries?limit=50' + (q ? '&q=' + encodeURIComponent(q) : ''));
    var rows = data.items || [];
    el('rows').innerHTML = rows.length ? rows.map(function(r){
      return '<tr><td class="mono">' + fmt(r.created_at) + '</td><td>' + esc(r.name) +
        '</td><td class="mono">' + esc(r.contact) + '</td><td class="spec">' + esc(r.spec) + '</td></tr>';
    }).join('') : '<tr><td colspan="4" class="msg">没有记录。</td></tr>';
    var st = await api('/api/stats');
    el('c-total').textContent = st.total;
    el('c-src').textContent = st.sources;
    el('c-day').textContent = (st.last7 || []).reduce(function(a,b){ return a + b.n; }, 0);
    msg('共 ' + data.count + ' 条，最多显示 50 条。');
  } catch (e){ msg('✗ ' + e.message); }
}

el('load').onclick = load;
el('tok').addEventListener('keydown', function(e){ if (e.key === 'Enter') load(); });
el('csv').onclick = async function(){
  token = el('tok').value.trim();
  if (!token){ msg('先填口令'); return; }
  try {
    var q = el('q').value.trim();
    var r = await fetch('/api/inquiries?format=csv&limit=500' + (q ? '&q=' + encodeURIComponent(q) : ''),
                        { headers: { Authorization: 'Bearer ' + token } });
    if (!r.ok) throw new Error('导出失败 ' + r.status);
    var blob = await r.blob();
    var a = document.createElement('a');
    a.href = URL.createObjectURL(blob); a.download = 'inquiries.csv'; a.click();
    msg('已导出 CSV（含 BOM，Excel 直接可读）。');
  } catch (e){ msg('✗ ' + e.message); }
};
</script></body></html>`;
