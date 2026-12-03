# -*- coding: utf-8 -*-
"""实验四公共配置。

所有敏感信息（MySQL 账号、MOOC 账号）都通过环境变量传入，
避免把密码硬编码进代码，方便直接提交到 Gitee。
"""
from __future__ import annotations

import os
from pathlib import Path

# 项目根目录与各输出目录
BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "output"
IMAGE_DIR = BASE_DIR / "images"
SQL_DIR = BASE_DIR / "sql"
SQL_FILE = SQL_DIR / "init_tables.sql"


def env_bool(name: str, default: bool) -> bool:
    """读取布尔型环境变量，支持 1/0、true/false、yes/no。"""
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


# ---------------- MySQL ----------------
MYSQL_ENABLED = env_bool("MYSQL_ENABLED", True)
MYSQL_HOST = os.getenv("MYSQL_HOST", "127.0.0.1")
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306"))
MYSQL_USER = os.getenv("MYSQL_USER", "root")
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "")
MYSQL_DATABASE = os.getenv("MYSQL_DATABASE", "lab4_db")

# ---------------- Selenium ----------------
SELENIUM_WAIT = int(os.getenv("SELENIUM_WAIT", "20"))  # 显式等待超时（秒）
SELENIUM_HEADLESS = env_bool("SELENIUM_HEADLESS", True)  # 无头模式
BROWSER_WINDOW = (1680, 1050)  # 截图用的浏览器窗口大小

# ---------------- 中国大学 MOOC ----------------
# 模拟登录账号：不提供时自动跳过登录，仅抓取公开课程页
MOOC_USERNAME = os.getenv("MOOC_USERNAME", "")
MOOC_PASSWORD = os.getenv("MOOC_PASSWORD", "")
MOOC_COOKIE_FILE = os.getenv("MOOC_COOKIE_FILE", "")  # 已登录 Cookie（JSON）
MOOC_MANUAL_VERIFY = env_bool("MOOC_MANUAL_VERIFY", False)  # 验证码人工接管
MOOC_VERIFY_TIMEOUT = int(os.getenv("MOOC_VERIFY_TIMEOUT", "120"))


def ensure_dirs() -> None:
    """确保输出目录存在。"""
    for directory in (OUTPUT_DIR, IMAGE_DIR):
        directory.mkdir(parents=True, exist_ok=True)
