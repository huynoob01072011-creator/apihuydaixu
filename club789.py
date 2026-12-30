"""
club789.py — Gộp toàn bộ game 789Club vào 1 file duy nhất (CHỈ 789Club).
- 9 bàn C5 Live (Streamingtp — kết nối ẩn danh không cần token):
    sicbo, taixiujp, xocdia, xocdiajp, rongho, baucua, baccarat, baccaratlb, roulette
- 9 bàn WS 789Club (cần 789club_session.json):
    taixiu, taixiulive, sunphung, sunrong, sunrongho,
    xocdialive, xocdiaconmuc, baucualocthu, baucua3d
- Toàn bộ lịch sử của 18 bàn được gộp vào 1 file JSON duy nhất: data/789club_all.json
- Chuẩn output JSON 1 dòng tiếng Việt thuần, id="HuyDaiXuVn", không dấu '#' ở phien.
"""
import asyncio
import json
import logging
import os
import threading
import time
from datetime import datetime, timezone

import requests
from flask import Blueprint, Flask, Response, request
from flask_cors import CORS

try:
    import websockets
except ImportError:
    websockets = None

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("club789")

bp = Blueprint("club789", __name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)

ALL_JSON_FILE = os.path.join(DATA_DIR, "789club_all.json")
SESSION_FILE = os.getenv("C789_SESSION_FILE", "").strip() or os.path.join(BASE_DIR, "789club_session.json")
API_ORIGIN = os.getenv("C789_API_ORIGIN", "https://api.atpman.net").rstrip("/")
ORIGIN = os.getenv("C789_ORIGIN", "https://play.789club.hamburg")

CREATOR_ID = "HuyDaiXuVn"
MAX_HISTORY = 100
DEFAULT_LIMIT = 10
TERMINAL_STATES = {"result", "showresults", "end", "ended", "finished", "settled"}

# ---------------------------------------------------------------------------
# 9 bàn C5 Live ẩn danh (không cần login/token)
# ---------------------------------------------------------------------------
C5_GAMES = [
    {
        "slug": "sicbo",
        "name": "Sicbo Live (C5)",
        "url": "wss://sicbo-api.streamingtp.com/ws?tableId=77783&gameId=sb_77783",
        "open": [{"code": 216, "type": "day", "date": "TODAY", "gameId": "sb_77783", "tableId": "77783"}],
        "dice": True,
        "is_sicbo": True,
    },
    {
        "slug": "taixiujp",
        "name": "Tài Xỉu Jackpot (C5)",
        "url": "wss://api.streamingtp.com/ws?gameId=sb_77782&tableId=77782",
        "open": [],
        "dice": True,
        "is_sicbo": False,
    },
    {
        "slug": "xocdia",
        "name": "Xóc Đĩa Live (C5)",
        "url": "wss://xocdia-api.streamingtp.com/ws?gameId=xd_77786&tableId=77786",
        "open": [{"code": 211, "gameId": "xd_77786", "tableId": "77786"}],
        "dice": False,
    },
    {
        "slug": "xocdiajp",
        "name": "Xóc Đĩa Jackpot (C5)",
        "url": "wss://xocdia-api.streamingtp.com/ws?tableId=77785&gameId=xd_77785",
        "open": [{"code": 211, "gameId": "xd_77785", "tableId": "77785"}],
        "dice": False,
    },
    {
        "slug": "rongho",
        "name": "Rồng Hổ Live (C5)",
        "url": "wss://dragon-api.streamingtp.com/ws?gameId=dt_314&tableId=314",
        "open": [],
        "dice": False,
    },
    {
        "slug": "baucua",
        "name": "Bầu Cua Live (C5)",
        "url": "wss://baucua-api.streamingtp.com/ws?tableId=77784&gameId=bc_77784",
        "open": [
            {"code": 211, "gameId": "bc_77784", "tableId": "77784"},
            {"code": 216, "type": "day", "date": "TODAY", "gameId": "bc_77784", "tableId": "77784"},
        ],
        "dice": False,
    },
    {
        "slug": "baccarat",
        "name": "Baccarat Live (C5)",
        "url": "wss://baccarat-api.streamingtp.com/ws?tableId=77778&gameId=bacca_77778",
        "open": [{"code": 216, "type": "day", "date": "TODAY", "gameId": "bacca_77778", "tableId": "77778"}],
        "dice": False,
    },
    {
        "slug": "baccaratlb",
        "name": "Baccarat Long Bảo (C5)",
        "url": "wss://api.streamingtp.com/ws?tableId=77779&gameId=bacca_77779",
        "open": [{"code": 216, "type": "day", "date": "TODAY", "gameId": "bacca_77779", "tableId": "77779"}],
        "dice": False,
    },
    {
        "slug": "roulette",
        "name": "Roulette Live (C5)",
        "url": "wss://roulette-bw-api.streamingtp.com/ws?tableId=77886&gameId=lctp_roulette_77886",
        "open": [
            {"code": 211, "gameId": "lctp_roulette_77886", "tableId": "77886"},
            {"code": 216, "type": "day", "date": "TODAY", "gameId": "lctp_roulette_77886", "tableId": "77886"},
        ],
        "dice": False,
    },
]

# ---------------------------------------------------------------------------
# 9 bàn WS 789Club (cần 789club_session.json)
# ---------------------------------------------------------------------------
WS_GAMES = [
    {"slug": "taixiu", "name": "Tài Xỉu", "url": "wss://ws-mini.atpman.net/websocket", "zone": "MiniGame", "plugin": "taixiuCommonPlugin", "token_query": True, "login_extra": {}, "ping_zone": "Simms", "sub": [{"cmd": 2100}], "result_cmds": (2106, 2116)},
    {"slug": "taixiulive", "name": "Tài Xỉu Live", "url": "wss://ws-taixiu-ls.atpman.net/websocket", "zone": "Livestream", "plugin": "TaiXiuLivestreamPlugin", "token_query": True, "login_extra": {"pid": 4, "subi": True}, "ping_zone": "Livestream", "sub": [{"cmd": 1950}], "result_cmds": (907, 1956)},
    {"slug": "sunphung", "name": "Sun Phụng (IronMan)", "url": "wss://ws-game.atpman.net/ironman", "zone": "XGame", "plugin": "SunPhungPlugin", "token_query": False, "login_extra": {"pid": 4, "subi": True, "slom": False}, "ping_zone": "XGame", "sub": [{"cmd": 1950}], "result_cmds": (907, 1956)},
    {"slug": "sunrong", "name": "Sun Rồng", "url": "wss://ws-game.atpman.net/dragonwheel", "zone": "XGame", "plugin": "DragonWheelPlugin", "token_query": True, "login_extra": {"pid": 4, "subi": True, "slom": False}, "ping_zone": "XGame", "sub": [{"cmd": 1950}], "result_cmds": (1956, 1962)},
    {"slug": "sunrongho", "name": "Sun Rồng Hổ", "url": "wss://ws-game.atpman.net/dragontiger", "zone": "ShakeDisk", "plugin": "DragonTigerPlugin", "token_query": True, "login_extra": {"pid": 4, "subi": True, "slom": False}, "ping_zone": "Simms", "sub": [{"cmd": 1950}], "result_cmds": (907, 1956)},
    {"slug": "xocdialive", "name": "Xóc Đĩa Live", "url": "wss://ws-xocdia-ls.atpman.net/websocket", "zone": "Livestream", "plugin": "ShakeDiskLivestreamPlugin", "token_query": True, "login_extra": {"pid": 4, "subi": True}, "ping_zone": "Livestream", "sub": [{"cmd": 1950}], "result_cmds": (907, 1956)},
    {"slug": "xocdiaconmuc", "name": "Xóc Đĩa Con Mực", "url": "wss://ws-xdcm.atpman.net/websocket", "zone": "ShakeDisk", "plugin": "SD_ConMucPlugin", "token_query": True, "login_extra": {"pid": 4, "subi": True}, "ping_zone": "Simms", "sub": [{"cmd": 1950}], "result_cmds": (907, 1956)},
    {"slug": "baucualocthu", "name": "Bầu Cua Lộc Thú", "url": "wss://ws-xdcm.atpman.net/websocket", "zone": "ShakeDisk", "plugin": "BauCuaPlugin", "token_query": True, "login_extra": {"pid": 4, "subi": True}, "ping_zone": "Simms", "sub": [{"cmd": 1950}], "result_cmds": (907, 1956)},
    {"slug": "baucua3d", "name": "Bầu Cua", "url": "wss://ws-card.atpman.net/websocket", "zone": "Simms", "plugin": "channelPlugin", "token_query": True, "login_extra": {"pid": 4, "subi": True}, "ping_zone": "Simms", "sub": [{"cmd": 307, "gid": 12, "aid": 1}], "join_room": True, "result_cmds": (1104,)},
]

C5_BY_SLUG = {g["slug"]: g for g in C5_GAMES}
WS_BY_SLUG = {g["slug"]: g for g in WS_GAMES}
ALL_SLUGS = [g["slug"] for g in C5_GAMES] + [g["slug"] for g in WS_GAMES]

SLUG_ALIAS = {
    "tx": "taixiu",
    "tai-xiu": "taixiu",
    "tai-xiu-live": "taixiulive",
    "sicbo-live": "sicbo",
    "taixiu-jackpot": "taixiujp",
    "xoc-dia": "xocdia",
    "xoc-dia-live": "xocdialive",
    "xoc-dia-con-muc": "xocdiaconmuc",
    "bau-cua": "baucua",
    "bau-cua-loc-thu": "baucualocthu",
    "rong-ho": "rongho",
}

_started = False
_store_lock = threading.Lock()
_session_lock = threading.Lock()
_store_data = {}  # {slug: [entries...]}

_c5_status = {g["slug"]: {"state": "init", "last_error": None, "last_update": None} for g in C5_GAMES}
_ws_status = {g["slug"]: {"state": "init", "last_error": None, "last_update": None} for g in WS_GAMES}
_auth_state = {"state": "init", "last_error": None, "last_update": None}


def _now_iso():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _clean_phien(raw):
    s = str(raw if raw is not None else "").strip().lstrip("#")
    return int(s) if s.isdigit() else s


def _json_response(data, status=200):
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return Response(payload, status=status, mimetype="application/json; charset=utf-8")


# ---------------------------------------------------------------------------
# Lưu trữ gộp tất cả JSON của 789Club vào 1 file data/789club_all.json
# ---------------------------------------------------------------------------
def _load_all_from_disk():
    global _store_data
    with _store_lock:
        if os.path.isfile(ALL_JSON_FILE):
            try:
                with open(ALL_JSON_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        _store_data = {k: (v if isinstance(v, list) else []) for k, v in data.items()}
                        return
            except Exception as e:
                logger.warning(f"⚠️ Không đọc được {ALL_JSON_FILE}: {e}")
        _store_data = {slug: [] for slug in ALL_SLUGS}


def _save_all_to_disk():
    tmp = f"{ALL_JSON_FILE}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_store_data, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, ALL_JSON_FILE)
    except Exception as e:
        logger.error(f"❌ Lỗi lưu {ALL_JSON_FILE}: {e}")


def _upsert_entries(slug, entries):
    if not entries:
        return 0
    with _store_lock:
        current = _store_data.get(slug, [])
        by_id = {}
        for row in current:
            if isinstance(row, dict) and row.get("phien") is not None:
                by_id[str(_clean_phien(row["phien"]))] = row
        added = 0
        for e in entries:
            sid = str(_clean_phien(e["phien"]))
            if sid not in by_id:
                added += 1
            by_id[sid] = e

        def sort_key(k):
            return (1, int(k)) if k.isdigit() else (0, k)

        merged = [by_id[k] for k in sorted(by_id.keys(), key=sort_key, reverse=True)[:MAX_HISTORY]]
        _store_data[slug] = merged
        _save_all_to_disk()
        return added


def _get_entries(slug, limit=DEFAULT_LIMIT):
    resolved = SLUG_ALIAS.get(slug.lower(), slug.lower())
    with _store_lock:
        rows = list(_store_data.get(resolved, [])[:limit])
    return rows


def _dice_entry(phien, d1, d2, d3, is_sicbo=False):
    d1, d2, d3 = int(d1), int(d2), int(d3)
    tong = d1 + d2 + d3
    ket_qua = "Tài" if tong >= 11 else "Xỉu"
    return {
        "phien": _clean_phien(phien),
        "xuc_xac_1": d1,
        "xuc_xac_2": d2,
        "xuc_xac_3": d3,
        "tong": tong,
        "ket_qua": ket_qua,
        "id": CREATOR_ID,
    }


def _generic_entry(phien, ket_qua):
    return {
        "phien": _clean_phien(phien),
        "ket_qua": ket_qua,
        "last_update": _now_iso(),
        "id": CREATOR_ID,
    }


# ---------------------------------------------------------------------------
# Quản lý session 789club_session.json (chỉ 789Club)
# ---------------------------------------------------------------------------
def _unwrap_auth(value):
    cur = value
    for _ in range(5):
        if not isinstance(cur, dict):
            break
        if cur.get("accessToken") and cur.get("info") and cur.get("signature"):
            return cur
        cur = cur.get("data")
    raise ValueError("Thiếu accessToken/info/signature trong 789club_session.json")


def _load_session():
    with _session_lock:
        if not os.path.isfile(SESSION_FILE):
            return None
        with open(SESSION_FILE, "r", encoding="utf-8") as f:
            return _unwrap_auth(json.load(f))


def _save_session(auth):
    tmp = f"{SESSION_FILE}.tmp"
    with _session_lock:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(auth, f, ensure_ascii=False, indent=2)
        os.replace(tmp, SESSION_FILE)


def _http_headers(token):
    return {
        "accept": "application/json, text/plain, */*",
        "accept-language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
        "authorization": token,
        "origin": ORIGIN,
        "referer": f"{ORIGIN}/",
        "user-agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
    }


def _refresh_session(auth, force=False):
    now_ms = int(time.time() * 1000)
    expire_in = int(auth.get("expireIn") or 0)
    if not force and expire_in > now_ms + 60_000:
        return auth, None

    token = auth.get("accessToken")
    headers = _http_headers(token)
    try:
        r = requests.get(f"{API_ORIGIN}/id?command=loginAccessToken", headers=headers, timeout=15)
        if r.status_code == 403:
            return auth, "403_FORBIDDEN"
        r.raise_for_status()
        new_auth = _unwrap_auth(r.json())
        _save_session(new_auth)
        return new_auth, None
    except requests.RequestException as e1:
        if getattr(getattr(e1, "response", None), "status_code", None) == 403:
            return auth, "403_FORBIDDEN"
        rt = auth.get("refreshToken") or (auth.get("info") or {}).get("refreshToken")
        if not rt:
            return auth, "expired_no_refresh"
        try:
            r1 = requests.get(
                f"{API_ORIGIN}/id",
                params={"command": "refreshToken", "refreshToken": rt},
                headers=headers,
                timeout=15,
            )
            if r1.status_code == 403:
                return auth, "403_FORBIDDEN"
            r1.raise_for_status()
            body = r1.json()
            new_access = (body.get("data") or {}).get("accessToken")
            if body.get("status") != 0 or not new_access:
                return auth, f"refresh_rejected:{body.get('status')}"
            r2 = requests.get(
                f"{API_ORIGIN}/id?command=loginAccessToken",
                headers=_http_headers(new_access),
                timeout=15,
            )
            if r2.status_code == 403:
                return auth, "403_FORBIDDEN"
            r2.raise_for_status()
            new_auth = _unwrap_auth(r2.json())
            _save_session(new_auth)
            return new_auth, None
        except requests.RequestException as e2:
            sc2 = getattr(getattr(e2, "response", None), "status_code", None)
            if sc2 == 403:
                return auth, "403_FORBIDDEN"
            return auth, f"http_error:{sc2 or 'network'}"


# ---------------------------------------------------------------------------
# Worker C5 Live (ẩn danh — chạy 9 bàn không cần token)
# ---------------------------------------------------------------------------
def _parse_c5_item(g, sid, result):
    if sid is None or result is None:
        return None
    if g.get("dice"):
        s = str(result).strip()
        if len(s) >= 3 and s[:3].isdigit():
            return _dice_entry(sid, int(s[0]), int(s[1]), int(s[2]), is_sicbo=bool(g.get("is_sicbo")))
        return None
    return _generic_entry(sid, result)


def _parse_c5_frame(g, frame):
    if not isinstance(frame, dict):
        return []
    code = frame.get("code")
    out = []
    if code == 100:
        for item in frame.get("history") or []:
            if isinstance(item, dict):
                e = _parse_c5_item(g, item.get("roundNumber") or item.get("roundId"), item.get("result"))
                if e:
                    out.append(e)
    elif code == 104:
        e = _parse_c5_item(g, frame.get("roundNumber") or frame.get("roundId"), frame.get("result"))
        if e:
            out.append(e)
    elif code == 101 and str(frame.get("state") or "").lower() in TERMINAL_STATES:
        e = _parse_c5_item(g, frame.get("roundNumber") or frame.get("roundId"), frame.get("result"))
        if e:
            out.append(e)
    return out


async def _c5_game_loop(g):
    slug = g["slug"]
    if websockets is None:
        _c5_status[slug] = {"state": "error", "last_error": "Thiếu thư viện websockets", "last_update": _now_iso()}
        return
    backoff = 3
    while True:
        try:
            _c5_status[slug] = {"state": "connecting", "last_error": None, "last_update": _now_iso()}
            async with websockets.connect(
                g["url"],
                additional_headers={"Origin": ORIGIN},
                ping_interval=20,
                ping_timeout=20,
                max_size=10 * 1024 * 1024,
            ) as ws:
                backoff = 3
                today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                for req in g["open"]:
                    payload = {k: (today if v == "TODAY" else v) for k, v in req.items()}
                    await ws.send(json.dumps(payload))
                _c5_status[slug] = {"state": "streaming", "last_error": None, "last_update": _now_iso()}
                logger.info(f"✅ [789Club-C5:{slug}] Đã kết nối {g['name']}")
                async for raw in ws:
                    try:
                        frame = json.loads(raw)
                        entries = _parse_c5_frame(g, frame)
                        if entries:
                            _upsert_entries(slug, entries)
                            _c5_status[slug] = {"state": "streaming", "last_error": None, "last_update": _now_iso()}
                    except Exception:
                        continue
        except Exception as e:
            _c5_status[slug] = {"state": "reconnecting", "last_error": str(e), "last_update": _now_iso()}
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)


# ---------------------------------------------------------------------------
# Worker WS 789Club (9 bàn cần session)
# ---------------------------------------------------------------------------
def _extract_ws_entries(g, payload):
    out = []
    if not isinstance(payload, dict):
        return out
    if isinstance(payload.get("htr"), list):
        for item in payload["htr"]:
            if isinstance(item, dict) and all(item.get(k) is not None for k in ("d1", "d2", "d3", "sid")):
                out.append(_dice_entry(item["sid"], item["d1"], item["d2"], item["d3"]))
    cmd = payload.get("cmd")
    if cmd in g.get("result_cmds", ()):
        sid = payload.get("sid") or payload.get("sessionId")
        if sid is not None and all(payload.get(k) is not None for k in ("d1", "d2", "d3")):
            out.append(_dice_entry(sid, payload["d1"], payload["d2"], payload["d3"]))
        elif sid is not None:
            res = payload.get("rs") or payload.get("result") or payload.get("r")
            if res is not None:
                out.append(_generic_entry(sid, res))
    return out


async def _ws_ping_task(ws, stop_event, ping_zone):
    seq = 0
    while not stop_event.is_set():
        await asyncio.sleep(5)
        if stop_event.is_set():
            break
        seq += 1
        try:
            await ws.send(json.dumps([7, ping_zone, seq, 0]))
        except Exception:
            break


async def _ws_game_loop(g, shared_auth_box):
    slug = g["slug"]
    if websockets is None:
        _ws_status[slug] = {"state": "error", "last_error": "Thiếu thư viện websockets", "last_update": _now_iso()}
        return

    backoff = 10
    while True:
        auth = shared_auth_box.get("auth")
        warn_code = shared_auth_box.get("warn")
        if not auth:
            _ws_status[slug] = {"state": "no_session", "last_error": "Thiếu 789club_session.json", "last_update": _now_iso()}
            await asyncio.sleep(30)
            continue

        ws_token = auth.get("wsToken") or (auth.get("info") or {}).get("wsToken")
        info = auth.get("info") or {}
        signature = auth.get("signature") or ""
        if not ws_token:
            _ws_status[slug] = {"state": "no_wstoken", "last_error": "Session thiếu wsToken", "last_update": _now_iso()}
            await asyncio.sleep(60)
            continue

        url = f"{g['url']}?token={ws_token}" if g.get("token_query") else g["url"]
        try:
            async with websockets.connect(
                url,
                additional_headers={"Origin": ORIGIN},
                ping_interval=None,
                max_size=10 * 1024 * 1024,
            ) as ws:
                backoff = 10
                opts = {"info": json.dumps(info), "signature": signature, **g.get("login_extra", {})}
                await ws.send(json.dumps([1, g["zone"], "", "", opts]))

                stop_ping = asyncio.Event()
                ping_task = None
                try:
                    async for raw in ws:
                        try:
                            frame = json.loads(raw)
                        except Exception:
                            continue
                        if isinstance(frame, list) and frame:
                            if frame[0] == 1:
                                if len(frame) > 1 and frame[1] is True:
                                    for sub in g["sub"]:
                                        await ws.send(json.dumps([6, g["zone"], g["plugin"], sub]))
                                    _ws_status[slug] = {"state": "streaming", "last_error": None, "last_update": _now_iso()}
                                    if ping_task is None:
                                        ping_task = asyncio.create_task(_ws_ping_task(ws, stop_ping, g["ping_zone"]))
                                else:
                                    msg = "Session hết hạn & /id bị 403" if warn_code == "403_FORBIDDEN" else "Token bị từ chối"
                                    _ws_status[slug] = {"state": "auth_failed", "last_error": msg, "last_update": _now_iso()}
                                    await asyncio.sleep(300 if warn_code == "403_FORBIDDEN" else 30)
                                    break
                            elif frame[0] == 2:
                                _ws_status[slug] = {"state": "logged_out", "last_error": "Server kết thúc phiên", "last_update": _now_iso()}
                                await asyncio.sleep(30)
                                break
                            elif g.get("join_room") and frame[0] == 5 and len(frame) > 1 and isinstance(frame[1], dict) and frame[1].get("cmd") == 307 and frame[1].get("ri"):
                                ri = frame[1]["ri"]
                                await ws.send(json.dumps([3, g["zone"], ri.get("rid"), ri.get("pwd") or ""]))
                            elif len(frame) > 1 and isinstance(frame[1], dict):
                                entries = _extract_ws_entries(g, frame[1])
                                if entries:
                                    _upsert_entries(slug, entries)
                                    _ws_status[slug] = {"state": "streaming", "last_error": None, "last_update": _now_iso()}
                finally:
                    stop_ping.set()
                    if ping_task:
                        ping_task.cancel()
        except Exception as e:
            _ws_status[slug] = {"state": "reconnecting", "last_error": str(e), "last_update": _now_iso()}
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 120)


async def _supervisor():
    global _auth_state
    shared_auth_box = {"auth": None, "warn": None}
    tasks_started = False
    while True:
        try:
            auth = _load_session()
            if not auth:
                _auth_state = {"state": "no_session", "last_error": "Thiếu 789club_session.json", "last_update": _now_iso()}
                await asyncio.sleep(60)
                continue
            auth, warn = await asyncio.to_thread(_refresh_session, auth, False)
            shared_auth_box["auth"] = auth
            shared_auth_box["warn"] = warn
            if warn == "403_FORBIDDEN":
                _auth_state = {"state": "auth_403", "last_error": "789Club /id bị 403. 9 bàn C5 Live vẫn chạy bình thường.", "last_update": _now_iso()}
                logger.warning("⚠️ [789Club] /id trả 403. Tạm nghỉ 5 phút. 9 bàn C5 Live vẫn chạy bình thường!")
            elif warn:
                _auth_state = {"state": "auth_warn", "last_error": warn, "last_update": _now_iso()}
            else:
                _auth_state = {"state": "ok", "last_error": None, "last_update": _now_iso()}

            if not tasks_started:
                tasks_started = True
                for g in WS_GAMES:
                    asyncio.create_task(_ws_game_loop(g, shared_auth_box))
        except Exception as e:
            _auth_state = {"state": "error", "last_error": str(e), "last_update": _now_iso()}
        await asyncio.sleep(300)


def _run_async(coro_fn):
    def runner():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(coro_fn())
        finally:
            loop.close()
    threading.Thread(target=runner, daemon=True).start()


def start_background():
    global _started
    if _started:
        return
    _started = True
    _load_all_from_disk()
    for g in C5_GAMES:
        _run_async(lambda game=g: _c5_game_loop(game))
    _run_async(_supervisor)


# ---------------------------------------------------------------------------
# API Routes — CHỈ 789Club
# ---------------------------------------------------------------------------
def _limit():
    return max(1, min(request.args.get("limit", DEFAULT_LIMIT, type=int), MAX_HISTORY))


@bp.route("/789club/api/games", methods=["GET"])
def list_games():
    return _json_response({
        "c5_live_no_token": [
            {"slug": g["slug"], "name": g["name"], "endpoint": f"/789club/api/{g['slug']}", "status": _c5_status[g["slug"]]}
            for g in C5_GAMES
        ],
        "ws_games": [
            {"slug": g["slug"], "name": g["name"], "endpoint": f"/789club/api/{g['slug']}", "status": _ws_status[g["slug"]]}
            for g in WS_GAMES
        ],
    })


@bp.route("/789club/api/status", methods=["GET"])
def get_status():
    return _json_response({"auth": _auth_state, "c5_live": _c5_status, "ws": _ws_status})


@bp.route("/789club/api/all", methods=["GET"])
def get_all_games():
    lim = _limit()
    with _store_lock:
        payload = {slug: list(_store_data.get(slug, [])[:lim]) for slug in ALL_SLUGS}
    return _json_response(payload)


@bp.route("/789club/api/tx", methods=["GET"])
def get_tx_alias():
    return _json_response(_get_entries("taixiu", limit=_limit()))


@bp.route("/789club/api/<slug>", methods=["GET"])
def get_game_by_slug(slug):
    return _json_response(_get_entries(slug, limit=_limit()))


@bp.route("/789club/api/<slug>/history/<int:n>", methods=["GET"])
def get_game_history_n(slug, n):
    lim = max(1, min(n, MAX_HISTORY))
    return _json_response(_get_entries(slug, limit=lim))


if __name__ == "__main__":
    app = Flask(__name__)
    CORS(app)
    app.register_blueprint(bp)

    @app.route("/", methods=["GET"])
    def home():
        return _json_response({
            "service": "789Club ALL-IN-ONE API",
            "data_file": "data/789club_all.json",
            "c5_live_games": [g["slug"] for g in C5_GAMES],
            "ws_games": [g["slug"] for g in WS_GAMES],
            "endpoints": [
                "/789club/api/games",
                "/789club/api/status",
                "/789club/api/all?limit=10",
                "/789club/api/tx",
                "/789club/api/<slug>",
            ],
        })

    start_background()
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5020)), debug=False)
