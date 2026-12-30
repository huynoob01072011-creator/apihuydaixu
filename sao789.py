import asyncio
import base64
import json
import logging
import os
import ssl
import threading
import time
import urllib.parse
from datetime import datetime

import certifi
import requests
import websockets
from flask import Flask, Blueprint, Response
from flask_cors import CORS

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

MAX_HISTORY = 100
DEFAULT_LIMIT = 10
CREATOR_ID = "HuyDaiXuVn"
TX_FILE = "sao789_tx.json"
MD5_FILE = "sao789_md5.json"

bp = Blueprint("sao789", __name__)

tx_history = []
md5_history = []
history_lock = threading.Lock()
last_sid_tx = None
last_sid_md5 = None

AUTH_URL = "https://api.api-sao789.space/id/res"
AUTH_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Content-Type": "application/json",
    "Origin": "https://play.cxvcxv123.online",
    "Referer": "https://play.cxvcxv123.online/",
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_7 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148",
    "Accept-Language": "vi-VN,vi;q=0.9",
    "mc": "Ylcxa2FXcGlhV3M9fDY3fDE3OTg2MTIxMTI2Nzl8YTk0ZTU4YzViMTI0YWZlY2I2ODUzYTBjZTY4YWNkNTZfNmUwOTAyMTBmMjk5ZjRmYzIzYmIwODg0MzU4YTY2YmV8ZDk3YzQyZDAxOGRhZmIzODIxZjEzYzRlYjIwOWMxYTJ8MUQ2NzQ0NTk=",
}
AUTH_PAYLOAD = {
    "command": "login2",
    "username": "HuyDaiXuSao789",
    "password": "GiaHuy2011@",
    "deviceId": "25018760511515148584439024",
    "platformId": 4,
}
WS_BASE = "wss://api.api-sao789.space/websocket?d="
WS_HEADERS = {
    "Host": "api.api-sao789.space",
    "Origin": "https://play.cxvcxv123.online",
    "User-Agent": "Mozilla/5.0",
}

SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE

auth_data = None


def load_history(path):
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception as e:
        logger.warning(f"⚠️ Không thể đọc {path}: {e}")
        return []


def save_history(path, history):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(history, f, ensure_ascii=False, separators=(",", ":"))
    except Exception as e:
        logger.error(f"❌ Lỗi lưu {path}: {e}")


def json_response(data, status=200):
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return Response(payload, status=status, mimetype="application/json; charset=utf-8")


def get_tai_xiu(d1, d2, d3):
    return "Tài" if (d1 + d2 + d3) >= 11 else "Xỉu"


# Fallback session data nếu POST /id/res bị Cloudflare chặn hoặc trả body rỗng
FALLBACK_AUTH_DATA = {
    "signature": "168ED00BF3524C4BFF8D5C8D737CA1D8FC8A3C4A3BEF5D10AE2D19662FBE0F79D45EB1AE822E306F5E1F20D3B3D0159CC448C61C8911DF01DD807C123DEF439F95235E32B7FC53D220B9796281313E1A40343BBCFA20E16558CC939239751FF83DCDD94A21E535FA3201611C646523DF9DED0B91DF43507129F9FB98619E3924",
    "accessToken": "06fd5e34d39e4b8c8cd356c0e2c43f64",
    "refreshToken": "7c9fe003b940483e8d43c895dd7750b1.c7e9186f3ff04e86a6d9c87f1d9d2802",
    "info": {
        "cs": "a78024454c219651e9afc761b0194ab1",
        "phone": "84933817010",
        "ipAddress": "116.99.249.170",
        "isMerchant": False,
        "userId": "c4284d29-c454-4176-8ad0-d4aeaed4b1d6",
        "deviceId": "25018760511515148584439024",
        "isMktAccount": False,
        "username": "huydaixusao789",
        "timestamp": 1798612113433,
    },
}


def build_ws_url_from_data(data):
    global auth_data
    auth_data = {
        "username": AUTH_PAYLOAD["username"],
        "password": AUTH_PAYLOAD["password"],
        "payload": {
            "signature": data.get("signature"),
            "info": data.get("info"),
            "pid": AUTH_PAYLOAD["platformId"],
        },
    }
    access_token = data.get("accessToken")
    refresh_token = (data.get("refreshToken") or "").replace(".", "_")
    timestamp = str(int(round(time.time() * 1000)))
    raw_d = f"a2hkbmlkbW0=|-97|{timestamp}|{refresh_token}|{access_token}|1996646A"
    d_param = base64.b64encode(raw_d.encode("utf-8")).decode("utf-8")
    d_param_encoded = urllib.parse.quote(d_param, safe="")
    return WS_BASE + d_param_encoded


def fetch_auth_data():
    try:
        logger.info("🔄 [Sao789] Đang lấy dữ liệu xác thực từ API...")
        resp = requests.post(
            AUTH_URL,
            json=AUTH_PAYLOAD,
            headers=AUTH_HEADERS,
            timeout=10,
            verify=certifi.where(),
        )
        if not resp.text or not resp.text.strip():
            logger.warning(
                f"⚠️ [Sao789] Server trả body rỗng (HTTP {resp.status_code}) | "
                f"Content-Type={resp.headers.get('Content-Type')} → dùng fallback token"
            )
            return build_ws_url_from_data(FALLBACK_AUTH_DATA)
        try:
            res_json = resp.json()
        except ValueError:
            logger.warning(
                f"⚠️ [Sao789] Server không trả JSON (HTTP {resp.status_code}) | "
                f"Body={resp.text[:200]!r} → dùng fallback token"
            )
            return build_ws_url_from_data(FALLBACK_AUTH_DATA)
        if res_json.get("status") != 0 or not res_json.get("data"):
            logger.warning(f"⚠️ [Sao789] API Auth Error: {str(res_json)[:200]} → dùng fallback token")
            return build_ws_url_from_data(FALLBACK_AUTH_DATA)
        logger.info("✅ [Sao789] Lấy Auth thành công!")
        return build_ws_url_from_data(res_json["data"])
    except Exception as e:
        logger.warning(f"⚠️ [Sao789] Lỗi fetch auth: {e} → dùng fallback token")
        return build_ws_url_from_data(FALLBACK_AUTH_DATA)


def add_record(history, path, entry, tag):
    found = False
    with history_lock:
        for i, r in enumerate(history):
            if str(r.get("phien")) == str(entry["phien"]):
                history[i] = entry
                found = True
                break
        if not found:
            history.insert(0, entry)
        if len(history) > MAX_HISTORY:
            del history[MAX_HISTORY:]
        save_history(path, history)

    if not found:
        logger.info(
            f"[🎲✅] [SAO789-{tag}] Phiên {entry['phien']} - "
            f"{entry['xuc_xac_1']}-{entry['xuc_xac_2']}-{entry['xuc_xac_3']} "
            f"➜ tổng: {entry['tong']}, kết quả: {entry['ket_qua']} ({datetime.now().strftime('%H:%M:%S')})"
        )


def process_htr(htr, history, path, tag, cmd):
    global last_sid_tx, last_sid_md5
    if not isinstance(htr, list) or not htr:
        return
    latest = max(htr, key=lambda x: x.get("sid") or 0)
    sid = latest.get("sid")
    if not sid:
        return
    last = last_sid_tx if cmd == 1005 else last_sid_md5
    if sid == last:
        return
    if cmd == 1005:
        last_sid_tx = sid
    else:
        last_sid_md5 = sid

    d1, d2, d3 = latest.get("d1"), latest.get("d2"), latest.get("d3")
    if d1 is None or d2 is None or d3 is None:
        return
    add_record(
        history,
        path,
        {
            "phien": str(sid),
            "xuc_xac_1": d1,
            "xuc_xac_2": d2,
            "xuc_xac_3": d3,
            "tong": d1 + d2 + d3,
            "ket_qua": get_tai_xiu(d1, d2, d3),
            "id": CREATOR_ID,
        },
        tag,
    )


def process_message(message):
    try:
        raw = message.decode("utf-8") if isinstance(message, bytes) else message
        parsed = json.loads(raw)
        if isinstance(parsed, list) and len(parsed) >= 2 and isinstance(parsed[1], dict):
            cmd = parsed[1].get("cmd")
            if cmd == 1005:
                process_htr(parsed[1].get("htr"), tx_history, TX_FILE, "TX", 1005)
            elif cmd == 1105:
                process_htr(parsed[1].get("htr"), md5_history, MD5_FILE, "MD5", 1105)
    except Exception:
        pass


async def send_commands(ws):
    await asyncio.sleep(2)
    try:
        await ws.send(json.dumps([6, "MiniGame", "taixiuPlugin", {"cmd": 1005}]))
        await ws.send(json.dumps([6, "MiniGame", "taixiuMd5Plugin", {"cmd": 1105}]))
        await ws.send(json.dumps([6, "MiniGame", "lobbyPlugin", {"cmd": 10001}]))
        logger.info("📤 [Sao789] Đã gửi lệnh khởi tạo plugin TX & MD5")
    except Exception as e:
        logger.error(f"❌ [Sao789] Gửi lệnh khởi tạo lỗi: {e}")


async def heartbeat(ws):
    counter = 0
    while True:
        await asyncio.sleep(25)
        try:
            await ws.send(json.dumps([7, "MiniGame", counter, int(time.time() * 1000)]))
            counter += 1
        except Exception:
            break


async def refresh(ws):
    while True:
        await asyncio.sleep(30)
        try:
            await ws.send(json.dumps([6, "MiniGame", "taixiuPlugin", {"cmd": 1005}]))
            await ws.send(json.dumps([6, "MiniGame", "taixiuMd5Plugin", {"cmd": 1105}]))
        except Exception:
            break


async def ws_loop():
    global auth_data
    while True:
        try:
            ws_url = fetch_auth_data()
            if not ws_url:
                await asyncio.sleep(5)
                continue

            logger.info("🔗 [Sao789] Đang kết nối WebSocket...")
            async with websockets.connect(
                ws_url,
                additional_headers=WS_HEADERS,
                ssl=SSL_CTX,
                ping_interval=15,
                ping_timeout=10,
            ) as conn:
                logger.info("✅ [Sao789] WebSocket đã kết nối!")
                await conn.send(
                    json.dumps([
                        1,
                        "MiniGame",
                        auth_data["username"],
                        auth_data["password"],
                        auth_data["payload"],
                    ])
                )
                tasks = [
                    asyncio.create_task(send_commands(conn)),
                    asyncio.create_task(heartbeat(conn)),
                    asyncio.create_task(refresh(conn)),
                ]
                async for message in conn:
                    process_message(message)
                for t in tasks:
                    t.cancel()
        except Exception as e:
            logger.error(f"🔥 [Sao789] WS crash: {e}")
        await asyncio.sleep(5)


_started = False
_start_lock = threading.Lock()


def start_background():
    """Khởi động 1 kết nối WebSocket duy nhất cho cả TX và MD5."""
    global _started, last_sid_tx, last_sid_md5
    with _start_lock:
        if _started:
            return
        _started = True
        saved_tx = load_history(TX_FILE)
        saved_md5 = load_history(MD5_FILE)
        with history_lock:
            if saved_tx:
                tx_history.extend(saved_tx[:MAX_HISTORY])
                last_sid_tx = tx_history[0].get("phien")
            if saved_md5:
                md5_history.extend(saved_md5[:MAX_HISTORY])
                last_sid_md5 = md5_history[0].get("phien")

        def _run():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.create_task(ws_loop())
            loop.run_forever()

        threading.Thread(target=_run, daemon=True).start()


@bp.route("/sao789/api/tx", methods=["GET"])
def get_tx():
    """Trả về 10 phiên Sao789 Hũ (TX) mới nhất dạng JSON 1 dòng tiếng Việt thuần."""
    with history_lock:
        return json_response(tx_history[:DEFAULT_LIMIT])


@bp.route("/sao789/api/md5", methods=["GET"])
def get_md5():
    """Trả về 10 phiên Sao789 MD5 mới nhất dạng JSON 1 dòng tiếng Việt thuần."""
    with history_lock:
        return json_response(md5_history[:DEFAULT_LIMIT])


@bp.route("/sao789/api/tx/history/<int:n>", methods=["GET"])
def get_tx_history_n(n):
    limit = max(1, min(n, MAX_HISTORY))
    with history_lock:
        return json_response(tx_history[:limit])


@bp.route("/sao789/api/md5/history/<int:n>", methods=["GET"])
def get_md5_history_n(n):
    limit = max(1, min(n, MAX_HISTORY))
    with history_lock:
        return json_response(md5_history[:limit])


def create_app():
    app = Flask(__name__)
    CORS(app)
    app.register_blueprint(bp)
    start_background()
    return app


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5016))
    app.run(host="0.0.0.0", port=port, debug=False)
