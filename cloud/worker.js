// Cloudflare Worker 入口：把真正的逻辑放在 handler.js，Pages Functions 那边复用同一份。
import { handle, cleanup } from './handler.js';

export default {
  async scheduled(event, env, ctx) {
    await cleanup(env);
  },
  fetch: handle
};
