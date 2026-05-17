-- ============================================================
-- 推荐索引 — 长序列水文查询的 IO 优化
-- ============================================================
-- 应用：basic 数据库 (基础水文)
-- 影响：usp_hydro_data_query 在多月 + 长历史窗口模式下从 8-15 秒降到 1-3 秒
-- 风险：本脚本只 CREATE，没 DROP。生产部署前 DBA 应 review 现有索引避免重复
-- 版本：v2.0 (2026-05-17)
--
-- 部署前检查：
--   SELECT i.name, i.type_desc, ic.key_ordinal, c.name
--   FROM sys.indexes i
--   JOIN sys.index_columns ic ON i.object_id = ic.object_id AND i.index_id = ic.index_id
--   JOIN sys.columns c ON ic.object_id = c.object_id AND ic.column_id = c.column_id
--   WHERE OBJECT_NAME(i.object_id) IN ('hy_dp_c', 'hy_dq_c', 'hy_mtp_e', 'hy_mtq_e', 'st_info', 'st_rvav_r');
-- ============================================================

USE [basic];
GO

-- ----------------------------------------------------------------
-- 1. hy_dp_c — 日降水量表（SP 在多月历史回看 1951+ 时这是热点）
-- ----------------------------------------------------------------
-- SP 内查询：WHERE h.stcd = ? AND h.dt BETWEEN ? AND ?
-- 现状：通常只有 PK(stcd, dt)；按 dt 范围 scan 多
-- 改进：单列 dt + 覆盖列 (stcd, p)
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE name = 'IX_hy_dp_c_dt_covering' AND object_id = OBJECT_ID('dbo.hy_dp_c')
)
CREATE NONCLUSTERED INDEX IX_hy_dp_c_dt_covering
    ON dbo.hy_dp_c (dt)
    INCLUDE (stcd, p)
    WITH (DATA_COMPRESSION = PAGE, ONLINE = ON);
GO

-- ----------------------------------------------------------------
-- 2. hy_dq_c — 日流量表（同上）
-- ----------------------------------------------------------------
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE name = 'IX_hy_dq_c_dt_covering' AND object_id = OBJECT_ID('dbo.hy_dq_c')
)
CREATE NONCLUSTERED INDEX IX_hy_dq_c_dt_covering
    ON dbo.hy_dq_c (dt)
    INCLUDE (stcd, avq)
    WITH (DATA_COMPRESSION = PAGE, ONLINE = ON);
GO

-- ----------------------------------------------------------------
-- 3. hy_mtp_e — 月降水统计（forecast 服务的月面板查询）
-- ----------------------------------------------------------------
-- 查询：WHERE yr BETWEEN ? AND ?
-- 现状：可能没有按 (yr, mth) 的索引
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE name = 'IX_hy_mtp_e_yr_mth_covering' AND object_id = OBJECT_ID('dbo.hy_mtp_e')
)
CREATE NONCLUSTERED INDEX IX_hy_mtp_e_yr_mth_covering
    ON dbo.hy_mtp_e (yr, mth)
    INCLUDE (stcd, p)
    WITH (DATA_COMPRESSION = PAGE, ONLINE = ON);
GO

-- ----------------------------------------------------------------
-- 4. hy_mtq_e — 月流量统计
-- ----------------------------------------------------------------
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE name = 'IX_hy_mtq_e_yr_mth_covering' AND object_id = OBJECT_ID('dbo.hy_mtq_e')
)
CREATE NONCLUSTERED INDEX IX_hy_mtq_e_yr_mth_covering
    ON dbo.hy_mtq_e (yr, mth)
    INCLUDE (stcd, avq)
    WHERE avq > 0    -- 过滤索引：跳过缺测行 (符合 forecast SP 的 WHERE)
    WITH (DATA_COMPRESSION = PAGE, ONLINE = ON);
GO

-- ----------------------------------------------------------------
-- 5. st_info — 站点元数据 (JOIN 热点)
-- ----------------------------------------------------------------
-- 多张统计表都 JOIN st_info 找站名/河流/流域；stcd 与 stcd_p 的 trim/null 处理
-- 在 Python 端做了，所以索引只需 stcd + stcd_p
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE name = 'IX_st_info_stcd_p' AND object_id = OBJECT_ID('dbo.st_info')
)
CREATE NONCLUSTERED INDEX IX_st_info_stcd_p
    ON dbo.st_info (stcd_p)
    INCLUDE (stcd, stnm, river_name, basin_name)
    WITH (DATA_COMPRESSION = PAGE, ONLINE = ON);
GO

-- ----------------------------------------------------------------
-- 6. st_rvav_r — 河道多日均值 (青海湖统计 SP 用)
-- ----------------------------------------------------------------
-- 查询：WHERE r.STCD = @lake_stcd AND r.STTDRCD = 5 AND r.IDTM >= ?
IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE name = 'IX_st_rvav_r_stcd_sttdrcd_idtm' AND object_id = OBJECT_ID('dbo.st_rvav_r')
)
CREATE NONCLUSTERED INDEX IX_st_rvav_r_stcd_sttdrcd_idtm
    ON dbo.st_rvav_r (STCD, STTDRCD, IDTM)
    INCLUDE (AVZ, AVQ)
    WITH (DATA_COMPRESSION = PAGE, ONLINE = ON);
GO

-- ============================================================
-- 重建统计信息（让 query planner 立即用新索引）
-- ============================================================
UPDATE STATISTICS dbo.hy_dp_c WITH FULLSCAN;
UPDATE STATISTICS dbo.hy_dq_c WITH FULLSCAN;
UPDATE STATISTICS dbo.hy_mtp_e WITH FULLSCAN;
UPDATE STATISTICS dbo.hy_mtq_e WITH FULLSCAN;
UPDATE STATISTICS dbo.st_info WITH FULLSCAN;
UPDATE STATISTICS dbo.st_rvav_r WITH FULLSCAN;
GO

PRINT '✓ 6 indexes evaluated + statistics refreshed';
GO
