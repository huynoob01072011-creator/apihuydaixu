import json
import logging
import os
import re
import threading
import time
from urllib.parse import unquote

import requests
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
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8",
    "Accept": (
        "text/html,application/xhtml+xml,"
        "application/xml;q=0.9,*/*;q=0.8"
    ),
})
session.verify = True

# ==================================================
# GLOBAL DATA
# ==================================================

baccarat_data = []
last_update = None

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
# CSRF TOKEN
# ==================================================

def get_csrf_token(html):
    patterns = [
        r'<input[^>]*name=["\']_token["\'][^>]*value=["\']([^"\']+)',
        r'<meta[^>]*name=["\']csrf-token["\'][^>]*content=["\']([^"\']+)',
        r'<input[^>]*value=["\']([^"\']+)["\'][^>]*name=["\']_token["\']',
    ]

    for pattern in patterns:
        match = re.search(pattern, html, re.I)
        if match:
            return match.group(1)

    return None


# ==================================================
# LOGIN
# ==================================================

def login():
    global authenticated

    with session_lock:
        try:
            authenticated = False
            logger.info("[BCR-SEXY][LOGIN] Getting login page...")

            response = session.get(LOGIN_URL, timeout=30)
            response.raise_for_status()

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

            headers = {
                "Referer": LOGIN_URL,
                "Origin": BASE,
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Requested-With": "XMLHttpRequest",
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

            if response.status_code not in (200, 201, 302):
                logger.error("[BCR-SEXY][LOGIN] Unexpected HTTP status")
                return False

            body = response.text.lower()
            failure_keywords = [
                "invalid credentials",
                "incorrect password",
                "sai mật khẩu",
                "tài khoản không tồn tại",
                "đăng nhập thất bại",
            ]

            for keyword in failure_keywords:
                if keyword in body:
                    logger.error(f"[BCR-SEXY][LOGIN] Authentication rejected: {keyword}")
                    return False

            if "captcha" in body:
                logger.error("[BCR-SEXY][LOGIN] CAPTCHA required")
                return False

            logger.warning(
                "[BCR-SEXY][LOGIN] Login response received, "
                "verifying authenticated session..."
            )
            return verify_session()

        except requests.RequestException as error:
            logger.error(f"[BCR-SEXY][LOGIN] Request error: {error}")
            return False


# ==================================================
# VERIFY SESSION
# ==================================================

def verify_session():
    global authenticated

    try:
        logger.info("[BCR-SEXY][VERIFY] Checking authenticated session...")
        response = session.get(LOBBY_URL, timeout=30, allow_redirects=True)

        logger.info(f"[BCR-SEXY][VERIFY] HTTP Status: {response.status_code}")
        logger.info(f"[BCR-SEXY][VERIFY] Final URL: {response.url}")

        if response.status_code != 200:
            authenticated = False
            return False

        if "/login" in response.url.lower():
            logger.error("[BCR-SEXY][VERIFY] Session redirected to login page")
            authenticated = False
            return False

        authenticated = True
        logger.info("[BCR-SEXY][VERIFY] Session verified")
        return True

    except requests.RequestException as error:
        logger.error(f"[BCR-SEXY][VERIFY] Error: {error}")
        authenticated = False
        return False


# ==================================================
# LOBBY
# ==================================================

def go_to_lobby():
    try:
        logger.info("[BCR-SEXY][LOBBY] Opening lobby...")
        response = session.get(LOBBY_URL, timeout=30)
        response.raise_for_status()

        if "/login" in response.url.lower():
            logger.error("[BCR-SEXY][LOBBY] Redirected to login")
            return False

        logger.info("[BCR-SEXY][LOBBY] OK")
        return True

    except requests.RequestException as error:
        logger.error(f"[BCR-SEXY][LOBBY] Error: {error}")
        return False


# ==================================================
# FETCH BACCARAT
# ==================================================

def fetch_baccarat_data():
    global baccarat_data, last_update, authenticated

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

        if response.status_code in (401, 403) or "/login" in response.url.lower():
            logger.warning("[BCR-SEXY][FETCH] Session expired, will re-login")
            authenticated = False
            return []

        response.raise_for_status()

        try:
            result = response.json()
        except ValueError:
            logger.error("[BCR-SEXY][FETCH] Response is not JSON")
            return []

        if result.get("code") == 200 and isinstance(result.get("data"), list):
            new_data = [
                {
                    "table": item.get("table_name"),
                    "table_id": item.get("table_id"),
                    "result": item.get("result"),
                    "goodRoad": item.get("goodRoad", ""),
                    "cards": item.get("cards", ""),
                    "game_code": item.get("game_code"),
                }
                for item in result["data"]
            ]

            with data_lock:
                baccarat_data = new_data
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
                logger.warning("[BCR-SEXY][AUTO] Session unavailable, attempting login")
                if not login():
                    time.sleep(10)
                    continue

                if not go_to_lobby():
                    authenticated = False
                    time.sleep(10)
                    continue

            data = fetch_baccarat_data()
            if not data:
                logger.warning("[BCR-SEXY][AUTO] No new Baccarat Sexy data received")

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
