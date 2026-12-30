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

SICBO_BASE_URL = "https://api.wsktnus8.net/v2/history/getLastResult"
SICBO_PARAMS = {
    "gameId": "ktrng_3979",
    "tableId": "39791215743193",
    "size": 100,
    "curPage": 1,
}
HEADERS = {"User-Agent": "Mozilla/5.0"}
POLL_INTERVAL = 5
MAX_HISTORY = 100
DEFAULT_LIMIT = 10
DATA_FILE = "sunwin_sicbo.json"
CREATOR_ID = "HuyDaiXuVn"

bp = Blueprint("sunwinsicbo", __name__)

sicbo_history = []
history_lock = threading.Lock()
last_phien = None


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


def _parse_session_num(game_num):
    s = str(game_num or "").strip().lstrip("#")
    try:
        return int(s)
    except ValueError:
        return 0


def to_sicbo_entry(item):
    raw_faces = item.get("facesList")
    if isinstance(raw_faces, list) and len(raw_faces) >= 3:
        faces = [raw_faces[0], raw_faces[1], raw_faces[2]]
    elif isinstance(item.get("keyR"), str) and "-" in item.get("keyR"):
        parts = []
        for p in item["keyR"].split("-")[:3]:
            try:
                parts.append(int(p))
            except ValueError:
                parts.append(None)
        faces = (parts + [None] * 3)[:3]
    else:
        faces = [None, None, None]

    score = item.get("score")
    if score is None:
        score = sum(x for x in faces if isinstance(x, (int, float)))
    ket_qua = "Tài" if score >= 11 else "Xỉu"

    return {
        "phien": int(str(item.get("gameNum", "")).strip().lstrip("#")) if str(item.get("gameNum", "")).strip().lstrip("#").isdigit() else str(item.get("gameNum", "")).strip().lstrip("#"),
        "xuc_xac_1": faces[0],
        "xuc_xac_2": faces[1],
        "xuc_xac_3": faces[2],
        "tong": score,
        "ket_qua": ket_qua,
        "id": CREATOR_ID,
    }


def fetch_and_process():
    global last_phien
    try:
        response = requests.get(SICBO_BASE_URL, params=SICBO_PARAMS, headers=HEADERS, timeout=10)
        response.raise_for_status()
        data = response.json()
        result_list = []
        if isinstance(data, dict):
            d = data.get("data")
            if isinstance(d, dict):
                result_list = d.get("resultList", [])
            elif isinstance(d, list):
                result_list = d

        if not result_list or not isinstance(result_list, list):
            return

        # Sắp xếp giảm dần theo số phiên để phiên mới nhất luôn đứng đầu
        sorted_list = sorted(
            (r for r in result_list if isinstance(r, dict)),
            key=lambda x: _parse_session_num(x.get("gameNum")),
            reverse=True,
        )
        entries = [to_sicbo_entry(r) for r in sorted_list[:MAX_HISTORY]]
        if not entries:
            return
        newest_phien = entries[0]["phien"]

        with history_lock:
            sicbo_history.clear()
            sicbo_history.extend(entries)
            if newest_phien != last_phien:
                last_phien = newest_phien
                save_history(sicbo_history)
                e = sicbo_history[0]
                logger.info(
                    f"[🎲☀️] [SUNWIN-SICBO] Phiên {e['phien']} - {e['xuc_xac_1']}-{e['xuc_xac_2']}-{e['xuc_xac_3']} "
                    f"➜ tổng: {e['tong']}, kết quả: {e['ket_qua']} ({datetime.now().strftime('%H:%M:%S')})"
                )
    except requests.exceptions.RequestException as e:
        logger.error(f"❌ Lỗi fetch dữ liệu SunWin Sicbo: {e}")
    except Exception as e:
        logger.error(f"❌ Lỗi xử lý dữ liệu SunWin Sicbo: {e}")


_started = False
_start_lock = threading.Lock()


def start_background():
    global _started, last_phien
    with _start_lock:
        if _started:
            return
        _started = True
        saved = load_history()
        if saved:
            with history_lock:
                sicbo_history.extend(saved[:MAX_HISTORY])
                last_phien = sicbo_history[0].get("phien") if sicbo_history else None

        def poll_loop():
            while True:
                fetch_and_process()
                time.sleep(POLL_INTERVAL)

        threading.Thread(target=poll_loop, daemon=True).start()


@bp.route("/sunwin/api/sicbo", methods=["GET"])
def get_sicbo():
    """Trả về 10 phiên SunWin Sicbo mới nhất dạng JSON 1 dòng tiếng Việt thuần."""
    with history_lock:
        return json_response(sicbo_history[:DEFAULT_LIMIT])


@bp.route("/sunwin/api/sicbo/history/<int:n>", methods=["GET"])
def get_sicbo_history_n(n):
    limit = max(1, min(n, MAX_HISTORY))
    with history_lock:
        return json_response(sicbo_history[:limit])


def create_app():
    app = Flask(__name__)
    CORS(app)
    app.register_blueprint(bp)
    start_background()
    return app


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5018))
    app.run(host="0.0.0.0", port=port, debug=False)
