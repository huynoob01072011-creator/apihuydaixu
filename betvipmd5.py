from flask import Flask, Blueprint, Response
from flask_cors import CORS
import json
import logging
import os
import threading
import time
from datetime import datetime
import requests

# Cấu hình logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

API_URL = "https://wtxmd52.macminim6.online/v1/txmd5/sessions"
POLL_INTERVAL = 5
MAX_HISTORY = 100
DEFAULT_LIMIT = 10
DATA_FILE = "betvip_md5.json"
CREATOR_ID = "HuyDaiXuVn"

bp = Blueprint("betvipmd5", __name__)

md5_history = []
history_lock = threading.Lock()
last_session = None


def load_history():
    """Đọc lịch sử từ file JSON cục bộ (nếu tồn tại)."""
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
    """Lưu lịch sử ra file JSON thuần UTF-8."""
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(history, f, ensure_ascii=False, separators=(",", ":"))
    except Exception as e:
        logger.error(f"❌ Lỗi lưu {DATA_FILE}: {e}")


def json_response(data, status=200):
    """Trả về JSON 1 dòng tiếng Việt thuần (không mã hoá Unicode \\uXXXX)."""
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return Response(payload, status=status, mimetype="application/json; charset=utf-8")


def parse_lines(data):
    """Parse danh sách phiên từ API nguồn."""
    items = data.get("list") or []
    items = sorted(items, key=lambda x: x.get("id") or 0)
    return [
        {
            "session": item.get("id"),
            "dice": item.get("dices", []),
            "total": item.get("point"),
            "result": item.get("resultTruyenThong"),
        }
        for item in items
        if item.get("dices")
    ]


def to_entry(record):
    """Chuyển 1 record phiên sang schema JSON giống LC79."""
    dice = record["dice"]
    d1 = dice[0] if len(dice) > 0 else None
    d2 = dice[1] if len(dice) > 1 else None
    d3 = dice[2] if len(dice) > 2 else None
    total = record["total"] if record["total"] is not None else sum(x for x in (d1, d2, d3) if isinstance(x, (int, float)))
    ket_qua = "Tài" if record["result"] == "TAI" else "Xỉu"
    return {
        "phien": record["session"],
        "xuc_xac_1": d1,
        "xuc_xac_2": d2,
        "xuc_xac_3": d3,
        "tong": total,
        "ket_qua": ket_qua,
        "id": CREATOR_ID,
    }


def fetch_and_process():
    """Lấy dữ liệu và cập nhật phiên mới cho BetVip MD5."""
    global last_session
    try:
        response = requests.get(API_URL, timeout=10)
        response.raise_for_status()
        records = parse_lines(response.json())

        if not records:
            logger.warning("⚠️ [BETVIP-MD5] Không có dữ liệu từ API.")
            return

        latest = records[-1]

        with history_lock:
            if last_session is None:
                md5_history.clear()
                for r in records[-MAX_HISTORY:]:
                    md5_history.append(to_entry(r))
                md5_history.reverse()  # Mới nhất ở đầu
                last_session = latest["session"]
                save_history(md5_history)
                e = md5_history[0]
                logger.info(
                    f"[🎲✅] [BETVIP-MD5] Phiên {e['phien']} - {e['xuc_xac_1']}-{e['xuc_xac_2']}-{e['xuc_xac_3']} "
                    f"➜ tổng: {e['tong']}, kết quả: {e['ket_qua']} | đã tải {len(md5_history)} phiên"
                )
            elif latest["session"] > last_session:
                new_records = [r for r in records if r["session"] > last_session]
                for r in new_records:
                    md5_history.insert(0, to_entry(r))
                if len(md5_history) > MAX_HISTORY:
                    del md5_history[MAX_HISTORY:]
                last_session = latest["session"]
                save_history(md5_history)
                e = md5_history[0]
                logger.info(
                    f"🆕 [BETVIP-MD5] Phiên {e['phien']} - {e['xuc_xac_1']}-{e['xuc_xac_2']}-{e['xuc_xac_3']} "
                    f"➜ tổng: {e['tong']}, kết quả: {e['ket_qua']} ({datetime.now().strftime('%H:%M:%S')})"
                )
    except requests.exceptions.RequestException as e:
        logger.error(f"❌ Lỗi fetch dữ liệu BetVip MD5: {e}")
    except Exception as e:
        logger.error(f"❌ Lỗi xử lý dữ liệu BetVip MD5: {e}")


_started = False
_start_lock = threading.Lock()


def start_background():
    """Khởi động luồng lấy dữ liệu nền (chỉ chạy 1 lần)."""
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


@bp.route("/betvip/api/md5", methods=["GET"])
def get_md5():
    """Trả về 10 phiên BetVip MD5 mới nhất dạng JSON 1 dòng tiếng Việt thuần."""
    with history_lock:
        return json_response(md5_history[:DEFAULT_LIMIT])


@bp.route("/betvip/api/md5/history/<int:n>", methods=["GET"])
def get_md5_history_n(n):
    """Trả về n phiên BetVip MD5 gần nhất (1..100)."""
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
    port = int(os.environ.get("PORT", 5004))
    app.run(host="0.0.0.0", port=port, debug=False)
