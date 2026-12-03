# -*- coding: utf-8 -*-
"""MySQL 存储层：建表 + 批量 UPSERT。

作业①、作业② 共用。数据库不可用时返回 False，
由调用方降级为 CSV/JSON 输出，爬虫主流程不会被中断。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402


def _clean_sql_statements(sql_text: str) -> list[str]:
    """去掉纯注释行，再按分号拆成可逐条执行的 SQL。"""
    lines = [
        line for line in sql_text.splitlines()
        if not line.strip().startswith("--") and line.strip()
    ]
    return [item.strip() for item in "\n".join(lines).split(";") if item.strip()]


class MySQLWriter:
    """轻量 MySQL 写入器，使用 PyMySQL + 参数化 SQL。"""

    def __init__(self) -> None:
        self.connection: Any = None
        self.enabled: bool = config.MYSQL_ENABLED

    def connect(self) -> bool:
        """连接 MySQL（先不指定库，便于 CREATE DATABASE）。"""
        if not self.enabled:
            print("[MySQL] MYSQL_ENABLED=0，本次不写数据库，仅导出 CSV/JSON。")
            return False
        try:
            import pymysql  # 延迟导入：无 MySQL 环境也能跑爬虫
        except ImportError:
            print("[MySQL] 未安装 pymysql，请执行 py -3.11 -m pip install -r requirements.txt")
            return False

        try:
            self.connection = pymysql.connect(
                host=config.MYSQL_HOST,
                port=config.MYSQL_PORT,
                user=config.MYSQL_USER,
                password=config.MYSQL_PASSWORD,
                charset="utf8mb4",
                autocommit=True,
                connect_timeout=5,
            )
            print(f"[MySQL] 已连接 {config.MYSQL_HOST}:{config.MYSQL_PORT}")
            return True
        except Exception as exc:  # noqa: BLE001 - 网络/密码错误统一降级
            print(f"[MySQL] 连接失败（{exc}），改为仅导出 CSV/JSON。")
            self.connection = None
            return False

    def init_schema(self) -> bool:
        """执行 sql/init_tables.sql，创建数据库和两张结果表。"""
        if self.connection is None:
            return False
        try:
            sql_text = config.SQL_FILE.read_text(encoding="utf-8")
            # 允许通过环境变量换库名，SQL 文件里只写默认库 lab4_db
            sql_text = sql_text.replace("lab4_db", config.MYSQL_DATABASE)
            statements = _clean_sql_statements(sql_text)
            with self.connection.cursor() as cursor:
                for statement in statements:
                    cursor.execute(statement)
            print(f"[MySQL] 已初始化数据库 {config.MYSQL_DATABASE}")
            return True
        except Exception as exc:  # noqa: BLE001
            print(f"[MySQL] 建表失败：{exc}")
            return False

    def upsert_many(
        self,
        table: str,
        columns: Sequence[str],
        rows: list[dict[str, Any]],
    ) -> int:
        """批量写入；主键/唯一键冲突时更新非 id 字段，保证可重复运行。"""
        if self.connection is None or not rows:
            return 0
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table):
            raise ValueError(f"非法表名：{table}")

        column_sql = ", ".join(f"`{col}`" for col in columns)
        placeholder_sql = ", ".join(["%s"] * len(columns))
        update_sql = ", ".join(
            f"`{col}` = VALUES(`{col}`)" for col in columns if col != "id"
        )
        sql = (
            f"INSERT INTO `{table}` ({column_sql}) VALUES ({placeholder_sql}) "
            f"ON DUPLICATE KEY UPDATE {update_sql}"
        )
        values = [
            tuple(row.get(col, "") for col in columns)
            for row in rows
        ]
        try:
            with self.connection.cursor() as cursor:
                cursor.executemany(sql, values)
            print(f"[MySQL] {table} 写入/更新 {len(rows)} 条")
            return len(rows)
        except Exception as exc:  # noqa: BLE001
            print(f"[MySQL] 写入 {table} 失败：{exc}")
            return 0

    def count_rows(self, table: str) -> int:
        """统计表中记录数，用于运行结果校验。"""
        if self.connection is None:
            return 0
        with self.connection.cursor() as cursor:
            cursor.execute(f"SELECT COUNT(*) FROM `{table}`")
            return int(cursor.fetchone()[0])

    def close(self) -> None:
        """关闭连接。"""
        if self.connection is not None:
            self.connection.close()
            self.connection = None
