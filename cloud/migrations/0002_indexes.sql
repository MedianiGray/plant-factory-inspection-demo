-- 查询与清理都会用到：按时间倒序、按 ip_hash 限流窗口
CREATE INDEX IF NOT EXISTS idx_inquiries_created_at ON inquiries (created_at);
-- 注：ip_hash+created_at 的组合索引已在 0001 建好（idx_ip_time），此处不再重复建
