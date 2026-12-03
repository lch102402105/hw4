-- 实验四：Selenium + MySQL 建表脚本
-- 运行方式：mysql -uroot -p < sql/init_tables.sql
-- 或由 db.MySQLWriter.init_schema() 自动执行
-- 使用独立的 lab4_db，避免与前面实验的 spider_db.t_stock 冲突

CREATE DATABASE IF NOT EXISTS lab4_db DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci;
USE lab4_db;

-- 作业①：东方财富沪深A股 / 上证A股 / 深证A股行情
-- 行情列保留页面原始显示值（含 %、万、亿），因此使用 VARCHAR。
CREATE TABLE IF NOT EXISTS t_stock (
    id               INT AUTO_INCREMENT PRIMARY KEY COMMENT '序号',
    bStockNo         VARCHAR(16)  NOT NULL COMMENT '股票代码',
    bStockName       VARCHAR(64)  NOT NULL COMMENT '股票名称',
    fLatestPrice     VARCHAR(24)  DEFAULT '' COMMENT '最新报价',
    fChangePercent   VARCHAR(24)  DEFAULT '' COMMENT '涨跌幅',
    fChangeAmount    VARCHAR(24)  DEFAULT '' COMMENT '涨跌额',
    fVolume          VARCHAR(24)  DEFAULT '' COMMENT '成交量',
    fTurnover        VARCHAR(24)  DEFAULT '' COMMENT '成交额',
    fAmplitude       VARCHAR(24)  DEFAULT '' COMMENT '振幅',
    fHigh            VARCHAR(24)  DEFAULT '' COMMENT '最高',
    fLow             VARCHAR(24)  DEFAULT '' COMMENT '最低',
    fOpen            VARCHAR(24)  DEFAULT '' COMMENT '今开',
    fPrevClose       VARCHAR(24)  DEFAULT '' COMMENT '昨收',
    sBoard           VARCHAR(32)  DEFAULT '' COMMENT '所属板块',
    sCrawlTime       DATETIME     DEFAULT NULL COMMENT '抓取时间',
    UNIQUE KEY uk_stock_board (bStockNo, sBoard)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='东方财富A股行情表';

-- 作业②：中国大学MOOC课程信息
CREATE TABLE IF NOT EXISTS t_mooc_course (
    id           INT AUTO_INCREMENT PRIMARY KEY COMMENT '序号',
    cCourseNo    VARCHAR(64)  NOT NULL COMMENT '课程号，如 BIT-1001870002',
    cCourse      VARCHAR(255) DEFAULT '' COMMENT '课程名称',
    cCollege     VARCHAR(128) DEFAULT '' COMMENT '学校名称',
    cTeacher     VARCHAR(128) DEFAULT '' COMMENT '主讲教师',
    cTeam        VARCHAR(512) DEFAULT '' COMMENT '团队成员',
    cCount       VARCHAR(64)  DEFAULT '' COMMENT '参加人数',
    cProcess     VARCHAR(128) DEFAULT '' COMMENT '课程进度/开课时间',
    cBrief       TEXT         COMMENT '课程简介',
    sCrawlTime   DATETIME     DEFAULT NULL COMMENT '抓取时间',
    UNIQUE KEY uk_course_no (cCourseNo)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='中国大学MOOC课程信息表';
