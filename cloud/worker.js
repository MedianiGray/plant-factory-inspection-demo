/**
 * 询盘接收端 · Cloudflare Worker + D1
 * 路由：
 *   POST /api/inquiry   三项入参 → 校验 → 限流 → 落库
 *   GET  /api/health    存活探测
 *   GET  /api/inquiries 需 Bearer ADMIN_TOKEN，返回最近 20 条
 * 设计约束：不存原始 IP，只存加盐哈希；不回显字段，错误信息不泄露内部状态。
 */

const LIMITS = { name: 40, contact: 90, spec: 240 };
const RATE = { window: 3600, max: 5 };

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
    headers: { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store', ...extra }
  });

async function hashIp(ip, salt) {
  const buf = new TextEncoder().encode(`${ip}|${salt}`);
  const dig = await crypto.subtle.digest('SHA-256', buf);
  return [...new Uint8Array(dig)].slice(0, 16).map(b => b.toString(16).padStart(2, '0')).join('');
}

function clean(s) {
  return String(s || '').replace(/[\u0000-\u001f<>]/g, ' ').trim();
}

function validContact(s) {
  return /[^\s@]+@[^\s@]+\.[^\s@]{2,}/.test(s) || /^[A-Za-z0-9_-]{4,}$/.test(s) || /\d{6,}/.test(s);
}

const RETENTION_DAYS = 90;

export default {
  async scheduled(event, env, ctx) {
    const cutoff = new Date(Date.now() - RETENTION_DAYS * 86400_000).toISOString();
    const info = await env.DB.prepare('DELETE FROM inquiries WHERE created_at < ?1').bind(cutoff).run();
    console.log(`cleanup: deleted ${(info.meta && info.meta.changes) || 0} rows older than ${cutoff}`);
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
      const auth = request.headers.get('Authorization') || '';
      if (!env.ADMIN_TOKEN || auth !== `Bearer ${env.ADMIN_TOKEN}`)
        return json({ ok: false, error: 'unauthorized' }, 401, headers);
      const wantCsv = url.searchParams.get('format') === 'csv';
      const { results } = await env.DB.prepare(
        `SELECT id, name, contact, spec, created_at FROM inquiries ORDER BY created_at DESC LIMIT ${wantCsv ? 500 : 20}`
      ).all();

      if (wantCsv) {
        const esc = v => '"' + String(v ?? '').replace(/"/g, '""') + '"';
        const rows = [['id', 'name', 'contact', 'spec', 'created_at'].map(esc).join(',')]
          .concat(results.map(r => [r.id, r.name, r.contact, r.spec, r.created_at].map(esc).join(',')));
        // BOM 让 Excel 正确识别 UTF-8
        return new Response('\ufeff' + rows.join('\r\n'), {
          status: 200,
          headers: { 'Content-Type': 'text/csv; charset=utf-8',
                     'Content-Disposition': 'attachment; filename="inquiries.csv"',
                     ...headers }
        });
      }
      return json({ ok: true, count: results.length, items: results }, 200, headers);
    }

    return json({ ok: false, error: 'not_found' }, 404, headers);
  }
};
