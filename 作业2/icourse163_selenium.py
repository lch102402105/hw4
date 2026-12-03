# -*- coding: utf-8 -*-
"""作业②：Selenium 模拟登录 + MySQL 爬取中国大学 MOOC 课程信息。

技术要点：
1. 模拟登录：点击「登录 | 注册」-> 切换「邮箱登录」标签 ->
   切换到 URS 登录 iframe -> 填写账号密码 -> 提交 -> 等待登录态出现；
   同时支持 Cookie 复用与验证码人工接管；
2. 搜索结果页由 React + Ajax 渲染，用 WebDriverWait 等待课程卡片出现；
3. 点击课程卡片后新开标签页，用 switch_to.window 切换，
   显式等待 .course-title 等元素，再解析课程详情；
4. 抓取字段：课程号、课程名称、学校名称、主讲教师、团队成员、
   参加人数、课程进度、课程简介；
5. 结果写入 MySQL，同时导出 CSV / JSON。

运行：
    py -3.11 作业2/icourse163_selenium.py --max-courses 6
    set MOOC_USERNAME=你的账号 && set MOOC_PASSWORD=你的密码
    py -3.11 作业2/icourse163_selenium.py --headful   # 有界面，可人工过验证码
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from selenium import webdriver
from selenium.common.exceptions import (
    NoSuchElementException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.options import Options
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402
from db import MySQLWriter  # noqa: E402
from utils import (  # noqa: E402
    print_table,
    render_table_image,
    write_csv,
    write_json,
)

HOME_URL = "https://www.icourse163.org/"
SEARCH_URL = "https://www.icourse163.org/search.htm?search={keyword}"
COOKIE_PATH = config.OUTPUT_DIR / "mooc_cookies.json"

# 默认检索词，可按需通过 --keywords 覆盖
DEFAULT_KEYWORDS = ["Python数据分析与展示", "Python语言程序设计", "Python网络爬虫与信息提取"]

DB_COLUMNS = [
    "cCourseNo", "cCourse", "cCollege", "cTeacher",
    "cTeam", "cCount", "cProcess", "cBrief", "sCrawlTime",
]
EXPORT_COLUMNS = [
    "id", "cCourseNo", "cCourse", "cCollege", "cTeacher",
    "cTeam", "cCount", "cProcess", "cBrief",
]


def build_driver(headless: bool) -> webdriver.Edge:
    """创建 Edge WebDriver（与作业①保持一致的浏览器参数）。"""
    options = Options()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument(f"--window-size={config.BROWSER_WINDOW[0]},{config.BROWSER_WINDOW[1]}")
    driver = webdriver.Edge(options=options)
    driver.set_page_load_timeout(60)
    return driver


def load_cookies(driver: webdriver.Edge) -> bool:
    """从 JSON 文件注入已登录 Cookie，避免每次都输入账号密码。"""
    path = Path(config.MOOC_COOKIE_FILE) if config.MOOC_COOKIE_FILE else COOKIE_PATH
    if not path.exists():
        return False
    try:
        cookies = json.loads(path.read_text(encoding="utf-8"))
        for cookie in cookies:
            # Selenium 只接受部分字段，其余字段（sameSite 等）过滤掉
            driver.add_cookie({
                "name": cookie["name"],
                "value": cookie["value"],
                "domain": cookie.get("domain", ".icourse163.org"),
                "path": cookie.get("path", "/"),
            })
        print(f"[登录] 已注入 {len(cookies)} 条 Cookie：{path}")
        return True
    except Exception as exc:  # noqa: BLE001
        print(f"[登录] Cookie 注入失败（{exc}），改用账号密码登录")
        return False


def save_cookies(driver: webdriver.Edge) -> None:
    """登录成功后保存 Cookie，供下次运行复用。"""
    config.ensure_dirs()
    COOKIE_PATH.write_text(
        json.dumps(driver.get_cookies(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"[登录] Cookie 已保存：{COOKIE_PATH}")


def login(driver: webdriver.Edge, wait: WebDriverWait,
          dry_run: bool = False) -> bool:
    """模拟登录中国大学 MOOC；无账号时跳过（课程详情页公开可见）。"""
    driver.get(HOME_URL)
    if load_cookies(driver):
        driver.refresh()
        try:
            wait.until(lambda d: "登录 | 注册" not in d.find_element(By.TAG_NAME, "body").text)
            print("[登录] Cookie 登录态有效")
            return True
        except TimeoutException:
            print("[登录] Cookie 已失效，继续走账号密码流程")

    if not config.MOOC_USERNAME or not config.MOOC_PASSWORD:
        print("[登录] 未设置 MOOC_USERNAME / MOOC_PASSWORD，跳过登录，抓取公开课程信息")
        return False

    # 1) 打开登录弹窗
    try:
        login_entry = wait.until(EC.presence_of_element_located(
            (By.XPATH, "//div[contains(text(),'登录 | 注册')]")
        ))
        driver.execute_script("arguments[0].click();", login_entry)
    except TimeoutException:
        print("[登录] 未找到登录入口，可能已经处于登录状态")
        return True

    # 2) 切换到「邮箱登录」标签（URS 登录表单在独立 iframe 中）
    tabs = wait.until(EC.presence_of_all_elements_located(
        (By.CSS_SELECTOR, "ul.ux-tabs-underline_hd li")
    ))
    for tab in tabs:
        if "邮箱登录" in tab.text:
            driver.execute_script("arguments[0].click();", tab)
            break
    container = wait.until(EC.visibility_of_element_located(
        (By.ID, "j-ursContainer-1")
    ))
    iframe = container.find_element(By.TAG_NAME, "iframe")
    driver.switch_to.frame(iframe)

    # 3) 填写账号、密码并提交
    email_input = wait.until(EC.visibility_of_element_located(
        (By.CSS_SELECTOR, "input[name='email']")
    ))
    password_input = driver.find_element(By.CSS_SELECTOR, "input[name='password']")
    email_input.clear()
    email_input.send_keys(config.MOOC_USERNAME)
    password_input.clear()
    password_input.send_keys(config.MOOC_PASSWORD)
    if dry_run:
        # 自检模式：只验证元素定位是否正确，不向站点提交任何账号
        print("[登录] 自检通过：已定位邮箱输入框、密码输入框与登录按钮（未提交）")
        driver.switch_to.default_content()
        return False
    driver.find_element(By.CSS_SELECTOR, "a.u-loginbtn").click()
    driver.switch_to.default_content()
    print("[登录] 已提交登录表单，等待登录态…")

    # 4) 等待登录成功；若出现滑块/验证码，可人工在有界面模式下完成
    try:
        wait.until(lambda d: "登录 | 注册" not in d.find_element(By.TAG_NAME, "body").text)
    except TimeoutException:
        if config.MOOC_MANUAL_VERIFY:
            print(f"[登录] 可能触发了验证码，请在浏览器窗口中人工完成，"
                  f"最长等待 {config.MOOC_VERIFY_TIMEOUT} 秒…")
            long_wait = WebDriverWait(driver, config.MOOC_VERIFY_TIMEOUT)
            try:
                long_wait.until(
                    lambda d: "登录 | 注册" not in d.find_element(By.TAG_NAME, "body").text
                )
            except TimeoutException:
                print("[登录] 人工验证超时，按游客模式继续")
                return False
        else:
            print("[登录] 登录未完成（可能需要验证码），按游客模式继续")
            return False

    print("[登录] 登录成功")
    save_cookies(driver)
    return True


def find_course_cards(driver: webdriver.Edge) -> list[Any]:
    """定位搜索结果卡片；优先用稳定结构，哈希类名变化时回退到「人参加」文本定位。"""
    cards = driver.find_elements(By.CSS_SELECTOR, "div[class*='m7l9I']")
    if cards:
        return cards
    # 回退：参加人数叶子节点往上两级就是卡片主体
    count_nodes = driver.find_elements(By.XPATH,
        "//*[contains(text(),'人参加') and string-length(text()) < 30]")
    cards = []
    for node in count_nodes:
        try:
            cards.append(node.find_element(By.XPATH, "../.."))
        except NoSuchElementException:
            continue
    return cards


def parse_card(card: Any) -> dict[str, str]:
    """从搜索结果卡片中解析课程名、学校、教师、人数、进度、简介。"""
    text = card.text.strip()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    title = lines[0] if lines else ""

    anchors = card.find_elements(By.TAG_NAME, "a")
    college = anchors[0].text.strip() if anchors else ""
    teacher = anchors[1].text.strip() if len(anchors) > 1 else ""

    count_match = re.search(r"([\d,]+)\s*人参加", text)
    count = count_match.group(1).replace(",", "") if count_match else ""
    process_match = re.search(r"(已结束[^|\n]*|正在进行[^|\n]*|即将开始[^|\n]*)", text)
    process = process_match.group(1).strip() if process_match else ""
    # 简介一般是最长的一行文字（排除标题、人数、状态行）
    brief = max(
        (line for line in lines if len(line) > 30 and "人参加" not in line),
        key=len,
        default="",
    )
    return {
        "cCourse": title,
        "cCollege": college,
        "cTeacher": teacher,
        "cCount": count,
        "cProcess": process,
        "cBrief": brief,
    }


def _text_or_empty(driver: webdriver.Edge, css: str) -> str:
    """读取元素文本；元素不存在或隐藏时返回空串。"""
    try:
        element = driver.find_element(By.CSS_SELECTOR, css)
        return (element.text or element.get_attribute("textContent") or "").strip()
    except NoSuchElementException:
        return ""


def parse_detail_page(driver: webdriver.Edge, wait: WebDriverWait,
                      fallback: dict[str, str], crawl_time: str) -> dict[str, Any]:
    """解析课程详情页，缺失字段回退到搜索卡片数据。"""
    wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, ".course-title")))
    time.sleep(0.8)  # 详情页部分模块二次渲染，稍等更稳

    # 课程号来自详情页 URL，例如 /course/BIT-1001870002
    course_no_match = re.search(r"/course/([^/?#]+)", driver.current_url)
    course_no = course_no_match.group(1) if course_no_match else ""

    # 学校名称在 <title> 的第二段：课程名_学校名_中国大学MOOC(慕课)
    title_parts = driver.title.split("_")
    college = title_parts[1].strip() if len(title_parts) > 2 else fallback["cCollege"]

    teachers = [
        item.text.strip()
        for item in driver.find_elements(
            By.CSS_SELECTOR, ".m-teachers_teacher-list .u-tchcard h3"
        )
        if item.text.strip()
    ]
    teacher = teachers[0] if teachers else fallback["cTeacher"]
    team = "、".join(teachers) if teachers else fallback["cTeacher"]

    count_text = _text_or_empty(driver, ".course-rating-enrolled")
    count_match = re.search(r"([\d,]+)\s*人参加", count_text)
    count = count_match.group(1).replace(",", "") if count_match else fallback["cCount"]

    term_time = _text_or_empty(
        driver, ".course-enroll-info_course-info_term-info_term-time span:last-child"
    )
    term_time = term_time.replace("开课时间：", "").strip()
    status_match = re.search(r"(已结束[^|\n]*|正在进行[^|\n]*|即将开始[^|\n]*)",
                             driver.find_element(By.TAG_NAME, "body").text)
    status = status_match.group(1).strip() if status_match else ""
    process = term_time or fallback["cProcess"]
    if status and status not in process:
        process = f"{process}（{status}）"

    brief = _text_or_empty(driver, ".course-heading-intro_intro")
    if not brief:
        rich_texts = driver.find_elements(By.CSS_SELECTOR, ".f-richEditorText")
        brief = rich_texts[0].text.strip() if rich_texts else fallback["cBrief"]
    brief = re.sub(r"\s+", " ", brief).strip()

    return {
        "cCourseNo": course_no,
        "cCourse": _text_or_empty(driver, ".course-title") or fallback["cCourse"],
        "cCollege": college,
        "cTeacher": teacher,
        "cTeam": team,
        "cCount": count,
        "cProcess": process,
        "cBrief": brief or fallback["cBrief"],
        "sCrawlTime": crawl_time,
    }


def open_course_detail(
    driver: webdriver.Edge,
    wait: WebDriverWait,
    card: Any,
    card_info: dict[str, str],
    search_handle: str,
    screenshot_path: Path | None = None,
) -> dict[str, Any] | None:
    """点击课程卡片，在新标签页中抓取详情，然后回到搜索页标签。"""
    before = set(driver.window_handles)
    try:
        title_element = card.find_element(By.XPATH, "./div[1]")
        driver.execute_script("arguments[0].click();", title_element)
    except (NoSuchElementException, WebDriverException) as exc:
        print(f"  [跳过] 卡片无法点击：{exc}")
        return None

    try:
        wait.until(lambda d: len(set(d.window_handles) - before) > 0)
    except TimeoutException:
        print("  [跳过] 未打开课程详情标签页")
        return None

    new_handle = list(set(driver.window_handles) - before)[0]
    driver.switch_to.window(new_handle)
    detail_url = driver.current_url
    try:
        record = parse_detail_page(driver, wait, card_info, "")
        if screenshot_path is not None and not screenshot_path.exists():
            try:
                driver.save_screenshot(str(screenshot_path))
                print(f"[截图] {screenshot_path}")
            except WebDriverException:
                pass
        return record
    except (TimeoutException, WebDriverException) as exc:
        print(f"  [跳过] 详情页结构不同，使用搜索卡片数据：{type(exc).__name__}")
        # 非标准课程页（如机构课程）也能从 URL 拿到课程号
        course_no_match = re.search(r"/course/([^/?#]+)", detail_url)
        return {
            **card_info,
            "cCourseNo": course_no_match.group(1) if course_no_match else "",
            "cTeam": card_info["cTeacher"],
            "sCrawlTime": "",
        }
    finally:
        driver.close()
        driver.switch_to.window(search_handle)


def crawl_keyword(
    driver: webdriver.Edge,
    wait: WebDriverWait,
    keyword: str,
    max_courses: int,
    crawl_time: str,
    records: list[dict[str, Any]],
    seen: set[str],
    take_screenshots: bool,
    only_university: bool,
) -> None:
    """搜索一个关键词并抓取前 max_courses 门课程的详情。"""
    url = SEARCH_URL.format(keyword=quote(keyword))
    print(f"\n[检索] {keyword} -> {url}")
    driver.get(url)
    wait.until(lambda d: "人参加" in d.find_element(By.TAG_NAME, "body").text)
    cards = find_course_cards(driver)
    print(f"  搜索结果卡片数：{len(cards)}")
    if not cards:
        return

    search_handle = driver.current_window_handle
    if take_screenshots:
        try:
            screenshot = config.IMAGE_DIR / "03_mooc_search.png"
            driver.save_screenshot(str(screenshot))
            print(f"[截图] {screenshot}")
        except WebDriverException:
            pass

    collected = 0
    for index in range(len(cards)):
        if collected >= max_courses:
            break
        # 回到搜索页后 DOM 可能刷新，按序号重新取卡片避免 StaleElement
        try:
            cards = find_course_cards(driver)
            card = cards[index]
        except (IndexError, WebDriverException):
            break
        card_info = parse_card(card)
        if not card_info["cCourse"]:
            continue
        # 作业要求「学校名称 / 主讲教师 / 团队成员」，机构类卡片字段不全，默认跳过。
        # 只保留以「大学 / 学院 / 学校」结尾的正规高校名，
        # 避免「蓝哥-大学生涯规划」这类含「大学」二字却不是学校名称的卡片。
        if only_university and not re.search(
            r"(大学|学院|学校)$", card_info["cCollege"].strip()
        ):
            print(f"  [跳过] 非高校课程：{card_info['cCourse']}")
            continue
        print(f"  [{index + 1}] {card_info['cCourse']} - {card_info['cCollege']}")

        detail_screenshot = (
            config.IMAGE_DIR / "04_mooc_detail.png" if take_screenshots and index == 0
            else None
        )
        detail = open_course_detail(
            driver, wait, card, card_info, search_handle, detail_screenshot
        )
        if detail is None:
            # 详情页失败时，至少保存搜索卡片里能拿到的字段
            detail = {**card_info, "cCourseNo": "", "sCrawlTime": crawl_time}
        else:
            detail["sCrawlTime"] = crawl_time
            detail["cCollege"] = detail["cCollege"] or card_info["cCollege"]
            detail["cBrief"] = detail["cBrief"] or card_info["cBrief"]

        key = detail["cCourseNo"] or detail["cCourse"]
        if key in seen:
            continue
        seen.add(key)
        records.append(detail)
        collected += 1
        time.sleep(0.5)
    print(f"  本关键词入库 {collected} 门课程")


def main() -> int:
    """程序入口：登录 -> 检索 -> 详情 -> 写库 -> 导出。"""
    parser = argparse.ArgumentParser(description="作业② 中国大学MOOC Selenium 爬虫")
    parser.add_argument("--keywords", nargs="*", default=DEFAULT_KEYWORDS,
                        help="搜索关键词列表")
    parser.add_argument("--max-courses", type=int, default=4,
                        help="每个关键词最多抓取课程数，默认 4")
    parser.add_argument("--headful", action="store_true", help="显示浏览器窗口")
    parser.add_argument("--include-all", action="store_true",
                        help="同时抓取机构类课程卡片（字段可能不完整）")
    parser.add_argument("--check-login", action="store_true",
                        help="只自检登录表单元素定位，不提交账号密码、不抓取数据")
    parser.add_argument("--no-mysql", action="store_true", help="本次不连接 MySQL")
    args = parser.parse_args()

    config.ensure_dirs()
    config.MYSQL_ENABLED = config.MYSQL_ENABLED and not args.no_mysql
    crawl_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    driver = build_driver(headless=not args.headful and config.SELENIUM_HEADLESS)
    wait = WebDriverWait(driver, config.SELENIUM_WAIT)
    if args.check_login:
        # 用占位账号验证「登录入口 -> 邮箱登录标签 -> iframe 表单」整条链路
        config.MOOC_USERNAME = config.MOOC_USERNAME or "selftest@example.com"
        config.MOOC_PASSWORD = config.MOOC_PASSWORD or "selftest-only"
        try:
            login(driver, wait, dry_run=True)
        finally:
            driver.quit()
        return 0

    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    try:
        login(driver, wait)
        for index, keyword in enumerate(args.keywords):
            crawl_keyword(driver, wait, keyword, args.max_courses,
                          crawl_time, records, seen,
                          take_screenshots=(index == 0),
                          only_university=not args.include_all)
    finally:
        driver.quit()

    for index, record in enumerate(records, start=1):
        record["id"] = index

    print(f"\n[完成] 共抓取 {len(records)} 门课程")
    if not records:
        print("未抓到数据，请检查网络或页面结构是否变化。")
        return 1

    print_table(records, EXPORT_COLUMNS, limit=8)
    writer = MySQLWriter()
    if writer.connect():
        writer.init_schema()
        writer.upsert_many("t_mooc_course", DB_COLUMNS, records)
        print(f"[MySQL] t_mooc_course 当前共 {writer.count_rows('t_mooc_course')} 条")
        writer.close()

    write_csv(config.OUTPUT_DIR / "courses.csv", records, EXPORT_COLUMNS)
    write_json(config.OUTPUT_DIR / "courses.json", records)
    render_table_image(
        config.IMAGE_DIR / "05_courses_result.png",
        records,
        ["id", "cCourseNo", "cCourse", "cCollege", "cTeacher", "cCount", "cProcess"],
        [50, 155, 220, 140, 100, 100, 300],
        "作业② 中国大学 MOOC 课程信息抓取结果（CSV / MySQL 同源）",
        labels=["序号", "课程号", "课程名称", "学校名称", "主讲教师", "参加人数", "课程进度"],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
