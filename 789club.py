"""
789club.py — Gộp TOÀN BỘ module 789Club từ apitestgop.zip vào 1 file Python duy nhất
(không rút gọn, gồm cả JSON account / session / device / seed lịch sử):
  - c789-url.js      : cấu hình & chuẩn hóa domain C789_URL / C789_API_ORIGIN
  - redact.js        : ẩn dữ liệu nhạy cảm khi ghi log
  - http.js          : GET/POST JSON, postForm, unwrapAuthentication
  - accounts.js      : đọc account hỗ trợ cả {"accounts":[...]} lẫn {"username","password"} và env
  - login.js         : loginWebHash (MD5 hash + persistent deviceId)
  - session.js       : load / save / auto-refresh (loginAccessToken -> refreshToken -> loginWebHash)
  - normalize.js     : extractPayload, classify, sessionId, historyLists
  - result-json.js   : extractTaixiu (resultDice, dr, lastGameResults.diceResult.dices, d1/d2/d3, string)
  - ws-client.js     : WebSocket wss://ws-mini.atpman.net/websocket (MiniGame / taixiuCommonPlugin / cmd 2100)
  - Chỉ thu thập bàn 789-tai-xiu, chuẩn JSON 1 dòng tiếng Việt thuần, id="HuyDaiXuVn", không '#' ở phien.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import inspect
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
logger = logging.getLogger("789club")

bp = Blueprint("789club", __name__)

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

# ===================== EMBEDDED JSON TỪ apitestgop.zip =====================
EMBEDDED_ACCOUNT_JSON = {'accounts': [{'username': 'qqaassdd', 'password': '111222333L'}]}

EMBEDDED_SESSION_JSON = { 'accessToken': 'b6fa7c9c03854ffeaaa35824ccec60f2',
  'refreshToken': '36f5b75c08b24f7fa78821e3bf7d288f.144a3efc2d944e33b39e7b65c73ff1f8',
  'expireIn': 1798359740385,
  'info': { 'ipAddress': '2401:d800:2719:3233:5160:d0c9:79e7:93fa',
            'wsToken': 'eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJnZW5kZXIiOjAsImNhblZpZXdTdGF0IjpmYWxzZSwiZGlzcGxheU5hbWUiOiJkZnl1dmdzYmFobmoiLCJib3QiOjAsImlzTWVyY2hhbnQiOmZhbHNlLCJ2ZXJpZmllZEJhbmtBY2NvdW50IjpmYWxzZSwicGxheUV2ZW50TG9iYnkiOmZhbHNlLCJjdXN0b21lcklkIjo3Mzc3NjIwNCwiYWZmSWQiOiI3ODkiLCJiYW5uZWQiOmZhbHNlLCJicmFuZCI6Ijc4OS5jbHViIiwiZW1haWwiOiIiLCJ0aW1lc3RhbXAiOjE3OTgzNTg1NDAzODUsImxvY2tHYW1lcyI6W10sImFtb3VudCI6MCwibG9ja0NoYXQiOmZhbHNlLCJwaG9uZVZlcmlmaWVkIjpmYWxzZSwiaXBBZGRyZXNzIjoiMjQwMTpkODAwOjI3MTk6MzIzMzo1MTYwOmQwYzk6NzllNzo5M2ZhIiwibXV0ZSI6ZmFsc2UsImF2YXRhciI6Imh0dHBzOi8vYXBpLnhldWkuaW8vaW1hZ2VzL2F2YXRhci9hdmF0YXJfMjAucG5nIiwicGxhdGZvcm1JZCI6NCwidXNlcklkIjoiMmE3YmJlYzUtZmJiZC00MzNhLWE3NzQtYTZmMjc3ZDc2YzEwIiwiZW1haWxWZXJpZmllZCI6bnVsbCwicmVnVGltZSI6MTc5NjkwNzE5MjQ1MCwicGhvbmUiOiIiLCJkZXBvc2l0IjpmYWxzZSwidXNlcm5hbWUiOiJTOF9xcWFhc3NkZCJ9.hU_8Ba_dwyb6eq6gjXyadP0PVVXQRZ-zr04kgQvuvaE',
            'locale': 'vi',
            'userId': '2a7bbec5-fbbd-433a-a774-a6f277d76c10',
            'username': 'S8_qqaassdd',
            'timestamp': 1798358540385,
            'refreshToken': '36f5b75c08b24f7fa78821e3bf7d288f.144a3efc2d944e33b39e7b65c73ff1f8'},
  'signature': '05E04BC409491AC68D06C6D1B47C52CFA43F7C0968966D587606C0798CB2437BA25B995AD2DAD6EC99D1AE12C3453FC4B747059139B539A20465DFEB69AFE5300161F9DF8686E04E673B80E3B77C9E75621C1C996E424B38B127EC1403BE4915E6709556710C36F2134B06168A823041457323031F6E542D68183EB682F41D88',
  'wsToken': 'eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJnZW5kZXIiOjAsImNhblZpZXdTdGF0IjpmYWxzZSwiZGlzcGxheU5hbWUiOiJkZnl1dmdzYmFobmoiLCJib3QiOjAsImlzTWVyY2hhbnQiOmZhbHNlLCJ2ZXJpZmllZEJhbmtBY2NvdW50IjpmYWxzZSwicGxheUV2ZW50TG9iYnkiOmZhbHNlLCJjdXN0b21lcklkIjo3Mzc3NjIwNCwiYWZmSWQiOiI3ODkiLCJiYW5uZWQiOmZhbHNlLCJicmFuZCI6Ijc4OS5jbHViIiwiZW1haWwiOiIiLCJ0aW1lc3RhbXAiOjE3OTgzNTg1NDAzODUsImxvY2tHYW1lcyI6W10sImFtb3VudCI6MCwibG9ja0NoYXQiOmZhbHNlLCJwaG9uZVZlcmlmaWVkIjpmYWxzZSwiaXBBZGRyZXNzIjoiMjQwMTpkODAwOjI3MTk6MzIzMzo1MTYwOmQwYzk6NzllNzo5M2ZhIiwibXV0ZSI6ZmFsc2UsImF2YXRhciI6Imh0dHBzOi8vYXBpLnhldWkuaW8vaW1hZ2VzL2F2YXRhci9hdmF0YXJfMjAucG5nIiwicGxhdGZvcm1JZCI6NCwidXNlcklkIjoiMmE3YmJlYzUtZmJiZC00MzNhLWE3NzQtYTZmMjc3ZDc2YzEwIiwiZW1haWxWZXJpZmllZCI6bnVsbCwicmVnVGltZSI6MTc5NjkwNzE5MjQ1MCwicGhvbmUiOiIiLCJkZXBvc2l0IjpmYWxzZSwidXNlcm5hbWUiOiJTOF9xcWFhc3NkZCJ9.hU_8Ba_dwyb6eq6gjXyadP0PVVXQRZ-zr04kgQvuvaE',
  'message': 'Thành công'}

EMBEDDED_DEVICE_ID = 'aywgPc97q4PpTBVWb0g'

EMBEDDED_SEED_TX_JSON = { 'result': {'message': 'OK', 'ok': True, 'responseCode': '00'},
  'key': '789-tai-xiu',
  'name': '789 Tài Xỉu',
  'status': 'stopped',
  'session': 3265235,
  'd1': 1,
  'd2': 1,
  'd3': 3,
  'total': 5,
  'outcome': 'Xỉu',
  'chain': 'TXTTTTTTXTXTTXX',
  'at': '2026-12-27T08:02:35.448Z'}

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


# ===================== CẤU HÌNH BÀN 789-tai-xiu (từ games.js) =====================
GAME_CONFIG: Dict[str, Any] = {
    "adapter": "ws",
    "encoding": "json",
    "tokenQuery": True,
    "loginExtra": {},
    "pingZone": "Simms",
    "historyCommands": [],
    "key": "789-tai-xiu",
    "name": "789 Tài Xỉu",
    "gameId": 100,
    "url": os.environ.get("C789_WS_URL", "wss://ws-mini.atpman.net/websocket"),
    "zone": "MiniGame",
    "plugin": "taixiuCommonPlugin",
    "subscriptions": [{"cmd": 2100}],
    "snapshotCommands": [2100, 2105, 2107, 2110, 2111],
    "resultCommands": [2116, 2106],
    "loginUsername": "empty",
    "loginPassword": "empty",
    "brand": "789",
}

HISTORY_LIST_KEYS = ("htr", "gr", "history", "histories", "rounds", "results", "ls", "lrs", "h")

CREATOR_ID = "HuyDaiXuVn"
MAX_HISTORY = 100
DEFAULT_LIMIT = 10

_history_lock = threading.Lock()
_tx_history: List[Dict[str, Any]] = []
_seen_sessions: set = set()
_started = False
_stop_event = threading.Event()
_status: Dict[str, Any] = {
    "game": GAME_CONFIG["key"],
    "name": GAME_CONFIG["name"],
    "status": "init",
    "error": None,
    "updated_at": None,
}


# ===================== REDACT (từ redact.js) =====================
_SENSITIVE_KEY_RE = re.compile(r"password|passwd|token|authorization|cookie|secret|signature|code_verifier", re.I)
_JWT_RE = re.compile(r"eyJ[\w-]{10,}\.[\w-]+\.[\w-]+")


def redact(value: Any, key: str = "") -> Any:
    if _SENSITIVE_KEY_RE.search(key) or (key == "code" and isinstance(value, str)):
        return "[REDACTED]"
    if isinstance(value, list):
        return [
            "[REDACTED]" if (len(value) > 0 and value[0] == 1 and len(value) > 1 and isinstance(value[1], str) and i == 3) else redact(v)
            for i, v in enumerate(value)
        ]
    if isinstance(value, dict):
        return {k: redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, str):
        if value.startswith(("[", "{")):
            try:
                return redact(json.loads(value))
            except Exception:
                pass
        if re.match(r"^(https?|wss?)://", value, re.I):
            try:
                u = urllib.parse.urlsplit(value)
                qs = urllib.parse.parse_qsl(u.query, keep_blank_values=True)
                clean_qs = [
                    (k, "[REDACTED]" if (_SENSITIVE_KEY_RE.search(k) or k == "code" or (k == "data" and "/auth/authorize" in u.path)) else v)
                    for k, v in qs
                ]
                return urllib.parse.urlunsplit((u.scheme, u.netloc, u.path, urllib.parse.urlencode(clean_qs), u.fragment))
            except Exception:
                pass
        return _JWT_RE.sub("[REDACTED_JWT]", value)
    return value


# ===================== TIỆN ÍCH CHUNG =====================

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _clean_phien(raw: Any) -> Any:
    if isinstance(raw, bool) or raw is None:
        return ""
    if isinstance(raw, float) and raw.is_integer():
        return int(raw)
    s = str(raw).strip().lstrip("#").strip()
    if s.isdigit():
        return int(s)
    m = re.fullmatch(r"(\d+)\.0+", s)
    if m:
        return int(m.group(1))
    return s


def _to_int(value: Any) -> Optional[int]:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    s = str(value).strip()
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    return None


def _json_response(data: Any, status: int = 200) -> Response:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return Response(payload, status=status, mimetype="application/json; charset=utf-8")


def _set_status(status: str, error: Optional[str] = None) -> None:
    _status["status"] = status
    _status["error"] = redact(str(error)) if error else None
    _status["updated_at"] = _now_iso()


# ===================== HTTP, ACCOUNTS, LOGIN & SESSION =====================

def unwrap_authentication(value: Any) -> Optional[Dict[str, Any]]:
    cur = value
    for _ in range(5):
        if not isinstance(cur, dict):
            return None
        if cur.get("accessToken") and cur.get("info") and cur.get("signature"):
            return cur
        cur = cur.get("data")
    return None


def _get_json(
    url: str,
    *,
    token: str = "",
    headers: Optional[Dict[str, str]] = None,
    method: str = "GET",
    body: Optional[Dict[str, Any]] = None,
    timeout: int = 20,
) -> Dict[str, Any]:
    req_headers = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
        "Origin": c789_origin(),
        "Referer": f"{c789_origin()}/",
        "User-Agent": USER_AGENT,
    }
    if token:
        req_headers["Authorization"] = token
    if body is not None:
        req_headers["Content-Type"] = "application/json; charset=UTF-8"
    if headers:
        req_headers.update(headers)
    resp = requests.request(method, url, json=body, headers=req_headers, timeout=timeout)
    if not resp.ok:
        parsed = urllib.parse.urlsplit(url)
        raise RuntimeError(f"HTTP {resp.status_code} at {parsed.scheme}://{parsed.netloc}{parsed.path}")
    return resp.json()


def _normalize_account_entries(data: Any) -> List[Tuple[str, str]]:
    """Hỗ trợ cả format {"accounts": [{"username","password"}]} lẫn {"username","password"}."""
    entries: List[Any] = []
    if isinstance(data, dict) and isinstance(data.get("accounts"), list):
        entries = data["accounts"]
    elif isinstance(data, dict):
        entries = [data]
    elif isinstance(data, list):
        entries = data
    out: List[Tuple[str, str]] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        u = str(item.get("username") or "").strip()
        p = str(item.get("password") or "")
        if u and p:
            out.append((u, p))
    return out


def _load_accounts() -> List[Tuple[str, str]]:
    u_env = os.environ.get("C789_USERNAME", "").strip()
    p_env = os.environ.get("C789_PASSWORD", "")
    if u_env and p_env:
        return [(u_env, p_env)]

    if ACCOUNT_FILE.exists():
        try:
            data = json.loads(ACCOUNT_FILE.read_text(encoding="utf-8"))
            parsed = _normalize_account_entries(data)
            if parsed:
                return parsed
        except Exception as exc:
            logger.warning("⚠️ [789Club] Không đọc được %s: %s", ACCOUNT_FILE.name, redact(str(exc)))

    # Fallback sang EMBEDDED_ACCOUNT_JSON từ apitestgop.zip
    return _normalize_account_entries(EMBEDDED_ACCOUNT_JSON)


def _get_device_id() -> str:
    env_dev = os.environ.get("C789_DEVICE_ID", "").strip()
    if env_dev:
        return env_dev
    try:
        if DEVICE_FILE.exists():
            val = DEVICE_FILE.read_text(encoding="utf-8").strip()
            if val:
                return val
    except Exception:
        pass
    if EMBEDDED_DEVICE_ID:
        return EMBEDDED_DEVICE_ID
    raw = base64.b64encode(os.urandom(15)).decode("ascii")
    val = re.sub(r"[^a-zA-Z0-9]", "", raw)[:20]
    try:
        DEVICE_FILE.parent.mkdir(parents=True, exist_ok=True)
        DEVICE_FILE.write_text(val, encoding="utf-8")
    except Exception:
        pass
    return val


def login_hash(username: str, password: str, platform_id: int, device_id: str, timestamp: str, secret: str) -> str:
    text = f"{username}{password}{platform_id}{device_id}{timestamp}{secret}"
    return hashlib.md5(text.encode("utf-8")).hexdigest()


class C789Session:
    """Quản lý session 789Club đầy đủ: disk/embedded load, auto-refresh, loginWebHash."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.auth: Optional[Dict[str, Any]] = None
        self._load()

    def _load(self) -> None:
        if SESSION_FILE.exists():
            try:
                raw = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
                self.auth = unwrap_authentication(raw)
                if self.auth:
                    return
            except Exception as exc:
                logger.warning("⚠️ [789Club] Không đọc được %s: %s", SESSION_FILE.name, redact(str(exc)))
        # Fallback sang EMBEDDED_SESSION_JSON từ apitestgop.zip
        self.auth = unwrap_authentication(EMBEDDED_SESSION_JSON)

    def _save(self) -> None:
        if not self.auth:
            return
        try:
            SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = SESSION_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.auth, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, SESSION_FILE)
        except Exception as exc:
            logger.warning("⚠️ [789Club] Không lưu được %s: %s", SESSION_FILE.name, redact(str(exc)))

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

    @property
    def username(self) -> str:
        info = (self.auth or {}).get("info")
        return str(info.get("username") or "") if isinstance(info, dict) else ""

    @property
    def expires_at(self) -> int:
        val = (self.auth or {}).get("expireIn")
        return int(val) if isinstance(val, (int, float)) or (isinstance(val, str) and val.isdigit()) else 0

    def login_options(self, extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        a = self.auth or {}
        opts: Dict[str, Any] = {
            "info": json.dumps(a.get("info") or {}, separators=(",", ":"), ensure_ascii=False),
            "signature": str(a.get("signature") or ""),
        }
        if extra:
            opts.update(extra)
        return opts

    def http_login(self) -> bool:
        accounts = _load_accounts()
        if not accounts:
            logger.warning("⚠️ [789Club] Không tìm thấy tài khoản trong %s hoặc env.", ACCOUNT_FILE.name)
            return False

        api_origin = c789_api_origin()
        device_id = _get_device_id()
        platform_id = int(os.environ.get("C789_PLATFORM_ID", str(DEFAULT_PLATFORM_ID)) or DEFAULT_PLATFORM_ID)
        brand = os.environ.get("C789_BRAND", DEFAULT_BRAND).strip() or DEFAULT_BRAND
        secret = os.environ.get("C789_LOGIN_SECRET", DEFAULT_LOGIN_SECRET).strip() or DEFAULT_LOGIN_SECRET

        for username, password in accounts:
            timestamp = str(int(time.time() * 1000))
            payload = {
                "command": "loginWebHash",
                "username": username,
                "password": password,
                "platformId": platform_id,
                "advId": "",
                "deviceId": device_id,
                "hash": login_hash(username, password, platform_id, device_id, timestamp, secret),
                "brand": brand,
                "sessionId": "",
                "timestamp": timestamp,
            }
            try:
                data = _get_json(f"{api_origin}/id", method="POST", body=payload)
                status = data.get("status") if isinstance(data, dict) else None
                if status is not None and int(status) != 0:
                    msg = (data.get("data") or {}).get("message") or data.get("message") or f"status={status}"
                    logger.warning("⚠️ [789Club] loginWebHash từ chối: %s", redact(str(msg)))
                    continue
                unwrapped = unwrap_authentication(data)
                if unwrapped:
                    self.auth = unwrapped
                    self._save()
                    logger.info("✅ [789Club] Đăng nhập loginWebHash thành công (%s).", username)
                    return True
            except Exception as exc:
                logger.warning("⚠️ [789Club] Lỗi loginWebHash: %s", redact(str(exc)))
        return False

    def refresh(self, force: bool = False) -> bool:
        with self._lock:
            if not self.auth:
                self._load()
            now_ms = int(time.time() * 1000)
            if not force and self.auth and self.expires_at > now_ms + 60_000:
                return True

            api_origin = c789_api_origin()
            # 1) Thử loginAccessToken
            if self.token:
                try:
                    data = _get_json(f"{api_origin}/id?command=loginAccessToken", token=self.token)
                    unwrapped = unwrap_authentication(data)
                    if unwrapped:
                        self.auth = unwrapped
                        self._save()
                        return True
                except Exception as exc:
                    logger.debug("[789Club] loginAccessToken fail: %s", redact(str(exc)))

            # 2) Thử refreshToken
            info = (self.auth or {}).get("info") if isinstance((self.auth or {}).get("info"), dict) else {}
            rt = (self.auth or {}).get("refreshToken") or info.get("refreshToken")
            if rt:
                try:
                    url = f"{api_origin}/id?command=refreshToken&refreshToken={urllib.parse.quote(str(rt))}"
                    body = _get_json(url, token=self.token)
                    new_tok = (body.get("data") or {}).get("accessToken") if isinstance(body, dict) else None
                    if body.get("status") == 0 and new_tok:
                        data2 = _get_json(f"{api_origin}/id?command=loginAccessToken", token=new_tok)
                        unwrapped = unwrap_authentication(data2)
                        if unwrapped:
                            self.auth = unwrapped
                            self._save()
                            return True
                except Exception as exc:
                    logger.debug("[789Club] refreshToken fail: %s", redact(str(exc)))

            # 3) Fallback sang loginWebHash từ 789club_account.json / EMBEDDED_ACCOUNT_JSON / env
            if self.http_login():
                return True

            return bool(self.auth and self.ws_token)


SESSION = C789Session()


# ===================== NORMALIZE & EXTRACT TAIXIU (từ normalize.js + result-json.js) =====================

def extract_payload(frame: Any) -> Optional[Dict[str, Any]]:
    if isinstance(frame, list) and len(frame) >= 2 and frame[0] in (5, 6) and isinstance(frame[1], dict):
        return frame[1]
    if isinstance(frame, dict):
        return frame
    return None


def session_id(payload: Dict[str, Any]) -> Any:
    for k in ("sid", "phien", "sessionId", "session", "gn", "roundId", "rId", "eventId", "id"):
        if payload.get(k) is not None:
            return payload[k]
    rnd = payload.get("round")
    if isinstance(rnd, dict) and rnd.get("id") is not None:
        return rnd["id"]
    return None


def history_lists(payload: Dict[str, Any]) -> List[List[Any]]:
    return [payload[k] for k in HISTORY_LIST_KEYS if isinstance(payload.get(k), list)]


def _valid_dice_list(values: Any) -> Optional[Tuple[int, int, int]]:
    if not isinstance(values, (list, tuple)) or len(values) != 3:
        return None
    ints = [_to_int(v) for v in values]
    if all(v is not None and 1 <= v <= 6 for v in ints):
        return (ints[0], ints[1], ints[2])  # type: ignore[return-value]
    return None


def _dice_from_string(value: Any) -> Optional[Tuple[int, int, int]]:
    if isinstance(value, (list, tuple)):
        return _valid_dice_list(value)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if re.fullmatch(r"[1-6]{3}", text):
        return (int(text[0]), int(text[1]), int(text[2]))
    if re.fullmatch(r"[1-6]\s*[,\s]\s*[1-6]\s*[,\s]\s*[1-6]", text):
        parts = [p for p in re.split(r"[^0-9]+", text) if p]
        return _valid_dice_list(parts)
    return None


def extract_taixiu_dice(src: Any, fallback_sid: Any = None) -> Optional[Tuple[Any, int, int, int]]:
    if not isinstance(src, dict):
        return None
    sid = session_id(src)
    if sid is None:
        sid = fallback_sid
    if sid is None:
        return None

    dice: Optional[Tuple[int, int, int]] = None
    rd = src.get("resultDice")
    if isinstance(rd, dict):
        dice = _valid_dice_list([rd.get("d1"), rd.get("d2"), rd.get("d3")])
    if not dice:
        for dk in ("dr", "lhr", "diceResult"):
            dv = src.get(dk)
            if isinstance(dv, str) and "," in dv:
                head = dv.split(":", 1)[0]
                dice = _valid_dice_list([p.strip() for p in head.split(",") if p.strip()])
                if dice:
                    break
    if not dice and isinstance(src.get("lastGameResults"), dict):
        dr_obj = src["lastGameResults"].get("diceResult")
        if isinstance(dr_obj, dict):
            dice = _valid_dice_list(dr_obj.get("dices"))
    if not dice and src.get("d1") is not None and src.get("d2") is not None and src.get("d3") is not None:
        dice = _valid_dice_list([src.get("d1"), src.get("d2"), src.get("d3")])
    if not dice:
        for k in ("dices", "dice", "xuc_xac", "rs"):
            dice = _valid_dice_list(src.get(k))
            if dice:
                break
    if not dice:
        for k in ("result", "resultRaw", "__raw"):
            dice = _dice_from_string(src.get(k))
            if dice:
                break
    if not dice:
        return None
    return (sid, dice[0], dice[1], dice[2])


# ===================== LƯU TRỮ LỊCH SỬ =====================

def _load_history() -> None:
    global _tx_history, _seen_sessions
    loaded: List[Dict[str, Any]] = []
    if DATA_FILE.exists():
        try:
            rows = json.loads(DATA_FILE.read_text(encoding="utf-8"))
            if isinstance(rows, list):
                loaded = []
                for r in rows:
                    if not isinstance(r, dict):
                        continue
                    cp = _clean_phien(r.get("phien"))
                    if not str(cp).strip():
                        continue
                    item = dict(r)
                    item["phien"] = cp
                    item["id"] = CREATOR_ID
                    loaded.append(item)
                loaded = loaded[:MAX_HISTORY]
        except Exception as exc:
            logger.warning("⚠️ [789Club] Không đọc được %s: %s", DATA_FILE.name, exc)

    if loaded:
        with _history_lock:
            _tx_history = loaded
            _seen_sessions = {str(_clean_phien(r.get("phien"))) for r in _tx_history if r.get("phien") is not None}
        return

    # Nạp 1 phiên seed từ EMBEDDED_SEED_TX_JSON nếu chưa có dữ liệu trên đĩa
    seed_ex = extract_taixiu_dice(EMBEDDED_SEED_TX_JSON)
    if seed_ex:
        _record_row(*seed_ex, save=False, log_it=False)


def _save_history() -> None:
    try:
        tmp = DATA_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_tx_history, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, DATA_FILE)
    except Exception as exc:
        logger.error("❌ [789Club] Lỗi lưu %s: %s", DATA_FILE.name, exc)


def _record_row(phien: Any, d1: int, d2: int, d3: int, *, save: bool = True, log_it: bool = True) -> bool:
    clean_p = _clean_phien(phien)
    key = str(clean_p).strip()
    if not key or key == "0":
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
        if save:
            _save_history()

    if log_it:
        logger.info(
            "[🎲7️⃣8️⃣9️⃣] [789CLUB-TX] Phiên %s - %d-%d-%d ➜ tổng: %d, kết quả: %s (%s)",
            clean_p, d1, d2, d3, tong, ket_qua, datetime.now().strftime("%H:%M:%S"),
        )
    return True


# ===================== WEBSOCKET CLIENT (từ ws-client.js) =====================

async def _run_tx_loop() -> None:
    if websockets is None:
        _set_status("error", "Thiếu thư viện websockets")
        return

    attempt = 0
    while not _stop_event.is_set():
        try:
            if not SESSION.refresh():
                _set_status("waiting_session", f"Cần {ACCOUNT_FILE.name} hoặc {SESSION_FILE.name}")
                await asyncio.sleep(15)
                continue

            ws_url = GAME_CONFIG["url"]
            if GAME_CONFIG["tokenQuery"] and SESSION.ws_token:
                ws_url = f"{ws_url}{'&' if '?' in ws_url else '?'}token={urllib.parse.quote(SESSION.ws_token)}"

            _set_status("connecting")
            last_data = time.monotonic()
            auth_retries = 0
            last_sid: Any = None

            ws_headers = {"Origin": c789_origin(), "User-Agent": USER_AGENT}
            ws_params = inspect.signature(websockets.connect).parameters
            ws_kwargs: Dict[str, Any] = {"max_size": 10 * 1024 * 1024, "open_timeout": 20}
            if "additional_headers" in ws_params:
                ws_kwargs["additional_headers"] = ws_headers
            else:
                ws_kwargs["extra_headers"] = ws_headers
            async with websockets.connect(ws_url, **ws_kwargs) as ws:
                login_user = "" if GAME_CONFIG["loginUsername"] == "empty" else SESSION.username
                login_pass = "" if GAME_CONFIG["loginPassword"] == "empty" else ""
                login_frame = [1, GAME_CONFIG["zone"], login_user, login_pass, SESSION.login_options(GAME_CONFIG["loginExtra"])]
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
                                await ws.send(json.dumps([7, GAME_CONFIG["pingZone"], ping_idx, 0]))
                            except Exception:
                                break
                        if time.monotonic() - last_data > 120:
                            try:
                                await ws.close(code=1000, reason="data timeout")
                            except Exception:
                                pass
                            break

                pt = asyncio.create_task(pinger())
                try:
                    async for msg in ws:
                        if _stop_event.is_set():
                            break
                        if not isinstance(msg, str):
                            continue
                        try:
                            frame = json.loads(msg)
                        except Exception:
                            continue
                        if not isinstance(frame, list) or len(frame) < 2:
                            continue

                        if frame[0] == 1:
                            if frame[1] is True:
                                logged_in = True
                                attempt = 0
                                auth_retries = 0
                                last_data = time.monotonic()
                                _set_status("authenticated")
                                for sub in GAME_CONFIG["subscriptions"]:
                                    await ws.send(json.dumps([6, GAME_CONFIG["zone"], GAME_CONFIG["plugin"], sub]))
                                logger.info("✅ [789Club-TX] Đã đăng nhập & đăng ký plugin %s.", GAME_CONFIG["plugin"])
                            else:
                                auth_retries += 1
                                _set_status("auth_retry", "Token bị từ chối, đang refresh/login lại")
                                SESSION.refresh(force=True)
                                await asyncio.sleep(5 if auth_retries <= 2 else 30)
                                break
                        elif frame[0] == 2:
                            _set_status("logged_out", "Server kết thúc phiên")
                            break
                        elif frame[0] in (5, 6) and isinstance(frame[1], dict):
                            payload = extract_payload(frame)
                            if not payload:
                                continue
                            if payload.get("cmd") == 100:
                                continue
                            last_data = time.monotonic()
                            cur_sid = session_id(payload)
                            if cur_sid is not None:
                                last_sid = cur_sid

                            for hlist in history_lists(payload):
                                for item in hlist:
                                    ex = extract_taixiu_dice(item)
                                    if ex:
                                        _record_row(*ex)

                            cmd = _to_int(payload.get("cmd"))
                            if (
                                cmd in GAME_CONFIG["resultCommands"]
                                or cmd in GAME_CONFIG["snapshotCommands"]
                                or payload.get("status") == "ENDED"
                                or payload.get("ended") is True
                            ):
                                ex = extract_taixiu_dice(payload, fallback_sid=last_sid)
                                if ex:
                                    _record_row(*ex)
                finally:
                    pt.cancel()
        except Exception as exc:
            _set_status("error", str(exc)[:180])
            logger.error("❌ [789Club-TX] %s", redact(str(exc)[:180]))

        delay = min(30, 2 ** min(attempt, 5))
        attempt += 1
        await asyncio.sleep(delay)


def _worker() -> None:
    try:
        asyncio.run(_run_tx_loop())
    except Exception as exc:
        logger.error("[789Club-TX] Worker lỗi: %s", redact(str(exc)))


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
