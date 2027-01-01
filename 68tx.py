# -*- coding: utf-8 -*-
"""
68tx.py - 68GB Bàn Xanh (TX) WebSocket Collector & Flask Blueprint.
Chuyển đổi từ 68tx.js sang Python để tích hợp trực tiếp vào ZTGGH API STUDIO.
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
    "url": os.environ.get("WS_68TX", "wss://jatubyol0totg.cq.qnwxdhwica.com/"),
    "origin": os.environ.get("ORIGIN_68TX", "https://68gamebai28.fun"),
    "auth": os.environ.get(
        "AUTH_68TX_BASE64",
        "BAAATQEHAAEIAhDIARpAOTVjYjA1ZDBiZDgyNDExNWE1Njk1MGUzN2QxZDBhYjM1NmFmY2I0NDdlYTg0NjBlYjlmNzg4YTUwOTZmOTExOUIA",
    ),
    "max_history": 100,
    "default_limit": 10,
    "max_packet": 2097152,
    "scene_ms": 1800,
    "history_ms": 2400,
    "save_ms": 200,
}

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_FILE = os.path.join(BASE_DIR, "68gb_tx.json")
CREATOR_ID = "HuyDaiXuVn"

ROUTES = {
    "enter": "mnshaibao.mnshaibaohandler.entergameroom",
    "scene": "mnshaibao.mnshaibaohandler.getgamescene",
    "history": "mnshaibao.mnshaibaohandler.reqpokerinfo",
}


def pack(pkt_type: int, body: bytes = b"") -> bytes:
    header = bytes([pkt_type]) + len(body).to_bytes(3, "big")
    return header + body


HANDSHAKE = pack(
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
ACK = pack(2)
HEARTBEAT = pack(3)
AUTH = base64.b64decode(CFG["auth"]) if CFG["auth"] else b""

bp = Blueprint("gb68tx", __name__)

# ===================== PROTOBUF / POMELO HELPERS =====================


def valid_dice(dice: Any) -> bool:
    return (
        isinstance(dice, (list, tuple))
        and len(dice) == 3
        and all(isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= 6 for n in dice)
    )


def same_dice(a: Any, b: Any) -> bool:
    return valid_dice(a) and valid_dice(b) and all(a[i] == b[i] for i in range(3))


def get_tai_xiu(d1: int, d2: int, d3: int) -> str:
    return "Tài" if (int(d1) + int(d2) + int(d3)) >= 11 else "Xỉu"


def read_varint(buf: bytes, start: int) -> Optional[Tuple[int, int]]:
    value = 0
    shift = 0
    pos = start
    length = len(buf)
    for _ in range(10):
        if pos >= length:
            return None
        b = buf[pos]
        pos += 1
        value |= (b & 0x7F) << shift
        if not (b & 0x80):
            if value > (1 << 53) - 1:
                return None
            return value, pos
        shift += 7
    return None


def write_varint(number: int) -> bytes:
    out = bytearray()
    n = int(number)
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            b |= 0x80
        out.append(b)
        if not n:
            break
    return bytes(out)


def read_fields(buf: bytes) -> Optional[List[Dict[str, Any]]]:
    if not isinstance(buf, (bytes, bytearray)) or len(buf) > CFG["max_packet"]:
        return None
    out: List[Dict[str, Any]] = []
    pos = 0
    length = len(buf)
    while pos < length and len(out) < 12000:
        tag = read_varint(buf, pos)
        if tag is None:
            return None
        tag_val, pos = tag
        field = tag_val // 8
        wire = tag_val & 7
        if not field or field > 100000:
            return None
        if wire == 0:
            item = read_varint(buf, pos)
            if item is None:
                return None
            val, pos = item
            out.append({"field": field, "wire": wire, "value": val})
        elif wire == 2:
            item = read_varint(buf, pos)
            if item is None:
                return None
            size, pos = item
            if size > length - pos:
                return None
            out.append({"field": field, "wire": wire, "value": bytes(buf[pos : pos + size])})
            pos += size
        elif wire in (1, 5):
            pos += 8 if wire == 1 else 4
            if pos > length:
                return None
        else:
            return None
    return out if pos == length else None


def decode_dice(data: Any) -> Optional[List[int]]:
    if not isinstance(data, (bytes, bytearray)) or len(data) != 3:
        return None
    dice = []
    for b in data:
        if b % 2 != 0:
            return None
        dice.append(b // 2)
    return dice if valid_dice(dice) else None


def decode_scene(data: bytes) -> Optional[Dict[str, Any]]:
    fields = read_fields(data)
    if not fields:
        return None
    raw = next((x["value"] for x in fields if x["field"] == 7 and x["wire"] == 0), None)
    if raw is None or raw < 20000 or raw % 2 != 0:
        return None
    dice_raw = next((x["value"] for x in fields if x["field"] == 4 and x["wire"] == 2), None)
    dice = decode_dice(dice_raw)
    return {
        "current": raw // 2,
        "previous_dice": dice,
        "at": time.time(),
    }


def decode_game_end(data: bytes) -> Optional[Dict[str, Any]]:
    fields = read_fields(data)
    if not fields:
        return None
    session = next((x["value"] for x in fields if x["field"] == 5 and x["wire"] == 0), None)
    dice_raw = next((x["value"] for x in fields if x["field"] == 1 and x["wire"] == 2), None)
    dice = decode_dice(dice_raw)
    if session is None or session < 10000 or not dice:
        return None
    return {
        "session": int(session),
        "dice": dice,
        "at": time.time(),
    }


def decode_history(data: bytes) -> Optional[List[List[int]]]:
    fields = read_fields(data)
    if not fields or not all(x["field"] == 1 and x["wire"] == 2 for x in fields):
        return None
    rows: List[List[int]] = []
    for f in fields:
        nested = read_fields(f["value"])
        if not nested:
            return None
        dice_raw = next((x["value"] for x in nested if x["field"] == 1 and x["wire"] == 2), None)
        dice = decode_dice(dice_raw)
        if not dice:
            return None
        rows.append(dice)
    return rows


def decode_pomelo(buf: bytes, dictionary: Dict[int, str]) -> Optional[Dict[str, Any]]:
    if not buf:
        return None
    flag = buf[0]
    msg_type = flag >> 1
    if msg_type > 3:
        return None
    pos = 1
    msg_id: Optional[int] = None
    route = ""
    length = len(buf)

    if msg_type in (0, 2):
        item = read_varint(buf, pos)
        if item is None:
            return None
        msg_id, pos = item

    if msg_type in (0, 1, 3):
        if flag & 1:
            if pos + 2 > length:
                return None
            code = int.from_bytes(buf[pos : pos + 2], "big")
            pos += 2
            route = dictionary.get(code, f"#{code}")
        else:
            if pos >= length:
                return None
            rlen = buf[pos]
            pos += 1
            if pos + rlen > length:
                return None
            route = buf[pos : pos + rlen].decode("utf-8", errors="replace")
            pos += rlen

    return {
        "type": msg_type,
        "id": msg_id,
        "route": route,
        "data": buf[pos:],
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
tx_history: List[Dict[str, Any]] = []
history_lock = threading.Lock()
last_end: Optional[Dict[str, Any]] = None
last_scene: Optional[Dict[str, Any]] = None

status: Dict[str, Any] = {
    "service": "68GB Bàn Xanh (TX)",
    "websocket": "starting",
    "stage": "starting",
    "wss": CFG["url"],
    "phien_hien_tai": None,
    "phien_moi_nhat": None,
    "total_history": 0,
    "imported": 0,
    "recovered": 0,
    "snapshots": 0,
    "game_ends": 0,
    "kicks": 0,
    "reconnects": 0,
    "conflicts": 0,
    "auth_code": None,
    "last_error": "",
    "last_history_at": None,
    "last_gameend_at": None,
}


def load_history() -> List[Dict[str, Any]]:
    if not os.path.exists(DATA_FILE):
        return []
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception as e:
        logger.warning(f"⚠️ [68GB TX] Không thể đọc {DATA_FILE}: {e}")
        return []


def save_history(history: List[Dict[str, Any]]) -> None:
    try:
        with open(DATA_FILE, "w", encoding="utf-8") as f:
            json.dump(history, f, ensure_ascii=False, separators=(",", ":"))
    except Exception as e:
        logger.error(f"❌ [68GB TX] Lỗi lưu {DATA_FILE}: {e}")


def json_response(data: Any, status_code: int = 200) -> Response:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return Response(payload, status=status_code, mimetype="application/json; charset=utf-8")


def _rebuild_locked() -> None:
    global tx_history
    sorted_items = sorted(by_id.values(), key=lambda x: int(x["phien"]), reverse=True)
    tx_history = sorted_items[: CFG["max_history"]]
    if len(by_id) > CFG["max_history"]:
        keep = {int(x["phien"]) for x in tx_history}
        for k in list(by_id.keys()):
            if k not in keep:
                del by_id[k]
    status["total_history"] = len(tx_history)
    status["phien_moi_nhat"] = tx_history[0]["phien"] if tx_history else None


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
            if valid_dice(dice_int):
                by_id[sid] = make_entry(sid, dice_int)
        _rebuild_locked()


def add_range(start: int, rows: List[List[int]], source: str) -> bool:
    if start < 10000 or not rows or not all(valid_dice(r) for r in rows):
        return False
    added = 0
    with history_lock:
        for i, dice in enumerate(rows):
            existing = by_id.get(start + i)
            if existing:
                old_dice = [existing["xuc_xac_1"], existing["xuc_xac_2"], existing["xuc_xac_3"]]
                if not same_dice(old_dice, dice):
                    status["conflicts"] += 1
                    return False
        for i, dice in enumerate(rows):
            sid = start + i
            if sid not in by_id:
                by_id[sid] = make_entry(sid, dice)
                added += 1
        if added:
            status["imported"] += added
            if source == "overlap":
                status["recovered"] += added
            _rebuild_locked()
            save_history(tx_history)
            e = tx_history[0]
            logger.info(
                f"🆕 [68GB TX] +{added} ({source}) | Phiên {e['phien']} - "
                f"{e['xuc_xac_1']}-{e['xuc_xac_2']}-{e['xuc_xac_3']} "
                f"➜ tổng: {e['tong']}, kết quả: {e['ket_qua']} ({datetime.now().strftime('%H:%M:%S')})"
            )
    return True


def add_game_end(result: Dict[str, Any]) -> None:
    sid = int(result["session"])
    dice = result["dice"]
    with history_lock:
        existing = by_id.get(sid)
        if existing:
            old_dice = [existing["xuc_xac_1"], existing["xuc_xac_2"], existing["xuc_xac_3"]]
            if not same_dice(old_dice, dice):
                status["conflicts"] += 1
            return
        by_id[sid] = make_entry(sid, dice)
        status["imported"] += 1
        _rebuild_locked()
        save_history(tx_history)
        e = tx_history[0]
        logger.info(
            f"[🎲✅] [68GB TX] GAME END {e['phien']} - "
            f"{e['xuc_xac_1']}-{e['xuc_xac_2']}-{e['xuc_xac_3']} "
            f"➜ tổng: {e['tong']}, kết quả: {e['ket_qua']} ({datetime.now().strftime('%H:%M:%S')})"
        )


def recover_by_overlap(rows: List[List[int]]) -> bool:
    with history_lock:
        if len(tx_history) < 6:
            return False
        tail: List[Dict[str, Any]] = []
        for item in tx_history:
            if tail and int(tail[-1]["phien"]) != int(item["phien"]) + 1:
                break
            tail.append(item)
            if len(tail) >= max(100, len(rows) + 10):
                break
        tail.reverse()

    max_len = min(len(tail), len(rows))
    for length in range(max_len, 5, -1):
        equal = True
        for i in range(length):
            t_item = tail[len(tail) - length + i]
            t_dice = [t_item["xuc_xac_1"], t_item["xuc_xac_2"], t_item["xuc_xac_3"]]
            if not same_dice(t_dice, rows[i]):
                equal = False
                break
        if equal:
            start = int(tail[len(tail) - length]["phien"])
            return add_range(start, rows, "overlap")
    return False


def apply_history(window: List[List[int]], scene: Optional[Dict[str, Any]]) -> None:
    if not window:
        return
    ok = False
    if (
        last_end
        and (not scene or scene["current"] <= last_end["session"] + 1)
        and same_dice(window[-1], last_end["dice"])
    ):
        ok = add_range(last_end["session"] - len(window) + 1, window, "gameend-history")

    if not ok and scene and scene.get("previous_dice") and same_dice(window[-1], scene["previous_dice"]):
        ok = add_range(scene["current"] - len(window), window, "scene-history")

    if not ok:
        ok = recover_by_overlap(window)

    if ok:
        status["snapshots"] += 1


# ===================== WEBSOCKET CLIENT LOOP =====================


def _iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


async def _run_single_connection() -> None:
    global last_end, last_scene
    if websockets is None:
        status["websocket"] = "error"
        status["last_error"] = "Thiếu thư viện websockets"
        await asyncio.sleep(10)
        return

    headers = {
        "Origin": CFG["origin"],
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept-Language": "vi-VN,vi;q=0.9",
    }
    ws_params = inspect.signature(websockets.connect).parameters
    ws_kwargs: Dict[str, Any] = {
        "open_timeout": 10,
        "ping_interval": None,
        "max_size": CFG["max_packet"],
    }
    if "additional_headers" in ws_params:
        ws_kwargs["additional_headers"] = headers
    elif "extra_headers" in ws_params:
        ws_kwargs["extra_headers"] = headers

    status["websocket"] = "connecting"
    status["stage"] = "connecting"
    logger.info(f"[68GB TX] Connecting {CFG['url']}")

    async with websockets.connect(CFG["url"], **ws_kwargs) as ws:
        dictionary: Dict[int, str] = {}
        requests_map: Dict[int, Dict[str, Any]] = {}
        last_asked: Dict[str, float] = {}
        state = {
            "handshaken": False,
            "authorized": False,
            "entered": False,
            "synced": False,
            "auth_id": None,
            "next_id": 100,
            "last_app": time.time(),
            "scene": None,
            "window": None,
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

        async def send_request(kind: str, urgent: bool = False) -> None:
            if not state["authorized"]:
                return
            now = time.time()
            min_gap = 0.14 if urgent else 0.40
            if now - last_asked.get(kind, 0.0) < min_gap:
                return
            last_asked[kind] = now
            route_bytes = ROUTES[kind].encode("utf-8")
            req_id = state["next_id"]
            state["next_id"] += 1
            body = bytes([0]) + write_varint(req_id) + bytes([len(route_bytes)]) + route_bytes
            requests_map[req_id] = {"kind": kind, "at": now}
            if not await send_pkt(pack(4, body)):
                requests_map.pop(req_id, None)
            for k in list(requests_map.keys()):
                if now - requests_map[k]["at"] > 14.0:
                    requests_map.pop(k, None)

        async def poll_scene() -> None:
            while True:
                await asyncio.sleep(CFG["scene_ms"] / 1000.0)
                await send_request("scene")

        async def poll_history() -> None:
            while True:
                await asyncio.sleep(CFG["history_ms"] / 1000.0)
                await send_request("history")

        async def watchdog() -> None:
            while True:
                await asyncio.sleep(5.0)
                if time.time() - state["last_app"] > 25.0:
                    raise TimeoutError("Application timeout")

        async def heartbeat_loop(interval_s: float) -> None:
            while True:
                await asyncio.sleep(interval_s)
                await send_pkt(HEARTBEAT)

        async def synchronize() -> None:
            if state["synced"] or not state["authorized"]:
                return
            state["synced"] = True
            status["stage"] = "syncing"
            await send_request("scene", True)
            await send_request("history", True)
            bg_tasks.append(asyncio.create_task(poll_scene()))
            bg_tasks.append(asyncio.create_task(poll_history()))
            bg_tasks.append(asyncio.create_task(watchdog()))

        async def enter_room() -> None:
            if state["entered"] or not state["authorized"]:
                return
            state["entered"] = True
            status["stage"] = "enter"
            await send_request("enter", True)
            await asyncio.sleep(0.35)
            await synchronize()

        async def delayed_refresh() -> None:
            await asyncio.sleep(0.25)
            await send_request("history", True)
            await send_request("scene", True)
            await asyncio.sleep(0.60)
            await send_request("history", True)

        async def handle_pomelo(msg: Dict[str, Any]) -> None:
            global last_end, last_scene
            mtype = msg["type"]
            if mtype == 2:
                if not state["authorized"] and state["auth_id"] is not None and msg["id"] == state["auth_id"]:
                    fields = read_fields(msg["data"])
                    code_raw = next(
                        (x["value"] for x in (fields or []) if x["field"] == 1 and x["wire"] == 0),
                        None,
                    )
                    code = code_raw // 2 if isinstance(code_raw, int) and code_raw % 2 == 0 else None
                    status["auth_code"] = code
                    state["last_app"] = time.time()
                    if code != 200:
                        status["kicks"] += 1
                        raise RuntimeError(f"AUTH rejected {code}")
                    state["authorized"] = True
                    status["stage"] = "authorized"
                    logger.info("[68GB TX] AUTH OK code=200")
                    bg_tasks.append(asyncio.create_task(enter_room()))
                    return

                pending = requests_map.pop(msg["id"], None)
                if not pending:
                    return
                state["last_app"] = time.time()
                status["websocket"] = "connected"

                kind = pending["kind"]
                if kind == "enter":
                    fields = read_fields(msg["data"])
                    code_raw = next(
                        (x["value"] for x in (fields or []) if x["field"] == 1 and x["wire"] == 0),
                        None,
                    )
                    if isinstance(code_raw, int) and code_raw // 2 != 200:
                        status["kicks"] += 1
                        raise RuntimeError(f"ENTER rejected {code_raw // 2}")
                    await synchronize()
                elif kind == "scene":
                    scene = decode_scene(msg["data"])
                    if scene:
                        state["scene"] = scene
                        last_scene = scene
                        status["phien_hien_tai"] = scene["current"]
                        if state["window"]:
                            apply_history(state["window"], state["scene"])
                elif kind == "history":
                    window = decode_history(msg["data"])
                    if window:
                        state["window"] = window
                        status["last_history_at"] = _iso_now()
                        apply_history(window, state["scene"])

            elif mtype == 3 and "mnsbgameend" in (msg["route"] or "").lower():
                end = decode_game_end(msg["data"])
                status["game_ends"] += 1
                status["last_gameend_at"] = _iso_now()
                if end:
                    last_end = end
                    add_game_end(end)
                    if state["window"]:
                        apply_history(state["window"], state["scene"])
                await send_request("history", True)
                await send_request("scene", True)
                bg_tasks.append(asyncio.create_task(delayed_refresh()))

        try:
            status["stage"] = "handshake_sent"
            await send_pkt(HANDSHAKE)

            while True:
                raw_msg = await asyncio.wait_for(ws.recv(), timeout=30.0)
                if isinstance(raw_msg, str):
                    raw_msg = raw_msg.encode("utf-8")
                buf.extend(raw_msg)
                if len(buf) > CFG["max_packet"]:
                    raise RuntimeError("Packet too large")

                while len(buf) >= 4:
                    pkt_type = buf[0]
                    pkt_len = int.from_bytes(buf[1:4], "big")
                    if pkt_len > CFG["max_packet"]:
                        raise RuntimeError("Invalid packet length")
                    if len(buf) < pkt_len + 4:
                        break
                    data = bytes(buf[4 : pkt_len + 4])
                    del buf[: pkt_len + 4]

                    if pkt_type == 1 and not state["handshaken"]:
                        resp = json.loads(data.decode("utf-8"))
                        if resp.get("code") != 200:
                            status["kicks"] += 1
                            raise RuntimeError(f"Handshake rejected {resp.get('code')}")
                        state["handshaken"] = True
                        for route, key in ((resp.get("sys") or {}).get("dict") or {}).items():
                            dictionary[int(key)] = route
                        await send_pkt(ACK)

                        hb_sec = (resp.get("sys") or {}).get("heartbeat")
                        if hb_sec != 0:
                            await send_pkt(HEARTBEAT)
                            hb_val = float(hb_sec) * 0.85 if isinstance(hb_sec, (int, float)) and hb_sec > 1 else 12.75
                            bg_tasks.append(asyncio.create_task(heartbeat_loop(max(1.0, hb_val))))

                        meta = decode_pomelo(AUTH[4:], dictionary) if len(AUTH) >= 5 else None
                        state["auth_id"] = meta["id"] if meta else None
                        if not state["auth_id"] or not await send_pkt(AUTH):
                            raise RuntimeError("AUTH packet invalid")
                        status["stage"] = "auth_sent"
                        logger.info(f"[68GB TX] Handshake OK, AUTH sent (#{state['auth_id']})")
                    elif pkt_type == 4:
                        msg = decode_pomelo(data, dictionary)
                        if msg:
                            await handle_pomelo(msg)
                    elif pkt_type == 5:
                        status["kicks"] += 1
                        raise RuntimeError(f"Server kick at {status['stage']}")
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
            logger.warning(f"[68GB TX] {e} | reconnect {delay:.1f}s")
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

        threading.Thread(target=_runner, daemon=True, name="68gb-tx-ws").start()


# ===================== FLASK ROUTES =====================


@bp.route("/68gb/api/tx", methods=["GET"])
def get_tx():
    """Trả về 10 phiên 68GB Bàn Xanh (TX) mới nhất dạng JSON 1 dòng tiếng Việt thuần."""
    with history_lock:
        return json_response(tx_history[: CFG["default_limit"]])


@bp.route("/68gb/api/tx/history/<int:n>", methods=["GET"])
def get_tx_history_n(n: int):
    """Trả về n phiên 68GB Bàn Xanh (TX) gần nhất (1..100)."""
    limit = max(1, min(n, CFG["max_history"]))
    with history_lock:
        return json_response(tx_history[:limit])


@bp.route("/68gb/api/tx/status", methods=["GET"])
def get_tx_status():
    return json_response(status)


def create_app() -> Flask:
    app = Flask(__name__)
    CORS(app)
    app.register_blueprint(bp)
    start_background()
    return app


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5021))
    app.run(host="0.0.0.0", port=port, debug=False)
