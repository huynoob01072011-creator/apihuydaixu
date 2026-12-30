"""
club789.py — Gộp toàn bộ logic 789Club (c789-url, http, login, session, ws-client)
vào 1 file Python duy nhất, CHỈ lấy Tài Xỉu 789Club (789-tai-xiu).
- Auto-login /id bằng command=loginWebHash (MD5 hash + persistent deviceId)
  từ 789club_account.json hoặc env C789_USERNAME / C789_PASSWORD.
- Auto-refresh bằng loginAccessToken / refreshToken, lưu tại 789club_session.json.
- Kết nối WS wss://ws-mini.atpman.net/websocket (MiniGame / taixiuCommonPlugin / cmd 2100).
- Lưu lịch sử vào 789club_tx.json (tối đa 100 phiên, mặc định trả 10 phiên mới nhất).
- Chuẩn JSON 1 dòng tiếng Việt thuần, id="HuyDaiXuVn", không dấu '#' ở phien.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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

BASE_DIR = Path(__file__).resolve().parent
DATA_FILE = BASE_DIR / "789club_tx.json"
ACCOUNT_FILE = Path(os.environ.get("C789_ACCOUNT_FILE", str(BASE_DIR / "789club_account.json")))
SESSION_FILE = Path(os.environ.get("C789_SESSION_FILE", str(BASE_DIR / "789club_session.json")))
DEVICE_FILE = Path(f"{SESSION_FILE}.device")

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/158.0.0.0 Safari/537.36"
)

# ===================== C789 URL CONFIG (từ c789-url.js) =====================
DEFAULT_C789_URL = "https://play.789club.hamburg"
DEFAULT_API_ORIGIN = "https://api.atpman.net"
DEFAULT_LOGIN_SECRET = "YICQFXSBCASEMZWKJBQH"
DEFAULT_BRAND = "789.club"
DEFAULT_PLATFORM_ID = 4


def normalize_c789_url(value: str, fallback: str = DEFAULT_C789_URL) -> str:
    raw = str(value or fallback).strip()
    if not raw:
        raw = fallback
    if not re.match(r"^https?://", raw, re.IGNORECASE):
        raw = f"https://{raw}"
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        parsed = urllib.parse.urlsplit(fallback)
    return f"{parsed.scheme}://{parsed.netloc}"


def c789_origin() -> str:
    return normalize_c789_url(os.environ.get("C789_URL", DEFAULT_C789_URL), DEFAULT_C789_URL)


def c789_api_origin() -> str:
    return normalize_c789_url(os.environ.get("C789_API_ORIGIN", DEFAULT_API_ORIGIN), DEFAULT_API_ORIGIN)


WS_URL = os.environ.get("C789_WS_URL", "wss://ws-mini.atpman.net/websocket")
ZONE = "MiniGame"
PING_ZONE = "Simms"
PLUGIN = "taixiuCommonPlugin"
SUB_CMD = 2100
SNAPSHOT_CMDS = (2100, 2105, 2107, 2110, 2111)
RESULT_CMDS = (2106, 2116)

CREATOR_ID = "HuyDaiXuVn"
MAX_HISTORY = 100
DEFAULT_LIMIT = 10

_history_lock = threading.Lock()
_tx_history: List[Dict[str, Any]] = []
_seen_sessions: set = set()
_started = False
_stop_event = threading.Event()
_status: Dict[str, Any] = {
    "game": "789-tai-xiu",
    "name": "789Club Tài Xỉu",
    "status": "init",
    "error": None,
    "updated_at": None,
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _clean_phien(raw: Any) -> Any:
    s = str(raw if raw is not None else "").strip().lstrip("#")
    return int(s) if s.isdigit() else s


def _json_response(data: Any, status: int = 200) -> Response:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return Response(payload, status=status, mimetype="application/json; charset=utf-8")


def _set_status(status: str, error: Optional[str] = None) -> None:
    _status["status"] = status
    _status["error"] = error
    _status["updated_at"] = _now_iso()


# ===================== HTTP & LOGIN (từ http.js + login.js + session.js) =====================

def _unwrap_auth(val: Any) -> Optional[Dict[str, Any]]:
    cur = val
    for _ in range(5):
        if not isinstance(cur, dict):
            return None
        if cur.get("accessToken") and cur.get("info") and cur.get("signature"):
            return cur
        cur = cur.get("data")
    return None


def _get_device_id() -> str:
    try:
        if DEVICE_FILE.exists():
            val = DEVICE_FILE.read_text(encoding="utf-8").strip()
            if val:
                return val
    except Exception:
        pass
    raw = base64.b64encode(os.urandom(15)).decode("ascii")
    val = re.sub(r"[^a-zA-Z0-9]", "", raw)[:20]
    try:
        DEVICE_FILE.parent.mkdir(parents=True, exist_ok=True)
        DEVICE_FILE.write_text(val, encoding="utf-8")
    except Exception:
        pass
    return val


def _login_hash(username: str, password: str, platform_id: int, device_id: str, timestamp: str, secret: str) -> str:
    text = f"{username}{password}{platform_id}{device_id}{timestamp}{secret}"
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def _load_account() -> Tuple[str, str]:
    u = os.environ.get("C789_USERNAME", "").strip()
    p = os.environ.get("C789_PASSWORD", "").strip()
    if u and p:
        return u, p
    if ACCOUNT_FILE.exists():
        try:
            data = json.loads(ACCOUNT_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                u = str(data.get("username") or "").strip()
                p = str(data.get("password") or "").strip()
                if u and p:
                    return u, p
        except Exception as exc:
            logger.warning("⚠️ [789Club] Không đọc được %s: %s", ACCOUNT_FILE.name, exc)
    return "", ""


class C789Session:
    """Quản lý session 789Club đầy đủ: load, auto-refresh, và auto loginWebHash."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.auth: Optional[Dict[str, Any]] = None
        self._load()

    def _headers(self, token: str = "") -> Dict[str, str]:
        origin = c789_origin()
        h = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
            "Origin": origin,
            "Referer": f"{origin}/",
            "User-Agent": USER_AGENT,
        }
        if token:
            h["Authorization"] = token
        return h

    def _load(self) -> None:
        if SESSION_FILE.exists():
            try:
                raw = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
                self.auth = _unwrap_auth(raw)
            except Exception as exc:
                logger.warning("⚠️ [789Club] Không đọc được %s: %s", SESSION_FILE.name, exc)

    def _save(self) -> None:
        if not self.auth:
            return
        try:
            SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = SESSION_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.auth, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, SESSION_FILE)
        except Exception as exc:
            logger.warning("⚠️ [789Club] Không lưu được %s: %s", SESSION_FILE.name, exc)

    @property
    def token(self) -> str:
        env_tok = os.environ.get("C789_ACCESS_TOKEN", "").strip()
        if env_tok:
            return env_tok
        return str((self.auth or {}).get("accessToken") or "")

    @property
    def ws_token(self) -> str:
        a = self.auth or {}
        info = a.get("info") if isinstance(a.get("info"), dict) else {}
        return str(a.get("wsToken") or info.get("wsToken") or self.token)

    def login_options(self) -> Dict[str, Any]:
        a = self.auth or {}
        return {
            "info": json.dumps(a.get("info") or {}, separators=(",", ":"), ensure_ascii=False),
            "signature": str(a.get("signature") or ""),
        }

    def http_login(self) -> bool:
        username, password = _load_account()
        if not username or not password:
            return False
        api_origin = c789_api_origin()
        device_id = os.environ.get("C789_DEVICE_ID", "").strip() or _get_device_id()
        platform_id = int(os.environ.get("C789_PLATFORM_ID", str(DEFAULT_PLATFORM_ID)) or DEFAULT_PLATFORM_ID)
        brand = os.environ.get("C789_BRAND", DEFAULT_BRAND).strip() or DEFAULT_BRAND
        secret = os.environ.get("C789_LOGIN_SECRET", DEFAULT_LOGIN_SECRET).strip() or DEFAULT_LOGIN_SECRET
        timestamp = str(int(time.time() * 1000))
        payload = {
            "command": "loginWebHash",
            "username": username,
            "password": password,
            "platformId": platform_id,
            "advId": "",
            "deviceId": device_id,
            "hash": _login_hash(username, password, platform_id, device_id, timestamp, secret),
            "brand": brand,
            "sessionId": "",
            "timestamp": timestamp,
        }
        headers = self._headers()
        headers["Content-Type"] = "application/json; charset=UTF-8"
        try:
            r = requests.post(f"{api_origin}/id", json=payload, headers=headers, timeout=20)
            if not r.ok:
                logger.warning("⚠️ [789Club] loginWebHash HTTP %d", r.status_code)
                return False
            data = r.json()
            status = data.get("status") if isinstance(data, dict) else None
            if status is not None and int(status) != 0:
                msg = (data.get("data") or {}).get("message") or data.get("message") or f"status={status}"
                logger.warning("⚠️ [789Club] loginWebHash từ chối: %s", msg)
                return False
            unwrapped = _unwrap_auth(data)
            if unwrapped:
                self.auth = unwrapped
                self._save()
                logger.info("✅ [789Club] Đăng nhập loginWebHash thành công.")
                return True
        except Exception as exc:
            logger.warning("⚠️ [789Club] Lỗi loginWebHash: %s", exc)
        return False

    def refresh(self, force: bool = False) -> bool:
        with self._lock:
            if not self.auth:
                self._load()
            exp = int((self.auth or {}).get("expireIn") or 0)
            now_ms = int(time.time() * 1000)
            if not force and self.auth and exp > now_ms + 60_000:
                return True

            api_origin = c789_api_origin()
            # 1) Thử loginAccessToken
            if self.token:
                try:
                    r = requests.get(
                        f"{api_origin}/id?command=loginAccessToken",
                        headers=self._headers(self.token),
                        timeout=20,
                    )
                    if r.ok:
                        unwrapped = _unwrap_auth(r.json())
                        if unwrapped:
                            self.auth = unwrapped
                            self._save()
                            return True
                except Exception:
                    pass

            # 2) Thử refreshToken
            rt = (self.auth or {}).get("refreshToken") or (
                ((self.auth or {}).get("info") or {}).get("refreshToken")
                if isinstance((self.auth or {}).get("info"), dict)
                else ""
            )
            if rt:
                try:
                    url = f"{api_origin}/id?command=refreshToken&refreshToken={urllib.parse.quote(str(rt))}"
                    r = requests.get(url, headers=self._headers(self.token), timeout=20)
                    if r.ok:
                        body = r.json()
                        new_tok = (body.get("data") or {}).get("accessToken") if isinstance(body, dict) else None
                        if new_tok:
                            r2 = requests.get(
                                f"{api_origin}/id?command=loginAccessToken",
                                headers=self._headers(new_tok),
                                timeout=20,
                            )
                            if r2.ok:
                                unwrapped = _unwrap_auth(r2.json())
                                if unwrapped:
                                    self.auth = unwrapped
                                    self._save()
                                    return True
                except Exception:
                    pass

            # 3) Cuối cùng thử loginWebHash từ 789club_account.json / env
            if self.http_login():
                return True

            return bool(self.auth and self.ws_token)


SESSION = C789Session()


# ===================== LƯU TRỮ LỊCH SỬ =====================

def _load_history() -> None:
    global _tx_history, _seen_sessions
    if not DATA_FILE.exists():
        return
    try:
        rows = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        if isinstance(rows, list):
            with _history_lock:
                _tx_history = rows[:MAX_HISTORY]
                _seen_sessions = {
                    str(_clean_phien(r.get("phien")))
                    for r in _tx_history
                    if isinstance(r, dict) and r.get("phien") is not None
                }
    except Exception as exc:
        logger.warning("⚠️ [789Club] Không đọc được %s: %s", DATA_FILE.name, exc)


def _save_history() -> None:
    try:
        tmp = DATA_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_tx_history, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, DATA_FILE)
    except Exception as exc:
        logger.error("❌ [789Club] Lỗi lưu %s: %s", DATA_FILE.name, exc)


def _record_row(phien: Any, d1: int, d2: int, d3: int) -> bool:
    clean_p = _clean_phien(phien)
    key = str(clean_p)
    if not key:
        return False
    d1, d2, d3 = int(d1), int(d2), int(d3)
    tong = d1 + d2 + d3
    ket_qua = "Tài" if tong >= 11 else "Xỉu"

    with _history_lock:
        if key in _seen_sessions:
            return False
        _seen_sessions.add(key)
        if len(_seen_sessions) > 1000:
            _seen_sessions.clear()
            _seen_sessions.update(str(_clean_phien(r.get("phien"))) for r in _tx_history[:MAX_HISTORY])
            _seen_sessions.add(key)

        entry = {
            "phien": clean_p,
            "xuc_xac_1": d1,
            "xuc_xac_2": d2,
            "xuc_xac_3": d3,
            "tong": tong,
            "ket_qua": ket_qua,
            "id": CREATOR_ID,
        }
        _tx_history.insert(0, entry)
        _tx_history.sort(
            key=lambda x: int(x["phien"]) if str(x.get("phien", "")).isdigit() else 0,
            reverse=True,
        )
        del _tx_history[MAX_HISTORY:]
        _save_history()

    logger.info(
        "[🎲7️⃣8️⃣9️⃣] [789CLUB-TX] Phiên %s - %d-%d-%d ➜ tổng: %d, kết quả: %s (%s)",
        clean_p, d1, d2, d3, tong, ket_qua, datetime.now().strftime("%H:%M:%S"),
    )
    return True


def _extract_dice(obj: Any) -> Optional[Tuple[Any, int, int, int]]:
    if not isinstance(obj, dict):
        return None
    phien = obj.get("sid") or obj.get("phien") or obj.get("session") or obj.get("sessionId")
    d1, d2, d3 = obj.get("d1"), obj.get("d2"), obj.get("d3")
    if phien is not None and d1 is not None and d2 is not None and d3 is not None:
        try:
            return (phien, int(d1), int(d2), int(d3))
        except (TypeError, ValueError):
            pass
    arr = obj.get("dices") or obj.get("dice") or obj.get("xuc_xac") or obj.get("rs")
    if phien is not None and isinstance(arr, list) and len(arr) == 3:
        try:
            return (phien, int(arr[0]), int(arr[1]), int(arr[2]))
        except (TypeError, ValueError):
            pass
    return None


# ===================== WEBSOCKET CLIENT (từ ws-client.js) =====================

async def _run_tx_loop() -> None:
    if websockets is None:
        _set_status("error", "Thiếu thư viện websockets")
        return

    while not _stop_event.is_set():
        try:
            if not SESSION.refresh():
                _set_status("waiting_session", f"Cần {ACCOUNT_FILE.name} hoặc {SESSION_FILE.name}")
                await asyncio.sleep(30)
                continue

            target = WS_URL
            if SESSION.ws_token:
                target = f"{WS_URL}{'&' if '?' in WS_URL else '?'}token={urllib.parse.quote(SESSION.ws_token)}"

            _set_status("connecting")
            async with websockets.connect(
                target,
                additional_headers={"Origin": c789_origin(), "User-Agent": USER_AGENT},
                max_size=10 * 1024 * 1024,
                open_timeout=20,
            ) as ws:
                login_frame = [1, ZONE, "", "", SESSION.login_options()]
                await ws.send(json.dumps(login_frame, separators=(",", ":")))
                logged_in = False
                ping_idx = 0

                async def pinger() -> None:
                    nonlocal ping_idx
                    while not _stop_event.is_set():
                        await asyncio.sleep(5)
                        if logged_in:
                            ping_idx += 1
                            try:
                                await ws.send(json.dumps([7, PING_ZONE, ping_idx, 0]))
                            except Exception:
                                break

                pt = asyncio.create_task(pinger())
                try:
                    async for msg in ws:
                        if _stop_event.is_set():
                            break
                        try:
                            frame = json.loads(msg) if isinstance(msg, str) else None
                        except Exception:
                            continue
                        if not isinstance(frame, list) or len(frame) < 2:
                            continue

                        if frame[0] == 1:
                            if frame[1] is True:
                                logged_in = True
                                _set_status("connected")
                                await ws.send(json.dumps([6, ZONE, PLUGIN, {"cmd": SUB_CMD}]))
                                logger.info("✅ [789Club-TX] Đã đăng nhập & đăng ký cmd %d.", SUB_CMD)
                            else:
                                _set_status("auth_retry", "Token bị từ chối, thử refresh/login lại")
                                SESSION.refresh(force=True)
                                await asyncio.sleep(30)
                                break
                        elif frame[0] in (5, 6) and isinstance(frame[1], dict):
                            payload = frame[1]
                            if isinstance(payload.get("htr"), list):
                                for item in payload["htr"]:
                                    ex = _extract_dice(item)
                                    if ex:
                                        _record_row(*ex)
                            cmd = payload.get("cmd")
                            if cmd in RESULT_CMDS or cmd in SNAPSHOT_CMDS:
                                ex = _extract_dice(payload)
                                if ex:
                                    _record_row(*ex)
                finally:
                    pt.cancel()
        except Exception as exc:
            _set_status("error", str(exc)[:180])
            logger.error("❌ [789Club-TX] %s", str(exc)[:180])
        await asyncio.sleep(10)


def _worker() -> None:
    try:
        asyncio.run(_run_tx_loop())
    except Exception as exc:
        logger.error("[789Club-TX] Worker lỗi: %s", exc)


def start_background() -> None:
    global _started
    if _started:
        return
    _started = True
    _load_history()
    _stop_event.clear()
    threading.Thread(target=_worker, name="C789TxWorker", daemon=True).start()
    logger.info("✅ Đã khởi động worker 789Club Tài Xỉu.")


# ===================== FLASK ROUTES =====================

@bp.route("/789club/api/tx", methods=["GET"])
def get_tx():
    """Trả về 10 phiên 789Club Tài Xỉu mới nhất dạng JSON 1 dòng tiếng Việt thuần."""
    lim = max(1, min(request.args.get("limit", DEFAULT_LIMIT, type=int), MAX_HISTORY))
    with _history_lock:
        return _json_response(_tx_history[:lim])


@bp.route("/789club/api/tx/history/<int:n>", methods=["GET"])
def get_tx_history_n(n: int):
    lim = max(1, min(n, MAX_HISTORY))
    with _history_lock:
        return _json_response(_tx_history[:lim])


@bp.route("/789club/api/status", methods=["GET"])
def get_status():
    return _json_response(dict(_status))


if __name__ == "__main__":
    app = Flask(__name__)
    CORS(app)
    app.register_blueprint(bp)
    start_background()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5020)), debug=False)
