# -*- coding: utf-8 -*-
"""
68md5.py - 68GB Bàn Đỏ MD5 WebSocket Collector & Flask Blueprint.
Chuyển đổi từ 68md5.js sang Python để tích hợp trực tiếp vào ZTGGH API STUDIO.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from flask import Blueprint, Flask, Response
from flask_cors import CORS

try:
    import websockets
except ImportError:
    websockets = None

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ===================== CẤU HÌNH =====================

CFG = {
    "url": os.environ.get("WS_68MD5", "wss://jatubyol0totg.cq.qnwxdhwica.com/"),
    "origin": os.environ.get("ORIGIN_68MD5", "https://68gbvn88.bar"),
    "auth": os.environ.get(
        "AUTH_68MD5_BASE64",
        "BAAATQE6AAEIAhDKARpANmY4OGFjYzAyN2QxNDY2MDllN2U2ZTBjOWE3NmVhOTA4NmVmMzRmZDM5NTg0MWIyYjk5ZWIwMmI3MWNlODU3NkIA",
    ),
    "max_history": 100,
    "default_limit": 10,
    "max_packet": 2097152,
    "scene_every_ms": 1900,
    "history_every_ms": 2500,
}

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(BASE_DIR, "68gb_md5.json")
CREATOR_ID = "HuyDaiXuVn"

ROUTES = {
    "enter": "mnmdsb.mnmdsbhandler.entergameroom",
    "scene": "mnmdsb.mnmdsbhandler.getgamescene",
    "history": "mnmdsb.mnmdsbhandler.reqpokerinfo",
}


def pkt(pkt_type: int, body: bytes = b"") -> bytes:
    header = bytes([pkt_type]) + len(body).to_bytes(3, "big")
    return header + body


HANDSHAKE = pkt(
    1,
    json.dumps(
        {
            "sys": {
                "platform": "js-websocket",
                "clientBuildNumber": "0.0.1",
                "clientVersion": "0a21481d746f92f8428e1b6deeb76fea",
            }
        },
        separators=(",", ":"),
    ).encode("utf-8"),
)
ACK = pkt(2)
HEARTBEAT = pkt(3)
AUTH = base64.b64decode(CFG["auth"]) if CFG["auth"] else b""

bp = Blueprint("gb68md5", __name__)

# ===================== PROTOBUF / POMELO HELPERS =====================


def dice_ok(a: Any) -> bool:
    return (
        isinstance(a, (list, tuple))
        and len(a) == 3
        and all(isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= 6 for n in a)
    )


def dice_same(a: Any, b: Any) -> bool:
    return dice_ok(a) and dice_ok(b) and all(a[i] == b[i] for i in range(3))


def get_tai_xiu(d1: int, d2: int, d3: int) -> str:
    return "Tài" if (int(d1) + int(d2) + int(d3)) >= 11 else "Xỉu"


def read_varint(buf: bytes, at: int) -> Optional[Tuple[int, int]]:
    value = 0
    shift = 0
    length = len(buf)
    for _ in range(10):
        if at >= length:
            return None
        b = buf[at]
        at += 1
        value |= (b & 0x7F) << shift
        if not (b & 0x80):
            if value > (1 << 53) - 1:
                return None
            return value, at
        shift += 7
    return None


def write_varint(n: int) -> bytes:
    out = bytearray()
    num = int(n)
    while True:
        b = num & 0x7F
        num >>= 7
        if num:
            b |= 0x80
        out.append(b)
        if not num:
            break
    return bytes(out)


def proto(buf: bytes) -> Optional[List[Dict[str, Any]]]:
    if not isinstance(buf, (bytes, bytearray)) or len(buf) > CFG["max_packet"]:
        return None
    fields: List[Dict[str, Any]] = []
    at = 0
    length = len(buf)
    while at < length and len(fields) < 5000:
        tag = read_varint(buf, at)
        if tag is None:
            return None
        tag_val, at = tag
        num = tag_val // 8
        wire = tag_val & 7
        if num < 1 or num > 1000:
            return None
        if wire == 0:
            v = read_varint(buf, at)
            if v is None:
                return None
            val, at = v
            fields.append({"num": num, "wire": wire, "value": val})
        elif wire == 2:
            v = read_varint(buf, at)
            if v is None:
                return None
            size, at = v
            if size > length - at:
                return None
            fields.append({"num": num, "wire": wire, "value": bytes(buf[at : at + size])})
            at += size
        elif wire in (1, 5):
            at += 8 if wire == 1 else 4
            if at > length:
                return None
        else:
            return None
    return fields if at == length else None


def decode_dice(data: Any) -> Optional[List[int]]:
    if not isinstance(data, (bytes, bytearray)) or len(data) != 3:
        return None
    d = []
    for b in data:
        if b % 2 != 0:
            return None
        d.append(b // 2)
    return d if dice_ok(d) else None


def decode_scene(data: bytes) -> Optional[Dict[str, Any]]:
    f = proto(data)
    if not f:
        return None
    raw = next((x["value"] for x in f if x["num"] == 7 and x["wire"] == 0), None)
    count = next((x["value"] for x in f if x["num"] == 2 and x["wire"] == 0), None)
    dice = decode_dice(next((x["value"] for x in f if x["num"] == 4 and x["wire"] == 2), None))
    if raw is None or raw % 2 != 0:
        return None
    session = raw // 2
    if session < 10000 or not dice:
        return None
    return {
        "session": session,
        "small": count // 2 if isinstance(count, int) and count % 2 == 0 else None,
        "dice": dice,
        "at": time.time(),
    }


def decode_history(data: bytes) -> Optional[List[List[int]]]:
    f = proto(data)
    if not f or any(x["num"] != 1 or x["wire"] != 2 for x in f):
        return None
    results: List[List[int]] = []
    for part in f:
        row = proto(part["value"])
        if not row:
            return None
        dice = decode_dice(next((x["value"] for x in row if x["num"] == 1 and x["wire"] == 2), None))
        if not dice:
            return None
        results.append(dice)
    return results


def decode_message(buf: bytes, dictionary: Dict[int, str]) -> Optional[Dict[str, Any]]:
    if not buf:
        return None
    flag = buf[0]
    mtype = flag >> 1
    if mtype > 3:
        return None
    at = 1
    mid: Optional[int] = None
    route = ""
    length = len(buf)

    if mtype in (0, 2):
        v = read_varint(buf, at)
        if v is None:
            return None
        mid, at = v

    if mtype in (0, 1, 3):
        if flag & 1:
            if at + 2 > length:
                return None
            k = int.from_bytes(buf[at : at + 2], "big")
            at += 2
            route = dictionary.get(k, f"#{k}")
        else:
            if at >= length:
                return None
            rlen = buf[at]
            at += 1
            if at + rlen > length:
                return None
            route = buf[at : at + rlen].decode("utf-8", errors="replace")
            at += rlen

    return {
        "type": mtype,
        "id": mid,
        "route": route,
        "data": buf[at:],
    }


def make_entry(session_id: int, dice: List[int]) -> Dict[str, Any]:
    d1, d2, d3 = int(dice[0]), int(dice[1]), int(dice[2])
    total = d1 + d2 + d3
    return {
        "phien": int(session_id),
        "xuc_xac_1": d1,
        "xuc_xac_2": d2,
        "xuc_xac_3": d3,
        "tong": total,
        "ket_qua": get_tai_xiu(d1, d2, d3),
        "id": CREATOR_ID,
    }


# ===================== STATE & STORAGE =====================

by_id: Dict[int, Dict[str, Any]] = {}
md5_history: List[Dict[str, Any]] = []
history_lock = threading.Lock()
last_scene: Optional[Dict[str, Any]] = None
last_window_signature = ""
last_window_session: Optional[int] = None

status: Dict[str, Any] = {
    "service": "68GB Bàn Đỏ MD5",
    "websocket": "starting",
    "wss": CFG["url"],
    "phien_hien_tai": None,
    "phien_moi_nhat": None,
    "so_phien_da_luu": 0,
    "da_nhap": 0,
    "da_khoi_phuc_sau_kick": 0,
    "so_lan_dong_bo": 0,
    "game_ends": 0,
    "conflicts": 0,
    "kicks": 0,
    "reconnects": 0,
    "last_error": "",
    "last_history_at": None,
}


def load_history() -> List[Dict[str, Any]]:
    if not os.path.exists(DATA_FILE):
        return []
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception as e:
        logger.warning(f"⚠️ [68GB MD5] Không thể đọc {DATA_FILE}: {e}")
        return []


def save_history(history: List[Dict[str, Any]]) -> None:
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(history, f, ensure_ascii=False, separators=(",", ":"))
    except Exception as e:
        logger.error(f"❌ [68GB MD5] Lỗi lưu {DATA_FILE}: {e}")


def json_response(data: Any, status_code: int = 200) -> Response:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return Response(payload, status=status_code, mimetype="application/json; charset=utf-8")


def _rebuild_locked() -> None:
    global md5_history
    sorted_items = sorted(by_id.values(), key=lambda x: int(x["phien"]), reverse=True)
    md5_history = sorted_items[: CFG["max_history"]]
    if len(by_id) > CFG["max_history"]:
        keep = {int(x["phien"]) for x in md5_history}
        for k in list(by_id.keys()):
            if k not in keep:
                del by_id[k]
    status["so_phien_da_luu"] = len(md5_history)
    status["phien_moi_nhat"] = md5_history[0]["phien"] if md5_history else None


def _init_storage() -> None:
    saved = load_history()
    with history_lock:
        for row in saved:
            if not isinstance(row, dict):
                continue
            try:
                sid = int(row.get("phien", 0))
            except (TypeError, ValueError):
                continue
            if sid < 10000:
                continue
            if all(k in row for k in ("xuc_xac_1", "xuc_xac_2", "xuc_xac_3")):
                dice = [row.get("xuc_xac_1"), row.get("xuc_xac_2"), row.get("xuc_xac_3")]
            elif isinstance(row.get("xuc_xac"), list):
                dice = row["xuc_xac"]
            else:
                continue
            try:
                dice_int = [int(x) for x in dice]
            except (TypeError, ValueError):
                continue
            if dice_ok(dice_int):
                by_id[sid] = make_entry(sid, dice_int)
        _rebuild_locked()


def add_range(start: int, rows: List[List[int]], source: str) -> int:
    if start < 10000 or not rows:
        return 0
    added = 0
    with history_lock:
        for i, dice in enumerate(rows):
            old = by_id.get(start + i)
            if old:
                old_dice = [old["xuc_xac_1"], old["xuc_xac_2"], old["xuc_xac_3"]]
                if not dice_same(old_dice, dice):
                    status["conflicts"] += 1
                    return 0
        for i, dice in enumerate(rows):
            sid = start + i
            if sid not in by_id:
                by_id[sid] = make_entry(sid, dice)
                added += 1
        if added:
            status["da_nhap"] += added
            if source == "overlap":
                status["da_khoi_phuc_sau_kick"] += added
            _rebuild_locked()
            save_history(md5_history)
            e = md5_history[0]
            logger.info(
                f"🆕 [68GB MD5] +{added} ({source}) | Phiên {e['phien']} - "
                f"{e['xuc_xac_1']}-{e['xuc_xac_2']}-{e['xuc_xac_3']} "
                f"➜ tổng: {e['tong']}, kết quả: {e['ket_qua']} ({datetime.now().strftime('%H:%M:%S')})"
            )
    return added


def overlap_recover(rows: List[List[int]], current_scene: Optional[Dict[str, Any]]) -> int:
    with history_lock:
        if len(md5_history) < 8:
            return 0
        known = list(reversed(md5_history[:100]))
    max_len = min(len(known), len(rows))
    required = min(8, max_len)
    overlap = 0
    for length in range(max_len, required - 1, -1):
        matches = True
        for i in range(length):
            k_item = known[len(known) - length + i]
            k_dice = [k_item["xuc_xac_1"], k_item["xuc_xac_2"], k_item["xuc_xac_3"]]
            if not dice_same(k_dice, rows[i]):
                matches = False
                break
        if matches:
            overlap = length
            break
    if not overlap:
        return 0
    start = int(known[-1]["phien"]) - overlap + 1
    end = start + len(rows) - 1
    if current_scene and end > current_scene["session"]:
        return 0
    return add_range(start, rows, "overlap")


def apply_snapshot(
    rows: Optional[List[List[int]]],
    history_at: float,
    scene: Optional[Dict[str, Any]],
) -> None:
    global last_window_signature, last_window_session
    if not rows:
        return
    signature = "|".join(",".join(str(x) for x in r) for r in rows)
    applied = False
    if scene and abs(scene["at"] - history_at) <= 4.0 and dice_same(rows[-1], scene["dice"]):
        if not (
            last_window_signature == signature
            and last_window_session is not None
            and last_window_session != scene["session"]
        ):
            start = scene["session"] - len(rows) + 1
            if start >= 10000:
                n = add_range(start, rows, "scene")
                if n or scene["session"] in by_id:
                    applied = True
                    last_window_signature = signature
                    last_window_session = scene["session"]
    if not applied:
        if overlap_recover(rows, scene):
            applied = True
    if applied:
        status["so_lan_dong_bo"] += 1


# ===================== WEBSOCKET CLIENT LOOP =====================


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


async def _run_single_connection() -> None:
    global last_scene
    if websockets is None:
        status["websocket"] = "error"
        status["last_error"] = "Thiếu thư viện websockets"
        await asyncio.sleep(10)
        return

    headers = {
        "Origin": CFG["origin"],
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    }
    ws_params = inspect.signature(websockets.connect).parameters
    ws_kwargs: Dict[str, Any] = {
        "open_timeout": 9,
        "ping_interval": None,
        "max_size": CFG["max_packet"],
    }
    if "additional_headers" in ws_params:
        ws_kwargs["additional_headers"] = headers
    elif "extra_headers" in ws_params:
        ws_kwargs["extra_headers"] = headers

    status["websocket"] = "connecting"
    logger.info(f"[68GB MD5] Connecting {CFG['url']}")

    async with websockets.connect(CFG["url"], **ws_kwargs) as ws:
        dictionary: Dict[int, str] = {}
        requests_map: Dict[int, Dict[str, Any]] = {}
        last_asked: Dict[str, float] = {}
        state = {
            "handshaken": False,
            "entered": False,
            "synced": False,
            "next_id": 70,
            "last_app": time.time(),
            "scene": None,
            "history": None,
            "history_at": 0.0,
        }
        buf = bytearray()
        bg_tasks: List[asyncio.Task[Any]] = []

        async def send_pkt(data: bytes) -> bool:
            try:
                await ws.send(data)
                return True
            except Exception as e:
                status["last_error"] = str(e)
                return False

        async def send_request(kind: str, force: bool = False) -> None:
            if not state["handshaken"]:
                return
            now = time.time()
            limit = 0.15 if force else 0.40
            if now - last_asked.get(kind, 0.0) < limit:
                return
            last_asked[kind] = now
            route_bytes = ROUTES[kind].encode("utf-8")
            req_id = state["next_id"]
            state["next_id"] += 1
            data = bytes([0]) + write_varint(req_id) + bytes([len(route_bytes)]) + route_bytes
            requests_map[req_id] = {"kind": kind, "at": now}
            if not await send_pkt(pkt(4, data)):
                requests_map.pop(req_id, None)
            for k in list(requests_map.keys()):
                if now - requests_map[k]["at"] > 10.0:
                    requests_map.pop(k, None)

        async def poll_scene() -> None:
            while True:
                await asyncio.sleep(CFG["scene_every_ms"] / 1000.0)
                await send_request("scene")

        async def poll_history() -> None:
            while True:
                await asyncio.sleep(CFG["history_every_ms"] / 1000.0)
                await send_request("history")

        async def watchdog() -> None:
            while True:
                await asyncio.sleep(3.0)
                if time.time() - state["last_app"] > 20.0:
                    raise TimeoutError("Application timeout")

        async def heartbeat_loop(interval_s: float) -> None:
            while True:
                await asyncio.sleep(interval_s)
                await send_pkt(HEARTBEAT)

        async def sync_loop() -> None:
            if state["synced"]:
                return
            state["synced"] = True
            status["websocket"] = "syncing"
            await send_request("history", True)
            await send_request("scene", True)
            bg_tasks.append(asyncio.create_task(poll_scene()))
            bg_tasks.append(asyncio.create_task(poll_history()))
            bg_tasks.append(asyncio.create_task(watchdog()))

        async def enter_room() -> None:
            if state["entered"]:
                return
            state["entered"] = True
            await send_request("enter", True)
            await asyncio.sleep(0.18)
            await sync_loop()

        async def delayed_refresh() -> None:
            await asyncio.sleep(0.28)
            await send_request("history", True)
            await send_request("scene", True)
            await asyncio.sleep(0.44)
            await send_request("history", True)

        async def handle_message(msg: Dict[str, Any]) -> None:
            global last_scene
            if msg["type"] == 2:
                pending = requests_map.pop(msg["id"], None)
                if pending:
                    state["last_app"] = time.time()
                    status["websocket"] = "connected"
                    kind = pending["kind"]
                    if kind == "enter":
                        await sync_loop()
                    elif kind == "scene":
                        scene = decode_scene(msg["data"])
                        if scene:
                            if (
                                not last_scene
                                or last_scene["session"] <= scene["session"] <= last_scene["session"] + 50
                            ):
                                last_scene = scene
                                state["scene"] = scene
                                status["phien_hien_tai"] = scene["session"]
                                apply_snapshot(state["history"], state["history_at"], scene)
                                if status["phien_moi_nhat"] and int(status["phien_moi_nhat"]) < scene["session"]:
                                    await send_request("history", True)
                    elif kind == "history":
                        rows = decode_history(msg["data"])
                        if rows:
                            state["history"] = rows
                            state["history_at"] = time.time()
                            status["last_history_at"] = _iso_now()
                            apply_snapshot(rows, state["history_at"], state["scene"])
                if msg["id"] == 58:
                    bg_tasks.append(asyncio.create_task(enter_room()))

            elif msg["type"] == 3 and "mnmdsbgameend" in (msg["route"] or "").lower():
                status["game_ends"] += 1
                await send_request("history", True)
                await send_request("scene", True)
                bg_tasks.append(asyncio.create_task(delayed_refresh()))

        try:
            status["websocket"] = "handshaking"
            await send_pkt(HANDSHAKE)

            while True:
                raw_msg = await asyncio.wait_for(ws.recv(), timeout=25.0)
                if isinstance(raw_msg, str):
                    raw_msg = raw_msg.encode("utf-8")
                buf.extend(raw_msg)
                if len(buf) > CFG["max_packet"]:
                    raise RuntimeError("Oversized WS packet")

                while len(buf) >= 4:
                    kind = buf[0]
                    pkt_len = int.from_bytes(buf[1:4], "big")
                    if pkt_len > CFG["max_packet"]:
                        raise RuntimeError("Invalid packet size")
                    if len(buf) < pkt_len + 4:
                        break
                    data = bytes(buf[4 : pkt_len + 4])
                    del buf[: pkt_len + 4]

                    if kind == 1 and not state["handshaken"]:
                        info = json.loads(data.decode("utf-8"))
                        if info.get("code") != 200:
                            status["kicks"] += 1
                            raise RuntimeError(f"Handshake rejected: {info.get('code')}")
                        state["handshaken"] = True
                        for route, rid in ((info.get("sys") or {}).get("dict") or {}).items():
                            dictionary[int(rid)] = route
                        await send_pkt(ACK)

                        hb_sec = (info.get("sys") or {}).get("heartbeat")
                        if hb_sec != 0:
                            await send_pkt(HEARTBEAT)
                            hb_val = float(hb_sec) * 0.85 if isinstance(hb_sec, (int, float)) and hb_sec > 1 else 12.75
                            bg_tasks.append(asyncio.create_task(heartbeat_loop(max(1.0, hb_val))))

                        if AUTH:
                            await send_pkt(AUTH)
                        logger.info("[68GB MD5] Handshake OK, AUTH sent")

                        async def _delayed_enter() -> None:
                            await asyncio.sleep(0.09)
                            await enter_room()

                        bg_tasks.append(asyncio.create_task(_delayed_enter()))
                    elif kind == 5:
                        status["kicks"] += 1
                        raise RuntimeError(f"Server kick: {data.decode('utf-8', errors='replace')[:200]}")
                    elif kind == 4:
                        msg = decode_message(data, dictionary)
                        if msg:
                            await handle_message(msg)
        finally:
            for t in bg_tasks:
                t.cancel()


async def _ws_forever() -> None:
    failures = 0
    while True:
        try:
            await _run_single_connection()
            failures = 0
        except Exception as e:
            failures += 1
            status["reconnects"] += 1
            status["websocket"] = "reconnecting"
            status["last_error"] = str(e)
            delay = min(30.0, 1.5 * (2 ** min(failures - 1, 5)))
            logger.warning(f"[68GB MD5] {e} | reconnect {delay:.1f}s")
            await asyncio.sleep(delay)


_started = False
_start_lock = threading.Lock()


def start_background() -> None:
    """Khởi động luồng WebSocket nền (chỉ chạy 1 lần)."""
    global _started
    with _start_lock:
        if _started:
            return
        _started = True
        _init_storage()

        def _runner() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(_ws_forever())

        threading.Thread(target=_runner, daemon=True, name="68gb-md5-ws").start()


# ===================== FLASK ROUTES =====================


@bp.route("/68gb/api/md5", methods=["GET"])
def get_md5():
    """Trả về 10 phiên 68GB Bàn Đỏ MD5 mới nhất dạng JSON 1 dòng tiếng Việt thuần."""
    with history_lock:
        return json_response(md5_history[: CFG["default_limit"]])


@bp.route("/68gb/api/md5/history/<int:n>", methods=["GET"])
def get_md5_history_n(n: int):
    """Trả về n phiên 68GB Bàn Đỏ MD5 gần nhất (1..100)."""
    limit = max(1, min(n, CFG["max_history"]))
    with history_lock:
        return json_response(md5_history[:limit])


@bp.route("/68gb/api/md5/status", methods=["GET"])
def get_md5_status():
    return json_response(status)


def create_app() -> Flask:
    app = Flask(__name__)
    CORS(app)
    app.register_blueprint(bp)
    start_background()
    return app


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5022))
    app.run(host="0.0.0.0", port=port, debug=False)
