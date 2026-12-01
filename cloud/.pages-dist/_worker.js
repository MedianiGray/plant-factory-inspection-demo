// Pages「高级模式」入口：/api/* 与 /admin 交给 handler.js（与 Worker 同一份逻辑），
// 其余交给静态资源。选这个模式是因为 Pages Functions 的 functions/ 目录在
// `wrangler pages dev <dir>` 下不被识别（日志里是 "No Functions. Shimming..."），
// 而 _worker.js 在本地和线上都稳。
import { handle } from './_lib.js';

export default {
  async fetch(request, env, ctx) {
    const path = new URL(request.url).pathname;
    if (path.startsWith('/api/') || path === '/admin') return handle(request, env);
    return env.ASSETS.fetch(request);
  }
};
