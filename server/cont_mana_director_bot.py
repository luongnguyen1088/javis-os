"""Private, mobile-first Cont Mana director reports and notifications."""
import asyncio
import json
import logging
import math
import os
import re
from functools import lru_cache
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from zoneinfo import ZoneInfo

import httpx
import config

LOG = logging.getLogger(__name__)
LOCK = Lock()
SWITCHES = {"morning_briefing": True, "weekly_summary": True,
            "large_tx_alert": True, "anomaly_alert": True}
SWITCH_LABELS = {"morning_briefing": "Điểm tin buổi sáng", "weekly_summary": "Tổng kết tuần",
                 "large_tx_alert": "Giao dịch lớn", "anomaly_alert": "Cảnh báo bất thường"}
THRESHOLDS = {"morning_time": "08:00", "large_tx_min_amount": 30_000_000,
              "overdue_days": 15, "expiring_days": 7, "idle_days": 30,
              "negative_shipping_margin": 0}
REPORTS = {"briefing": "get_executive_briefing", "cashflow": "get_cashflow_summary",
           "debts": "get_overdue_debts", "stock": "get_container_stock",
           "shipping": "get_shipping_audit", "expiring": "get_expiring_contracts",
           "kpi": "get_sales_kpi_summary", "top_debts": "get_overdue_debts",
           "loss_shipping": "get_shipping_audit", "idle_stock": "get_container_stock"}
MENU = [("💰 Tiền về hôm nay", "cashflow"), ("⚠️ Nợ quá hạn", "debts"),
        ("📦 Kho cont", "stock"), ("🚚 Cước xe", "shipping"),
        ("📄 HĐ sắp hết hạn", "expiring"), ("📊 Tổng quan tháng", "kpi")]
DRILL = [("Top 10 nợ quá hạn", "top_debts"), ("Đơn lỗ cước", "loss_shipping"),
         ("Cont trống >30 ngày", "idle_stock"), ("⚙️ Bật/tắt thông báo", "settings")]
OWNER_MENU_COMMANDS = [
    {"command": "menu", "description": "Bảng 6 nút báo cáo Container Á Châu"},
    {"command": "briefing", "description": "Điểm tin điều hành tổng hợp"},
    {"command": "cashflow", "description": "Tiền về & dòng tiền hôm nay"},
    {"command": "debts", "description": "Công nợ quá hạn"},
    {"command": "stock", "description": "Tồn kho & tỷ lệ lấp đầy container"},
    {"command": "shipping", "description": "Cước xe & đơn lỗ cước"},
    {"command": "expiring", "description": "Hợp đồng sắp hết hạn"},
    {"command": "kpi", "description": "Báo giá & KPI kinh doanh tháng"},
    {"command": "settings", "description": "Bật/tắt thông báo sáng & giao dịch lớn"},
    {"command": "cm", "description": "Hỏi AI Container Á Châu (/cm <câu hỏi>)"},
]
COMMANDS = [
    {"command": "start", "description": "Mở trợ lý Ban Giám đốc Container Á Châu"},
    *[c for c in OWNER_MENU_COMMANDS if c["command"] != "cm"],
    {"command": "reset", "description": "Bắt đầu cuộc trò chuyện mới"},
]


SHARED_OWNER_COMMANDS = {"menu", "briefing", "cashflow", "debts", "stock", "shipping", "expiring", "kpi", "settings"}
SHARED_DIRECTOR_COMMANDS = SHARED_OWNER_COMMANDS | {"start"}


def bot_token() -> str:
    token = os.getenv("CONT_MANA_DIRECTOR_TELEGRAM_BOT_TOKEN", "").strip()
    if token:
        return token
    t = config.read_settings().get("telegram") or {}
    return (t.get("token") or "").strip() if bool(t.get("enabled")) else ""


def mcp_configured() -> bool:
    return bool(os.getenv("CONT_MANA_MCP_URL", "").strip() and os.getenv("CONT_MANA_MCP_TOKEN", "").strip())


@lru_cache(maxsize=1)
def system_prompt() -> str:
    try:
        return (Path(__file__).resolve().parent.parent / "docs" / "CONT_MANA_DIRECTOR_SYSTEM_PROMPT.md").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return "Bạn là trợ lý Ban Giám đốc Container Á Châu. Chỉ dùng dữ liệu từ cont-mana-exec; không suy đoán số liệu. Trả lời ngắn gọn bằng tiếng Việt, nêu rủi ro và việc cần làm."


def enabled(bot):
    return bool(bot and bot.get("id") == os.getenv("CONT_MANA_DIRECTOR_BOT_ID")
                and bot.get("allowed_mcp_ids") == ["cont-mana-exec"])


def whitelist():
    return {x.strip() for x in os.getenv("CONT_MANA_DIRECTOR_TELEGRAM_USER_IDS", "").split(",")
            if x.strip().isdigit()}


def mcp_connection():
    """Pinned server configuration, shared by reports and scoped engine discovery."""
    url = os.environ["CONT_MANA_MCP_URL"].strip()
    token = os.environ["CONT_MANA_MCP_TOKEN"].strip()
    if not url or not token:
        raise ValueError("Cont Mana MCP URL and token are required")
    return {"id": "cont-mana-exec", "namespace": "cont_mana_exec", "connector_id": "custom",
            "label": "Container Á Châu (Cont Mana)", "transport": "http", "url": url,
            "headers": {"Authorization": "Bearer " + token}, "perm": "full"}


def _path():
    return Path(config.STATE_DIR) / "cont_mana_director_preferences.json"


def _load():
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}


def preferences(user_id, toggle=None, reset=False):
    uid = str(user_id)
    if uid not in whitelist():
        raise PermissionError("Director is not whitelisted")
    with LOCK:
        data = _load()
        prefs = {**SWITCHES, **THRESHOLDS, **data.get(uid, {})}
        if reset:
            prefs = {**SWITCHES, **THRESHOLDS}
        if toggle in SWITCHES:
            prefs[toggle] = not prefs[toggle]
        if uid not in data or toggle in SWITCHES or reset:
            data[uid] = prefs
            path = _path()
            path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
                json.dump(data, f, ensure_ascii=False)
                temp = Path(f.name)
            temp.replace(path)
        return prefs


def keyboard(items):
    return {"inline_keyboard": [[{"text": label, "callback_data": "cm:" + cmd}]
                                for label, cmd in items]}


def vnd(value):
    return format(value, ",.0f").replace(",", ".") + "đ"


def format_mobile(data, title="📊 Báo cáo điều hành"):
    lines = [title]
    def visit(value, key=""):
        label = str(key).replace("_", " ").replace("|", " ")
        if isinstance(value, dict):
            for k, v in value.items():
                visit(v, k)
        elif isinstance(value, list):
            for item in value:
                visit(item, key)
        else:
            words = set(re.sub(r"([a-z])([A-Z])", r"\1_\2", str(key)).lower().split("_"))
            excluded = {"count", "qty", "days", "units", "contracts", "trips", "rate",
                        "percent", "occupancy", "remaining", "limit"}
            monetary = {"amount", "income", "expense", "net", "revenue", "cost", "debt",
                        "overdue", "cash", "balance", "margin", "profit", "vnd", "price",
                        "rent", "paid", "unpaid", "receivable", "payable", "bonus"}
            money = bool(words & monetary) and not words & excluded
            text = vnd(value) if money and isinstance(value, (int, float)) else str(value)
            # Plain text only: never render remote Markdown tables.
            for line in text.replace("|", " · ").splitlines():
                lines.append("• " + (label + ": " if label else "") + line)
    visit(data)
    return "\n".join(lines)[:3900]


async def fetch_report(command, prefs):
    import mcp_client
    today = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh"))
    today_vn, month_start_vn = today.strftime("%Y-%m-%d"), today.strftime("%Y-%m-01")
    if command == "briefing":
        args = {"date": today_vn}
    elif command == "cashflow":
        args = {"from_date": today_vn, "to_date": today_vn}
    elif command in ("debts", "top_debts"):
        args = {"min_overdue_days": prefs["overdue_days"], "limit": 10 if command == "top_debts" else 20}
    elif command == "expiring":
        args = {"within_days": prefs["expiring_days"]}
    elif command in ("stock", "idle_stock"):
        args = {"idle_over_days": prefs["idle_days"]}
    else:
        args = {"from_date": month_start_vn, "to_date": today_vn}
    result = await asyncio.wait_for(mcp_client.pool.call_tool(
        mcp_client._conn_spec(mcp_connection()), REPORTS[command], args), timeout=25)
    if isinstance(result, str):
        if result.startswith("ERROR:"):
            LOG.error("Cont Mana report %s failed: %s", command, result[:300])
            raise RuntimeError("Cont Mana report failed")
        try:
            result = json.loads(result)
        except ValueError:
            return result
    if isinstance(result, dict) and command == "loss_shipping":
        trips = result.get("trips", result.get("negative_margin_trips", []))
        losses = [trip for trip in trips if isinstance(trip, dict)
                  and isinstance(trip.get("profit", trip.get("margin")), (int, float))
                  and trip.get("profit", trip.get("margin")) < 0]
        result = {k: v for k, v in result.items() if not isinstance(v, list)}
        result["negative_margin_trips"] = losses
    elif isinstance(result, dict) and command == "idle_stock":
        result = {k: v for k, v in result.items()
                  if k in ("idle_units", "idle_count", "idle_over_days", "coverage_limitations")}
    return result


async def handle(user_id, command):
    try:
        command = command.removeprefix("cm:").lstrip("/").split("@", 1)[0]
        prefs = preferences(user_id, toggle=command.removeprefix("toggle:") if command.startswith("toggle:") else None)
    except PermissionError:
        return {"text": "⛔ Bạn không có quyền truy cập.", "reply_markup": keyboard([])}
    if command == "reset":
        return None  # The chat command handler clears conversation history.
    if command == "settings" or command.startswith("toggle:"):
        return {"text": "⚙️ Thông báo cá nhân • 08:00 Thứ Hai–Thứ Bảy",
                "reply_markup": keyboard([(("✅ " if prefs[k] else "🔕 ") + SWITCH_LABELS[k], "toggle:" + k) for k in SWITCHES])}
    if command in ("start", "menu"):
        return {"text": "🏢 Container Á Châu • Ban Giám đốc", "reply_markup": keyboard(MENU)}
    if command not in REPORTS:
        return None
    try:
        data = await fetch_report(command, prefs)
        text = format_mobile(data)
    except Exception:
        LOG.exception("Cont Mana report unavailable")
        text = "⚠️ Chưa lấy được dữ liệu Cont Mana. Anh/chị vui lòng thử lại."
    return {"text": text, "reply_markup": keyboard(DRILL)}


async def send(user_id, text, reply_markup=None):
    if str(user_id) not in whitelist():
        return
    token = bot_token()
    if not token:
        raise RuntimeError("Telegram bot token not configured")
    async with httpx.AsyncClient(timeout=8) as client:
        response = await client.post(f"https://api.telegram.org/bot{token}/sendMessage", json={
            "chat_id": str(user_id), "text": text, "reply_markup": reply_markup or keyboard(DRILL)})
        response.raise_for_status()
        if not response.json().get("ok"):
            raise RuntimeError("Telegram rejected notification")


async def large_transaction(data):
    if not whitelist() or not bot_token():
        return
    amount = data.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount):
        return
    for uid in whitelist():
        try:
            prefs = preferences(uid)
            if prefs["large_tx_alert"] and abs(amount) >= prefs["large_tx_min_amount"]:
                await send(uid, format_mobile({"type": data.get("type"), "amount": amount,
                           "description": data.get("description", "")}, "🔔 Giao dịch lớn"))
        except Exception:
            LOG.exception("Director transaction alert failed")


async def briefing_tick(now=None):
    if not whitelist() or not bot_token() or not mcp_configured():
        return
    now = now or datetime.now(ZoneInfo("Asia/Ho_Chi_Minh"))
    now = now.astimezone(ZoneInfo("Asia/Ho_Chi_Minh"))
    if now.weekday() == 6 or now.strftime("%H:%M") < "08:00":
        return
    for uid in whitelist():
        try:
            prefs = preferences(uid)
            if not prefs["morning_briefing"]:
                continue
            root = Path(config.STATE_DIR) / "cont_mana_director_dedup"
            root.mkdir(parents=True, exist_ok=True)
            claim = root / f"{now.date()}-{uid}.sent"
            # Claim before network I/O: at-most-once even after a crash/restart.
            try:
                with claim.open("x", encoding="utf-8") as f:
                    f.write(now.isoformat())
            except FileExistsError:
                continue
            report = await fetch_report("briefing", prefs)
            await send(uid, format_mobile(report, "🌅 Điểm tin điều hành 08:00"))
        except Exception:
            LOG.exception("Director morning briefing failed")


async def scheduler():
    while True:
        await briefing_tick()
        await asyncio.sleep(30)
