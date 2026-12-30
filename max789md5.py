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

API_URL = "https://taixiumd5.maksh3979madfw.com/api/md5luckydice/GetSoiCau"
POLL_INTERVAL = 5
MAX_HISTORY = 100
DEFAULT_LIMIT = 10
DATA_FILE = "max789_md5.json"
CREATOR_ID = "HuyDaiXuVn"

bp = Blueprint("max789md5", __name__)

md5_history = []
history_lock = threading.Lock()
last_session = None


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


def _result_from_item(item):
    bet_side = item.get("BetSide")
    if bet_side == 0:
        return "Tài"
    if bet_side == 1:
        return "Xỉu"
    return "Tài" if (item.get("DiceSum") or 0) >= 11 else "Xỉu"


def parse_lines(data):
    if not isinstance(data, list):
        return []
    items = sorted(data, key=lambda x: x.get("SessionId") or 0)
    entries = []
    for item in items:
        d1 = item.get("FirstDice")
        d2 = item.get("SecondDice")
        d3 = item.get("ThirdDice")
        total = item.get("DiceSum")
        if total is None:
            total = sum(x or 0 for x in (d1, d2, d3))
        entries.append({
            "phien": item.get("SessionId"),
            "xuc_xac_1": d1,
            "xuc_xac_2": d2,
            "xuc_xac_3": d3,
            "tong": total,
            "ket_qua": _result_from_item(item),
            "id": CREATOR_ID,
        })
    return entries


def fetch_and_process():
    global last_session
    try:
        response = requests.get(API_URL, timeout=10)
        response.raise_for_status()
        records = parse_lines(response.json())
        if not records:
            return
        latest = records[-1]

        with history_lock:
            if last_session is None:
                md5_history.clear()
                md5_history.extend(records[-MAX_HISTORY:])
                md5_history.reverse()
                last_session = latest["phien"]
                save_history(md5_history)
                e = md5_history[0]
                logger.info(
                    f"[🎲✅] [MAX789-MD5] Phiên {e['phien']} - {e['xuc_xac_1']}-{e['xuc_xac_2']}-{e['xuc_xac_3']} "
                    f"➜ tổng: {e['tong']}, kết quả: {e['ket_qua']} | đã tải {len(md5_history)} phiên"
                )
            elif (latest["phien"] or 0) > (last_session or 0):
                new_records = [r for r in records if (r["phien"] or 0) > (last_session or 0)]
                for r in new_records:
                    md5_history.insert(0, r)
                if len(md5_history) > MAX_HISTORY:
                    del md5_history[MAX_HISTORY:]
                last_session = latest["phien"]
                save_history(md5_history)
                e = md5_history[0]
                logger.info(
                    f"🆕 [MAX789-MD5] Phiên {e['phien']} - {e['xuc_xac_1']}-{e['xuc_xac_2']}-{e['xuc_xac_3']} "
                    f"➜ tổng: {e['tong']}, kết quả: {e['ket_qua']} ({datetime.now().strftime('%H:%M:%S')})"
                )
    except requests.exceptions.RequestException as e:
        logger.error(f"❌ Lỗi fetch dữ liệu Max789 MD5: {e}")
    except Exception as e:
        logger.error(f"❌ Lỗi xử lý dữ liệu Max789 MD5: {e}")


_started = False
_start_lock = threading.Lock()


def start_background():
    global _started, last_session
    with _start_lock:
        if _started:
            return
        _started = True
        saved = load_history()
        if saved:
            with history_lock:
                md5_history.extend(saved[:MAX_HISTORY])
                last_session = md5_history[0].get("phien") if md5_history else None

        def poll_loop():
            while True:
                fetch_and_process()
                time.sleep(POLL_INTERVAL)

        threading.Thread(target=poll_loop, daemon=True).start()


@bp.route("/max789/api/md5", methods=["GET"])
def get_md5():
    """Trả về 10 phiên Max789 MD5 mới nhất dạng JSON 1 dòng tiếng Việt thuần."""
    with history_lock:
        return json_response(md5_history[:DEFAULT_LIMIT])


@bp.route("/max789/api/md5/history/<int:n>", methods=["GET"])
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
    port = int(os.environ.get("PORT", 5012))
    app.run(host="0.0.0.0", port=port, debug=False)
