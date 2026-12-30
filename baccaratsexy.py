import json
import logging
import os
import re
import threading
import time
from urllib.parse import unquote

import requests
import urllib3
from flask import Blueprint, Flask, Response
from flask_cors import CORS

# ==================================================
# CONFIG
# ==================================================

USERNAME = os.getenv("BCR_USERNAME", "HuyDaiXuBaccarat")
PASSWORD = os.getenv("BCR_PASSWORD", "GiaHuy2011@")

BASE = os.getenv("BCR_BASE_URL", "https://aibcr.me")
GAME_CODE = os.getenv("BCR_GAME_CODE", "ae")

LOGIN_URL = f"{BASE}/login"
LOBBY_URL = f"{BASE}/ae/lobby"
GET_RESULT_URL = f"{BASE}/baccarat/getnewresult"

UPDATE_INTERVAL = int(os.getenv("BCR_UPDATE_INTERVAL", "2"))
VERIFY_SSL = os.getenv("BCR_VERIFY_SSL", "false").lower() in ("1", "true", "yes")

if not VERIFY_SSL:
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ==================================================
# LOGGING
# ==================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)

# ==================================================
# BLUEPRINT & SESSION
# ==================================================

bp = Blueprint("baccaratsexy", __name__)

session = requests.Session()
session.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
})
session.verify = VERIFY_SSL

# ==================================================
# GLOBAL DATA
# ==================================================

baccarat_data = []
last_update = None

# Dữ liệu gốc từ API (phục vụ /baccarat/api/sexy/debug)
last_raw_items = []

# Field chứa số phiên/session. Có thể ép bằng biến môi trường BCR_PHIEN_FIELD
PHIEN_FIELD = os.getenv("BCR_PHIEN_FIELD", "").strip()

authenticated = False
updating = False

data_lock = threading.RLock()
session_lock = threading.RLock()

_started = False
_start_lock = threading.Lock()


def json_response(data, status=200):
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return Response(payload, status=status, mimetype="application/json; charset=utf-8")


# ==================================================
# PHIEN (SESSION / ROUND) EXTRACTION
# ==================================================

PHIEN_KEY_HINTS = (
    "phien",
    "session",
    "round",
    "shoe",
    "period",
    "batch",
    "history",
    "gameid",
    "gameno",
    "van",
    "tran",
)

# Key không bao giờ là số phiên
PHIEN_SKIP_KEYS = {
    "table",
    "tablename",
    "tableid",
    "gamecode",
    "result",
    "goodroad",
    "cards",
    "card",
    "createdat",
    "updatedat",
    "createdby",
    "updatedby",
    "id",
}


def _norm_key(key):
    return re.sub(r"[^a-z0-9]", "", str(key).lower())


def _scalar_phien(value):
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value) if float(value).is_integer() else value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        return int(text) if text.isdigit() else text
    return None


def _find_phien_field(obj, depth=3):
    """Tìm field chứa số phiên/session trong dict (kể cả lồng nhau)."""
    if not isinstance(obj, dict) or depth < 0:
        return None

    # 1) Ưu tiên key khớp ở cấp hiện tại
    for key, value in obj.items():
        nk = _norm_key(key)
        if nk in PHIEN_SKIP_KEYS:
            continue
        if any(hint in nk for hint in PHIEN_KEY_HINTS):
            scalar = _scalar_phien(value)
            if scalar is not None:
                return scalar

    # 2) Tìm sâu hơn trong dict / list lồng nhau
    for key, value in obj.items():
        nk = _norm_key(key)
        if nk in PHIEN_SKIP_KEYS:
            continue
        if isinstance(value, dict):
            found = _find_phien_field(value, depth - 1)
            if found is not None:
                return found
        elif isinstance(value, list):
            for entry in value[:3]:
                if isinstance(entry, dict):
                    found = _find_phien_field(entry, depth - 1)
                    if found is not None:
                        return found

    return None


def extract_phien(item, response=None):
    """
    Lấy số phiên thật của bàn từ dữ liệu API.

    KHÔNG fallback về len(result) nữa (số kết quả không phải số phiên).
    Trả về None nếu API không trả field phiên nào.
    """
    if not isinstance(item, dict):
        return None

    if PHIEN_FIELD:
        value = _scalar_phien(item.get(PHIEN_FIELD))
        if value is not None:
            return value

    value = _find_phien_field(item)
    if value is not None:
        return value

    if isinstance(response, dict):
        value = _find_phien_field(response, depth=1)
        if value is not None:
            return value

    return None


_logged_item_keys = None


def _log_item_keys_once(raw_items):
    """Log danh sách key của item API một lần (khi có thay đổi) để dễ kiểm tra."""
    global _logged_item_keys
    if not raw_items or not isinstance(raw_items[0], dict):
        return
    keys = sorted(raw_items[0].keys())
    if keys != _logged_item_keys:
        _logged_item_keys = keys
        logger.info(f"[BCR-SEXY][FETCH] API item keys: {keys}")


# ==================================================
# CSRF TOKEN
# ==================================================

def get_csrf_token(html):
    patterns = [
        r'<input[^>]*name=["\']_token["\'][^>]*value=["\']([^"\']+)',
        r'<input[^>]*value=["\']([^"\']+)["\'][^>]*name=["\']_token["\']',
        r'<meta[^>]*name=["\']csrf-token["\'][^>]*content=["\']([^"\']+)',
    ]

    for pattern in patterns:
        match = re.search(pattern, html, re.I)
        if match:
            return match.group(1)

    return None


# ==================================================
# LOGIN (khớp luồng Node.js đang chạy tốt)
# ==================================================

def login():
    global authenticated

    with session_lock:
        try:
            authenticated = False
            logger.info(f"[BCR-SEXY][LOGIN] Getting login page for {USERNAME}...")

            response = session.get(LOGIN_URL, timeout=30)
            token = get_csrf_token(response.text)
            if not token:
                logger.error("[BCR-SEXY][LOGIN] CSRF token not found")
                return False

            logger.info("[BCR-SEXY][LOGIN] CSRF token obtained")

            form_data = {
                "username": USERNAME,
                "password": PASSWORD,
                "_token": token,
                "action": "Login",
            }

            # Không gửi X-Requested-With khi POST /login để khớp đúng luồng Node.js
            headers = {
                "Referer": LOGIN_URL,
                "Origin": BASE,
                "Content-Type": "application/x-www-form-urlencoded",
            }

            logger.info("[BCR-SEXY][LOGIN] Sending login request...")
            response = session.post(
                LOGIN_URL,
                data=form_data,
                headers=headers,
                timeout=30,
                allow_redirects=True,
            )

            logger.info(f"[BCR-SEXY][LOGIN] HTTP Status: {response.status_code}")
            logger.info(f"[BCR-SEXY][LOGIN] Final URL: {response.url}")
            logger.info(f"[BCR-SEXY][LOGIN] Cookie names: {list(session.cookies.keys())}")

            if response.status_code in (200, 302):
                authenticated = True
                logger.info("[BCR-SEXY][LOGIN] Login request succeeded")
                return True

            logger.error(f"[BCR-SEXY][LOGIN] Failed, status: {response.status_code}")
            return False

        except requests.RequestException as error:
            logger.error(f"[BCR-SEXY][LOGIN] Request error: {error}")
            return False


# ==================================================
# LOBBY (cần để set session trước khi gọi getnewresult)
# ==================================================

def go_to_lobby():
    try:
        with session_lock:
            logger.info("[BCR-SEXY][LOBBY] Opening lobby...")
            response = session.get(LOBBY_URL, timeout=30, allow_redirects=True)
            logger.info(
                f"[BCR-SEXY][LOBBY] HTTP {response.status_code} | URL: {response.url}"
            )
            return response.status_code == 200
    except requests.RequestException as error:
        logger.error(f"[BCR-SEXY][LOBBY] Error: {error}")
        return False


# ==================================================
# FETCH BACCARAT
# ==================================================

def fetch_baccarat_data():
    global baccarat_data, last_update, authenticated, last_raw_items

    try:
        with session_lock:
            xsrf_token = session.cookies.get("XSRF-TOKEN", "")
            if xsrf_token:
                xsrf_token = unquote(xsrf_token)

            headers = {
                "Referer": LOBBY_URL,
                "Origin": BASE,
                "X-Requested-With": "XMLHttpRequest",
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            }
            if xsrf_token:
                headers["X-XSRF-TOKEN"] = xsrf_token

            response = session.post(
                GET_RESULT_URL,
                data={"gameCode": GAME_CODE},
                headers=headers,
                timeout=30,
            )

        if response.status_code in (401, 403, 419) or "/login" in response.url.lower():
            logger.warning(
                f"[BCR-SEXY][FETCH] Session expired (HTTP {response.status_code}), will re-login"
            )
            authenticated = False
            return []

        response.raise_for_status()

        try:
            result = response.json()
        except ValueError:
            logger.warning(
                f"[BCR-SEXY][FETCH] Response is not JSON (status {response.status_code}), will re-login"
            )
            authenticated = False
            return []

        if result.get("code") == 200 and isinstance(result.get("data"), list):
            new_data = []
            for item in result["data"]:
                res_str = item.get("result") or ""
                phien_val = extract_phien(item, result)
                new_data.append({
                    "table": item.get("table_name"),
                    "table_id": item.get("table_id"),
                    "phien": phien_val,
                    "result": res_str,
                    "goodRoad": item.get("goodRoad", ""),
                    "cards": item.get("cards", ""),
                    "game_code": item.get("game_code"),
                })

            _log_item_keys_once(result["data"])

            with data_lock:
                baccarat_data = new_data
                last_raw_items = result["data"]
                last_update = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

            logger.info(f"[BCR-SEXY][FETCH] Updated {len(new_data)} Baccarat Sexy tables")
            return new_data

        logger.warning(f"[BCR-SEXY][FETCH] Unexpected API response: {result}")
        return []

    except requests.RequestException as error:
        logger.error(f"[BCR-SEXY][FETCH] Error: {error}")
        return []


# ==================================================
# BACKGROUND UPDATE
# ==================================================

def auto_update():
    global authenticated, updating

    logger.info("[BCR-SEXY][AUTO] Background updater started")

    while updating:
        try:
            if not authenticated:
                if not login():
                    time.sleep(5)
                    continue
                go_to_lobby()

            data = fetch_baccarat_data()
            if not data:
                logger.warning("[BCR-SEXY][AUTO] No Baccarat Sexy data received")

            time.sleep(UPDATE_INTERVAL)

        except Exception as error:
            logger.exception(f"[BCR-SEXY][AUTO] Unexpected error: {error}")
            time.sleep(5)


def start_background():
    global _started, updating
    with _start_lock:
        if _started:
            return
        _started = True
        updating = True
        threading.Thread(target=auto_update, daemon=True).start()


# ==================================================
# API ROUTES
# ==================================================

@bp.route("/baccarat/api/sexy", methods=["GET"])
def get_all_baccarat():
    """Trả về toàn bộ bàn Baccarat Sexy hiện tại."""
    with data_lock:
        data = list(baccarat_data)
        update = last_update

    return json_response({
        "success": True,
        "data": data,
        "lastUpdate": update,
        "total": len(data),
    })


@bp.route("/baccarat/api/sexy/status", methods=["GET"])
def api_status():
    """Trạng thái đăng nhập và cập nhật dữ liệu Baccarat Sexy."""
    with data_lock:
        return json_response({
            "success": True,
            "authenticated": authenticated,
            "total": len(baccarat_data),
            "lastUpdate": last_update,
        })


@bp.route("/baccarat/api/sexy/debug", methods=["GET"])
def api_debug():
    """Xem cấu trúc item API gốc trả về (kiểm tra field 'phiên')."""
    with data_lock:
        sample = last_raw_items[0] if last_raw_items else {}
        keys = sorted(sample.keys()) if isinstance(sample, dict) else []
        total = len(baccarat_data)

    return json_response({
        "success": True,
        "lastUpdate": last_update,
        "total": total,
        "itemKeys": keys,
        "sampleItem": sample,
    })


@bp.route("/baccarat/api/sexy/latest", methods=["GET"])
def get_latest():
    """Trả về 10 bàn Baccarat Sexy mới nhất/cao nhất."""
    with data_lock:
        latest = sorted(
            baccarat_data,
            key=lambda item: (
                int(item["table"])
                if str(item.get("table", "")).isdigit()
                else 0
            ),
            reverse=True,
        )[:10]
        update = last_update

    return json_response({
        "success": True,
        "data": latest,
        "lastUpdate": update,
    })


@bp.route("/baccarat/api/sexy/<table_name>", methods=["GET"])
def get_baccarat_table(table_name):
    """Lấy kết quả theo tên bàn (ví dụ: 1, C01)."""
    target = str(table_name).strip().lower()
    with data_lock:
        found = next(
            (
                item for item in baccarat_data
                if str(item.get("table", "")).strip().lower() == target
            ),
            None,
        )

    if found:
        return json_response({
            "success": True,
            "data": found,
        })

    return json_response(
        {
            "success": False,
            "message": f"Không tìm thấy bàn {table_name}",
        },
        status=404,
    )


# ==================================================
# STANDALONE APP
# ==================================================

def create_app():
    app = Flask(__name__)
    CORS(app)
    app.register_blueprint(bp)
    start_background()
    return app


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    logger.info("=" * 50)
    logger.info("BACCARAT SEXY API SERVER - PYTHON")
    logger.info(f"Account: {USERNAME}")
    logger.info(f"API SERVER: http://0.0.0.0:{port}")
    logger.info(f"UPDATE INTERVAL: {UPDATE_INTERVAL}s")
    logger.info("=" * 50)
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True, use_reloader=False)
