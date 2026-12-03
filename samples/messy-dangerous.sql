-- 故意写得有风险的 SQL,用于测试 SQL 检测能力
-- 1. 无 WHERE 的 DELETE:全表删除
DELETE FROM users;

-- 2. 无 WHERE 的 UPDATE:整表更新
UPDATE orders SET status = 'archived';

-- 3. DROP 危险操作
DROP TABLE legacy_logs;

-- 4. TRUNCATE 清空表
TRUNCATE TABLE sessions;

-- 5. SELECT * 且无 LIMIT:大查询 + 拉全列
SELECT * FROM events WHERE created_at > '2024-01-01';

-- 6. SELECT * 无 WHERE 无 LIMIT
SELECT * FROM users;

-- 7. 拼接 SQL(注入风险示例)
SELECT * FROM users WHERE name = 'admin' OR '1'='1';

-- 8. 正常查询:有 WHERE + LIMIT,不应报警
SELECT id, name FROM users WHERE status = 'active' LIMIT 100;

-- 9. 插入 + 更新(带 WHERE)
INSERT INTO audit_log (user_id, action) VALUES (1, 'login');
UPDATE users SET last_login = NOW() WHERE id = 1;
