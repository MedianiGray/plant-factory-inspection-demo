-- 查询与清理都会用到：按时间倒序、按 ip_hash 限流窗口
CREATE INDEX IF NOT EXISTS idx_inquiries_created_at ON inquiries (created_at);
CREATE INDEX IF NOT EXISTS idx_inquiries_ip_time ON inquiries (ip_hash, created_at);
