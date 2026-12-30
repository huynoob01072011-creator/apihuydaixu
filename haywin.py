from flask import Flask, Blueprint, Response
from flask_cors import CORS
import json
import logging
import os
import threading
import time
from datetime import datetime
import requests

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

API_BASE = "https://jakpotgwab.geightdors.net/glms/v1/notify/taixiu"
API_PARAMS = {"platform_id": "rik", "gid": "vgmn_100"}
HEADERS = {"User-Agent": "Node-Proxy/1.0"}
POLL_INTERVAL = 5
MAX_HISTORY = 100
DEFAULT_LIMIT = 10
DATA_FILE = "haywin_tx.json"
CREATOR_ID = "HuyDaiXuVn"

bp = Blueprint("haywin", __name__)

tx_history = []
history_lock = threading.Lock()
pending_sid_tx = None
last_sid = None


def load_history():
    if not os.path.exists(DATA_FILE):
        return []
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception as e:
        logger.warning(f"⚠️ Không thể đọc {DATA_FILE}: {e}")
        return []


def save_history(history):
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(history, f, ensure_ascii=False, separators=(",", ":"))
    except Exception as e:
        logger.error(f"❌ Lỗi lưu {DATA_FILE}: {e}")


def json_response(data, status=200):
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return Response(payload, status=status, mimetype="application/json; charset=utf-8")


def tinh_tai_xiu(d1, d2, d3):
    return "Xỉu" if (d1 + d2 + d3) <= 10 else "Tài"


def fetch_and_process():
    global pending_sid_tx, last_sid
    try:
        response = requests.get(API_BASE, params=API_PARAMS, headers=HEADERS, timeout=10)
        response.raise_for_status()
        data = response.json()
        if data.get("status") != "OK" or not isinstance(data.get("data"), list):
            return
        messages = data["data"]

        # Lấy sid phiên từ cmd 1008
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            try:
                cmd = int(msg.get("cmd"))
            except (TypeError, ValueError):
                continue
            if cmd == 1008 and msg.get("sid"):
                pending_sid_tx = msg.get("sid")

        # Xử lý kết quả xúc xắc từ cmd 1003
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            try:
                cmd = int(msg.get("cmd"))
            except (TypeError, ValueError):
                continue
            if cmd == 1003:
                d1, d2, d3 = msg.get("d1"), msg.get("d2"), msg.get("d3")
                if pending_sid_tx and pending_sid_tx != last_sid and d1 is not None and d2 is not None and d3 is not None:
                    last_sid = pending_sid_tx
                    total = d1 + d2 + d3
                    ket_qua = tinh_tai_xiu(d1, d2, d3)
                    entry = {
                        "phien": pending_sid_tx,
                        "xuc_xac_1": d1,
                        "xuc_xac_2": d2,
                        "xuc_xac_3": d3,
                        "tong": total,
                        "ket_qua": ket_qua,
                        "id": CREATOR_ID,
                    }
                    with history_lock:
                        tx_history.insert(0, entry)
                        if len(tx_history) > MAX_HISTORY:
                            del tx_history[MAX_HISTORY:]
                        save_history(tx_history)
                    logger.info(
                        f"[🎲✅] [HAYWIN-TX] Phiên {pending_sid_tx} - {d1}-{d2}-{d3} "
                        f"➜ tổng: {total}, kết quả: {ket_qua} ({datetime.now().strftime('%H:%M:%S')})"
                    )
                    pending_sid_tx = None
    except requests.exceptions.RequestException as e:
        logger.error(f"❌ Lỗi fetch dữ liệu HayWin TX: {e}")
    except Exception as e:
        logger.error(f"❌ Lỗi xử lý dữ liệu HayWin TX: {e}")


_started = False
_start_lock = threading.Lock()


def start_background():
    global _started, last_sid
    with _start_lock:
        if _started:
            return
        _started = True
        saved = load_history()
        if saved:
            with history_lock:
                tx_history.extend(saved[:MAX_HISTORY])
                last_sid = tx_history[0].get("phien") if tx_history else None

        def poll_loop():
            while True:
                fetch_and_process()
                time.sleep(POLL_INTERVAL)

        threading.Thread(target=poll_loop, daemon=True).start()


@bp.route("/haywin/api/tx", methods=["GET"])
def get_tx():
    """Trả về 10 phiên HayWin Hũ (TX) mới nhất dạng JSON 1 dòng tiếng Việt thuần."""
    with history_lock:
        return json_response(tx_history[:DEFAULT_LIMIT])


@bp.route("/haywin/api/tx/history/<int:n>", methods=["GET"])
def get_tx_history_n(n):
    limit = max(1, min(n, MAX_HISTORY))
    with history_lock:
        return json_response(tx_history[:limit])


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
