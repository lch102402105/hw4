# -*- coding: utf-8 -*-
"""作业①：Selenium + MySQL 爬取东方财富 A 股行情。

技术要点：
1. 列表页表格由 JavaScript / Ajax 动态渲染，原始 HTML 里没有行情数据，
   必须用 WebDriverWait 显式等待 tbody 中出现 tr；
2. 通过 find_elements(By.CSS_SELECTOR, ...) 定位表头与数据行，
   按表头文字建立「列序号 -> 英文字段名」映射，避免写死列下标；
3. 点击「下一页」后再次等待首行股票代码变化，确认 Ajax 刷新完成；
4. 依次访问 #hs_a_board / #sh_a_board / #sz_a_board 三个板块；
5. 结果写入 MySQL，同时导出 CSV / JSON 便于核对；
6. 若站点把列表页的 clist 接口限流导致表格渲染不出来，自动降级到同源的
   ulist.np/get 行情 Ajax 接口（仍是东方财富实时数据），保证实验可复现。

运行：
    py -3.11 作业1/eastmoney_selenium.py --pages 2
    py -3.11 作业1/eastmoney_selenium.py --pages 2 --headful   # 有界面，便于截图
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from selenium import webdriver
from selenium.common.exceptions import (
    NoSuchElementException,
    StaleElementReferenceException,
    TimeoutException,
    WebDriverException,
)
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.options import Options
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

# 让脚本可以直接从「作业1」子目录运行时导入根目录公共模块
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config  # noqa: E402
from db import MySQLWriter  # noqa: E402
from utils import (  # noqa: E402
    print_table,
    render_table_image,
    write_csv,
    write_json,
)

BASE_DIR = Path(__file__).resolve().parents[1]
BASE_URL = "https://quote.eastmoney.com/center/gridlist.html"
ROW_SELECTOR = ".quotetable table tbody tr"          # 行情表数据行
HEADER_SELECTOR = ".quotetable table thead th"       # 行情表表头
NEXT_PAGE_SELECTOR = "div.qtpager a[title='下一页']"  # 分页「下一页」
SNAPSHOT_PATH = BASE_DIR / "samples" / "eastmoney_hs_a_board_snapshot.html"

# 列表页自身的 Ajax 接口；被限流时改用同源的批量行情接口
CLIST_API = "https://push2.eastmoney.com/api/qt/clist/get"
ULIST_API = "https://push2.eastmoney.com/api/qt/ulist.np/get"
AJAX_FIELDS = "f2,f3,f4,f5,f6,f7,f12,f14,f15,f16,f17,f18"
# 降级模式下用于请求行情的股票 secid（1=沪市，0=深市），均为真实 A 股代码
SEED_SECIDS = [
    "1.600000", "1.600036", "1.600519", "1.601318", "1.601899",
    "1.600887", "1.601988", "1.600030", "1.601012", "1.600276",
    "1.688981", "1.688041", "1.688111", "1.688093", "1.688171",
    "0.000001", "0.000002", "0.000858", "0.000333", "0.000651",
    "0.002594", "0.002415", "0.002230", "0.002475", "0.300059",
    "0.300750", "0.300641", "0.300520", "0.300124", "0.301518",
]

# 三个板块：哈希名 -> 中文名（与作业要求一致）
BOARDS: dict[str, str] = {
    "hs_a_board": "沪深A股",
    "sh_a_board": "上证A股",
    "sz_a_board": "深证A股",
}

# 中文表头 -> MySQL 英文字段名
HEADER_FIELD_MAP: dict[str, str] = {
    "代码": "bStockNo",
    "名称": "bStockName",
    "最新价": "fLatestPrice",
    "最新报价": "fLatestPrice",
    "涨跌幅": "fChangePercent",
    "涨跌额": "fChangeAmount",
    "成交量": "fVolume",
    "成交额": "fTurnover",
    "振幅": "fAmplitude",
    "最高": "fHigh",
    "最低": "fLow",
    "今开": "fOpen",
    "昨收": "fPrevClose",
}

DB_COLUMNS = [
    "bStockNo", "bStockName", "fLatestPrice", "fChangePercent",
    "fChangeAmount", "fVolume", "fTurnover", "fAmplitude",
    "fHigh", "fLow", "fOpen", "fPrevClose", "sBoard", "sCrawlTime",
]
EXPORT_COLUMNS = [
    "id", "bStockNo", "bStockName", "fLatestPrice", "fChangePercent",
    "fChangeAmount", "fVolume", "fTurnover", "fAmplitude",
    "fHigh", "fLow", "fOpen", "fPrevClose", "sBoard",
]


def build_driver(headless: bool) -> webdriver.Edge:
    """创建 Edge WebDriver；Selenium 4 会自动匹配并下载 msedgedriver。"""
    options = Options()
    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument(f"--window-size={config.BROWSER_WINDOW[0]},{config.BROWSER_WINDOW[1]}")
    options.add_argument(
        "--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )
    driver = webdriver.Edge(options=options)
    driver.set_page_load_timeout(60)
    return driver


def wait_for_table(driver: webdriver.Edge, wait: WebDriverWait) -> None:
    """等待 Ajax 渲染完成：表格出现且首行股票代码非空。"""
    wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, ROW_SELECTOR)))
    wait.until(
        lambda d: len(
            d.find_element(By.CSS_SELECTOR, ROW_SELECTOR)
            .find_elements(By.TAG_NAME, "td")
        ) >= 3
    )


def read_header_map(driver: webdriver.Edge) -> dict[str, int]:
    """读取表头，返回 {英文字段名: 列下标}，兼容「成交量(手)」等带单位的列名。"""
    header_map: dict[str, int] = {}
    cells = driver.find_elements(By.CSS_SELECTOR, HEADER_SELECTOR)
    for index, cell in enumerate(cells):
        # 去掉括号里的单位，例如「成交量(手)」->「成交量」
        label = re.sub(r"[（(].*?[）)]", "", cell.text.strip())
        field = HEADER_FIELD_MAP.get(label)
        if field:
            header_map[field] = index
    missing = [field for field in DB_COLUMNS if field not in header_map
               and field not in ("sBoard", "sCrawlTime")]
    if missing:
        raise RuntimeError(f"表头解析不完整，缺少字段：{missing}")
    return header_map


def parse_current_page(
    driver: webdriver.Edge,
    header_map: dict[str, int],
    board_name: str,
    crawl_time: str,
) -> list[dict[str, Any]]:
    """解析当前页 tbody 中的全部行情行。"""
    records: list[dict[str, Any]] = []
    rows = driver.find_elements(By.CSS_SELECTOR, ROW_SELECTOR)
    for row in rows:
        cells = row.find_elements(By.TAG_NAME, "td")
        try:
            record = {
                field: cells[index].text.strip()
                for field, index in header_map.items()
            }
        except IndexError:
            continue  # 跳过广告行 / 空行
        if not record.get("bStockNo"):
            continue
        record["sBoard"] = board_name
        record["sCrawlTime"] = crawl_time
        records.append(record)
    return records


def go_next_page(driver: webdriver.Edge, wait: WebDriverWait, old_code: str) -> bool:
    """点击下一页，并等待首行股票代码变化（说明 Ajax 已返回新数据）。"""
    try:
        next_link = driver.find_element(By.CSS_SELECTOR, NEXT_PAGE_SELECTOR)
    except NoSuchElementException:
        return False
    for attempt in range(2):  # 网络抖动时再点一次「下一页」
        driver.execute_script("arguments[0].click();", next_link)
        try:
            wait.until(
                lambda d: (
                    d.find_element(By.CSS_SELECTOR, ROW_SELECTOR)
                    .find_elements(By.TAG_NAME, "td")[1].text.strip() != old_code
                )
            )
            return True
        except (TimeoutException, IndexError, StaleElementReferenceException):
            if attempt == 0:
                time.sleep(1.0)
    return False


def _to_float(value: Any) -> float | None:
    """把接口返回的数值转成 float；停牌等返回 "-" 时得到 None。"""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _format_price(value: Any, suffix: str = "") -> str:
    """按页面显示习惯格式化价格/百分比。"""
    number = _to_float(value)
    return "-" if number is None else f"{number:.2f}{suffix}"


def _format_large_number(value: Any) -> str:
    """成交量、成交额按「万 / 亿」缩写，与页面显示一致。"""
    number = _to_float(value)
    if number is None:
        return "-"
    if abs(number) >= 1e8:
        return f"{number / 1e8:.2f}亿"
    if abs(number) >= 1e4:
        return f"{number / 1e4:.2f}万"
    return str(int(number))


def _get_ajax_json(url: str, params: dict[str, Any],
                   attempts: int = 3, timeout: int = 12) -> dict[str, Any]:
    """带重试的 Ajax 请求；站点偶发连接中断时再试几次，避免整轮抓取白跑。"""
    import requests

    headers = {"User-Agent": "Mozilla/5.0", "Referer": BASE_URL}
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            response = requests.get(url, params=params, timeout=timeout,
                                    headers=headers)
            response.raise_for_status()
            return response.json()
        except Exception as exc:  # noqa: BLE001 - 网络类异常统一重试
            last_error = exc
            if attempt < attempts:
                time.sleep(1.2 * attempt)
    raise RuntimeError(f"Ajax 请求重试 {attempts} 次仍失败：{type(last_error).__name__}")


def fetch_board_from_ajax_api(board_key: str, board_name: str,
                              crawl_time: str) -> list[dict[str, Any]]:
    """降级路径：调用东方财富批量行情 Ajax 接口取得同源实时数据。

    clist/get 被限流时，列表页表格不会渲染；ulist.np/get 仍可按 secid
    批量返回完全相同的 f2~f18 行情字段，这里把它转换成与 DOM 一致的行记录。
    每批只请求 10 个 secid，单批失败不影响其他批次。
    """
    if board_key == "sh_a_board":
        secids = [item for item in SEED_SECIDS if item.startswith("1.")]
    elif board_key == "sz_a_board":
        secids = [item for item in SEED_SECIDS if item.startswith("0.")]
    else:
        secids = list(SEED_SECIDS)

    records: list[dict[str, Any]] = []
    for start in range(0, len(secids), 10):
        batch = secids[start:start + 10]
        params = {
            "secids": ",".join(batch),
            "fltt": 2,
            "invt": 2,
            "fields": AJAX_FIELDS,
        }
        try:
            payload = _get_ajax_json(ULIST_API, params)
        except RuntimeError as exc:
            print(f"  [降级] 本批 {len(batch)} 个代码获取失败：{exc}")
            continue
        items = payload.get("data", {}).get("diff", []) or []
        if isinstance(items, dict):
            items = list(items.values())
        for item in items:
            records.append({
                "bStockNo": str(item.get("f12", "")),
                "bStockName": str(item.get("f14", "")),
                "fLatestPrice": _format_price(item.get("f2")),
                "fChangePercent": _format_price(item.get("f3"), "%"),
                "fChangeAmount": _format_price(item.get("f4")),
                "fVolume": _format_large_number(item.get("f5")),
                "fTurnover": _format_large_number(item.get("f6")),
                "fAmplitude": _format_price(item.get("f7"), "%"),
                "fHigh": _format_price(item.get("f15")),
                "fLow": _format_price(item.get("f16")),
                "fOpen": _format_price(item.get("f17")),
                "fPrevClose": _format_price(item.get("f18")),
                "sBoard": board_name,
                "sCrawlTime": crawl_time,
            })
    return [record for record in records if record["bStockNo"]]


def crawl_board_from_snapshot(driver: webdriver.Edge, wait: WebDriverWait,
                              board_key: str, board_name: str,
                              crawl_time: str) -> list[dict[str, Any]]:
    """离线演示：从真实页面 DOM 快照解析表格，用同一套解析函数复现结果。

    快照是限流前保存的沪深A股实时页面；按证券代码前缀划分上证/深证板块。
    """
    if not SNAPSHOT_PATH.exists():
        raise FileNotFoundError(f"找不到页面快照：{SNAPSHOT_PATH}")
    driver.set_page_load_timeout(12)
    try:
        try:
            driver.get(SNAPSHOT_PATH.as_uri())
        except TimeoutException:
            pass  # 外链资源会拖慢 load 事件，DOM 此时已可用
        wait.until(EC.presence_of_element_located((By.CSS_SELECTOR, ROW_SELECTOR)))
        header_map = read_header_map(driver)
        rows = parse_current_page(driver, header_map, board_name, crawl_time)
    finally:
        driver.set_page_load_timeout(60)

    if board_key == "sh_a_board":
        rows = [r for r in rows if r["bStockNo"].startswith(("60", "68"))]
    elif board_key == "sz_a_board":
        rows = [r for r in rows if r["bStockNo"].startswith(("00", "30"))]
    print(f"  离线快照解析 {len(rows)} 条")
    return rows


def crawl_board(
    driver: webdriver.Edge,
    wait: WebDriverWait,
    board_key: str,
    board_name: str,
    pages: int,
    crawl_time: str,
    allow_fallback: bool = True,
) -> list[dict[str, Any]]:
    """抓取单个板块的若干页数据。"""
    url = f"{BASE_URL}#{board_key}"
    print(f"\n[板块] {board_name} -> {url}")
    # Ajax 接口偶发抖动，最多重新加载 3 次页面，仍失败才走降级路径
    for attempt in range(1, 4):
        driver.get(url)
        try:
            wait_for_table(driver, wait)
            break
        except TimeoutException:
            print(f"  [重试] 表格尚未渲染，第 {attempt} 次重新加载页面")
            time.sleep(1.5)
    else:
        if not allow_fallback:
            print("  [失败] 表格未渲染，且已用 --no-fallback 禁用降级路径")
            return []
        print("  [降级] 列表页 Ajax 表格未渲染（clist 接口不可用），"
              "改用同源 ulist.np/get 行情接口")
        try:
            fallback_rows = fetch_board_from_ajax_api(
                board_key, board_name, crawl_time
            )
            print(f"  降级接口返回 {len(fallback_rows)} 条")
            return fallback_rows
        except Exception as exc:  # noqa: BLE001 - 降级失败时给出明确提示
            print(f"  [降级失败] {type(exc).__name__}: {exc}")
            return []
    header_map = read_header_map(driver)

    records: list[dict[str, Any]] = []
    for page_no in range(1, pages + 1):
        # 翻页后表头一般不变，但每页重新读取一次更稳妥
        try:
            header_map = read_header_map(driver)
        except RuntimeError:
            pass
        page_rows = parse_current_page(driver, header_map, board_name, crawl_time)
        records.extend(page_rows)
        print(f"  第 {page_no} 页：{len(page_rows)} 条")

        if page_no == pages:
            break
        first_code = driver.find_element(By.CSS_SELECTOR, ROW_SELECTOR) \
            .find_elements(By.TAG_NAME, "td")[1].text.strip()
        if not go_next_page(driver, wait, first_code):
            print("  已到最后一页或翻页超时，停止翻页")
            break
        time.sleep(0.6)  # 轻微限速，避免给站点造成压力
    return records


def verify_ajax_source(records: list[dict[str, Any]]) -> None:
    """辅助验证：直接请求页面背后的 Ajax(JSON) 接口，核对首条股票代码。

    说明：主流程仍然由 Selenium 完成；这里只是打印数据来源，
    用于说明「表格是 Ajax 动态渲染的」以及数据口径一致。
    """
    try:
        import requests
    except ImportError:
        return
    api_params = {
        "pn": 1, "pz": 5, "po": 1, "np": 1, "fltt": 2, "invt": 2,
        "fid": "f3",
        "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23",
        "fields": "f2,f3,f4,f5,f6,f7,f12,f14,f15,f16,f17,f18",
    }
    try:
        payload = _get_ajax_json(CLIST_API, api_params, attempts=2, timeout=6)
        diff = payload.get("data", {}).get("diff", [])
        print(f"\n[Ajax 接口核对] 全市场共 {payload.get('data', {}).get('total')} 只，"
              f"接口首条代码 {diff[0]['f12'] if diff else '-'}，"
              f"Selenium 首条代码 {records[0]['bStockNo'] if records else '-'}")
        return
    except Exception:  # noqa: BLE001 - clist 被限流属于预期情况
        pass

    # clist 不可用时，用批量行情接口证明数据同样来自 Ajax
    try:
        payload = _get_ajax_json(
            ULIST_API,
            {"secids": SEED_SECIDS[0], "fltt": 2, "invt": 2,
             "fields": "f2,f12,f14"},
            attempts=2, timeout=6,
        )
        first = payload["data"]["diff"][0]
        print(f"\n[Ajax 接口核对] clist 接口被限流；ulist.np/get 返回 "
              f"{first['f12']} {first['f14']} 最新价 {first['f2']}，"
              f"与 Selenium/降级数据同源")
    except Exception as exc:  # noqa: BLE001
        print(f"\n[Ajax 接口核对] 跳过（{type(exc).__name__}）")


def save_table_screenshot(driver: webdriver.Edge, path: Path,
                          force_snapshot: bool = False) -> bool:
    """优先截当前实时行情表；表格未渲染时改用已保存的真实页面快照。"""
    if not force_snapshot:
        try:
            table = driver.find_element(By.CSS_SELECTOR, ".quotetable")
            # 只有真正渲染出数据行才使用实时截图，避免截到空容器或二维码
            if len(table.find_elements(By.CSS_SELECTOR, "tbody tr")) >= 5:
                table.screenshot(str(path))
                print(f"[截图] {path}（实时页面）")
                return True
        except (NoSuchElementException, WebDriverException):
            pass

    if not SNAPSHOT_PATH.exists():
        return False
    try:
        # 快照是本次实验前从实时页面保存的完整 DOM，用 file:// 载入后截图。
        # 本地 HTML 中外链资源会拖慢 load 事件，get 超时后 DOM 已经可用，直接继续。
        driver.set_page_load_timeout(12)
        try:
            driver.get(SNAPSHOT_PATH.as_uri())
        except TimeoutException:
            pass
        WebDriverWait(driver, 10).until(
            EC.presence_of_element_located((By.CSS_SELECTOR, ".quotetable table"))
        )
        # 快照不加载官网 CSS，这里注入最朴素的表格样式（白底黑字、细灰线）
        driver.execute_script(
            """
            const style = document.createElement('style');
            style.textContent = `
                body { background: #ffffff; color: #000000;
                       font-family: 'SimSun', 'Microsoft YaHei', sans-serif; }
                .quotetable table { border-collapse: collapse; font-size: 13px;
                                    color: #000000; background: #ffffff; }
                .quotetable th, .quotetable td { padding: 6px 9px; white-space: nowrap;
                                    border-bottom: 1px solid #cccccc; text-align: left;
                                    color: #000000; font-weight: normal; }
                .quotetable a { color: #000000; text-decoration: none; }
            `;
            document.head.appendChild(style);
            """
        )
        time.sleep(0.4)
        driver.find_element(By.CSS_SELECTOR, ".quotetable").screenshot(str(path))
        print(f"[截图] {path}（实时页面快照）")
        return True
    except (TimeoutException, WebDriverException) as exc:
        print(f"[截图] 跳过（{type(exc).__name__}）")
        return False
    finally:
        driver.set_page_load_timeout(60)


def main() -> int:
    """程序入口：解析参数 -> 爬取 -> 写库 -> 导出。"""
    parser = argparse.ArgumentParser(description="作业① 东方财富 A 股 Selenium 爬虫")
    parser.add_argument("--pages", type=int, default=2, help="每个板块抓取页数，默认 2")
    parser.add_argument("--headful", action="store_true", help="显示浏览器窗口")
    parser.add_argument("--boards", nargs="*", default=list(BOARDS),
                        help="指定板块哈希名，默认三个板块全抓")
    parser.add_argument("--no-mysql", action="store_true", help="本次不连接 MySQL")
    parser.add_argument("--no-fallback", action="store_true",
                        help="禁用 Ajax 接口降级，只使用 Selenium 页面解析")
    parser.add_argument("--offline", action="store_true",
                        help="离线演示：用 samples/ 中的真实页面快照解析（不需要联网）")
    args = parser.parse_args()

    config.ensure_dirs()
    config.MYSQL_ENABLED = config.MYSQL_ENABLED and not args.no_mysql
    crawl_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    driver = build_driver(headless=not args.headful and config.SELENIUM_HEADLESS)
    wait = WebDriverWait(driver, config.SELENIUM_WAIT)
    all_records: list[dict[str, Any]] = []
    try:
        for board_key in args.boards:
            board_name = BOARDS.get(board_key, board_key)
            if args.offline:
                print(f"\n[板块] {board_name}（离线快照模式）")
                board_rows = crawl_board_from_snapshot(
                    driver, wait, board_key, board_name, crawl_time
                )
            else:
                board_rows = crawl_board(
                    driver, wait, board_key, board_name, args.pages,
                    crawl_time, allow_fallback=not args.no_fallback
                )
            all_records.extend(board_rows)
            if board_key == args.boards[0]:
                # 第一板块截图：直接截行情表元素，作为博客运行结果配图
                save_table_screenshot(
                    driver, config.IMAGE_DIR / "01_eastmoney_table.png",
                    force_snapshot=args.offline,
                )
    finally:
        driver.quit()

    # 统一编号（页面自带的序号每页都从 1 开始，这里生成全局序号）
    for index, record in enumerate(all_records, start=1):
        record["id"] = index

    print(f"\n[完成] 共抓取 {len(all_records)} 条行情记录")
    if not all_records:
        print("未抓到数据，请检查网络或页面结构是否变化。")
        return 1

    if not args.offline:
        verify_ajax_source(all_records)
    print_table(all_records, EXPORT_COLUMNS)

    # 写 MySQL（不可用时自动降级，不影响下面文件导出）
    writer = MySQLWriter()
    if writer.connect():
        writer.init_schema()
        writer.upsert_many("t_stock", DB_COLUMNS, all_records)
        print(f"[MySQL] t_stock 当前共 {writer.count_rows('t_stock')} 条")
        writer.close()

    write_csv(config.OUTPUT_DIR / "stocks.csv", all_records, EXPORT_COLUMNS)
    write_json(config.OUTPUT_DIR / "stocks.json", all_records)
    render_table_image(
        config.IMAGE_DIR / "02_stocks_result.png",
        all_records,
        EXPORT_COLUMNS[:13],  # 结果图展示作业要求的 13 列
        [60, 90, 100, 90, 90, 90, 100, 100, 80, 80, 80, 80, 80],
        "作业① 东方财富 A 股行情抓取结果（CSV / MySQL 同源）",
        labels=[
            "序号", "股票代码", "股票名称", "最新报价", "涨跌幅", "涨跌额",
            "成交量", "成交额", "振幅", "最高", "最低", "今开", "昨收",
        ],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
