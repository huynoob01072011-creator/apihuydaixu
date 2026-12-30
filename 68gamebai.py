#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
68gamebai89.info API Server
===========================
Lấy lịch sử:
  - TÀI XỈU        (game kind 134 - shaibao)  -> /api/taixiu
  - TÀI XỈU MD5    (game kind 138 - mdsb)     -> /api/taixiumd5  (kèm md5Key / md5Value / openTime)
  - HŨ (Jackpot)   (gamecen.gamecenter.queryjackpotlogs) -> /api/hu

Cơ chế:
  1) HTTP login  : https://<rand>-b-b-0-<rand>.au.qnwxdhwica.com
                   (captcha: /captcha/get -> ddddocr -> /logon)
  2) Game socket : wss://<rand>-a-b-0-<rand>.cq.qnwxdhwica.com
                   (Pomelo protocol + protobuf, y như client Cocos của web)
  3) DNS         : DoH qua 1.1.1.1 (bật 1.1.1.1 cho các domain bị nhà mạng chặn)

Chạy:
    pip install requests websocket-client flask flask-cors ddddocr
    python3 68gamebai.py
    -> http://0.0.0.0:5000

Biến môi trường:
    GB_PHONE / GB_PASSWORD   tài khoản (mặc định lấy theo yêu cầu)
    GB_PORT                  cổng HTTP (mặc định 5000)
    GB_INTERVAL              chu kỳ quét lại (giây, mặc định 30)
    GB_DOH                   1 = dùng DoH 1.1.1.1 (mặc định 1)
    GB_CAPTCHA               nhập tay mã captcha nếu cần (bỏ trống = tự giải)
    GB_TOKEN                 token có sẵn (bỏ qua bước login)
"""

import base64
import json
import os
import random
import re
import socket
import ssl
import struct
import threading
import time
from collections import deque

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

try:
    from flask import Flask, Blueprint, Response, request
    from flask_cors import CORS
except Exception:  # cho phép chạy không cần flask (chỉ worker)
    Flask = None
    Blueprint = None
    CORS = None
    Response = None

# =====================================================================
# CONFIG
# =====================================================================

PHONE = os.getenv("GB_PHONE", "0933817010")
PASSWORD = os.getenv("GB_PASSWORD", "GiaHuy2011@")

PORT = int(os.getenv("GB_PORT", "5000"))
INTERVAL = int(os.getenv("GB_INTERVAL", "30"))

USE_DOH = os.getenv("GB_DOH", "1").lower() not in ("0", "false", "no")
CAPTCHA_OVERRIDE = os.getenv("GB_CAPTCHA", "").strip()
TOKEN_OVERRIDE = os.getenv("GB_TOKEN", "").strip()

ORIGIN = "https://68gamebai89.info"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

# domain động của web (client tự sinh giống game)
DOMAIN_CHARS = "cdefghijklmnopqrstuvwxyz56789"
AUTH_DOMAIN_TPL = "-b-b-0-"      # + .au.qnwxdhwica.com
CONNECT_DOMAIN_TPL = "-a-b-0-"   # + .cq.qnwxdhwica.com
ROOT_DOMAIN = "qnwxdhwica.com"

# thông số login
PLATFORM_TELEPHONE = 3
DEVICE_DESKTOP_BROWSER = 101
LANG_VI = 3
WEB_CHANNEL = 85

GAME_TAIXIU = 134   # TÀI XỈU
GAME_TAIXIU_MD5 = 138  # TÀI XỈU MD5
GAME_TAIXIU_BUNDLE = "shaibao"
GAME_TAIXIU_HANDLER = "shaibao{room}.shaibaohandler"
GAME_MD5_BUNDLE = "mdsb"
GAME_MD5_HANDLER = "mdsb{room}.mdsbhandler"

# =====================================================================
# LOGGING
# =====================================================================

_LOG_LOCK = threading.Lock()
_LOGS = deque(maxlen=500)


def log(msg):
    line = time.strftime("%H:%M:%S ") + str(msg)
    with _LOG_LOCK:
        _LOGS.append(line)
    try:
        print(line, flush=True)
    except Exception:
        pass


# =====================================================================
# DNS qua 1.1.1.1 (DoH) - không cần đổi DNS hệ thống
# =====================================================================

_DOH_CACHE = {}
_DOH_LOCK = threading.Lock()
_ORIG_GETADDRINFO = socket.getaddrinfo
_DNS_PATCHED = False


def doh_resolve(host):
    """Resolve host qua 1.1.1.1 DoH. Trả về IP hoặc None."""
    try:
        r = requests.get(
            "https://1.1.1.1/dns-query",
            params={"name": host, "type": "A"},
            headers={"accept": "application/dns-json"},
            timeout=8,
            verify=True,
        )
        data = r.json()
        for ans in data.get("Answer", []) or []:
            if ans.get("type") == 1 and ans.get("data"):
                ip = ans["data"]
                if re.match(r"^\d+\.\d+\.\d+\.\d+$", ip):
                    return ip
    except Exception as exc:
        log(f"[DOH] 1.1.1.1 lỗi: {exc}")
    # fallback cloudflare-dns
    try:
        r = requests.get(
            "https://cloudflare-dns.com/dns-query",
            params={"name": host, "type": "A"},
            headers={"accept": "application/dns-json"},
            timeout=8,
            verify=True,
        )
        data = r.json()
        for ans in data.get("Answer", []) or []:
            if ans.get("type") == 1 and ans.get("data"):
                return ans["data"]
    except Exception as exc:
        log(f"[DOH] cloudflare-dns lỗi: {exc}")
    return None


def _patched_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    if isinstance(host, str):
        ip = _DOH_CACHE.get(host)
        if ip:
            return _ORIG_GETADDRINFO(ip, port, family or socket.AF_INET, type, proto, flags)
    return _ORIG_GETADDRINFO(host, port, family, type, proto, flags)


def install_dns_patch():
    global _DNS_PATCHED
    if _DNS_PATCHED:
        return
    socket.getaddrinfo = _patched_getaddrinfo
    _DNS_PATCHED = True


def resolve_host(host):
    """Phân giải host: ưu tiên DoH 1.1.1.1 rồi mới tới DNS hệ thống."""
    if host in _DOH_CACHE:
        return _DOH_CACHE[host]
    if USE_DOH:
        ip = doh_resolve(host)
        if ip:
            with _DOH_LOCK:
                _DOH_CACHE[host] = ip
            install_dns_patch()
            log(f"[DOH] {host} -> {ip}")
            return ip
    try:
        infos = _ORIG_GETADDRINFO(host, 443, socket.AF_INET)
        if infos:
            return infos[0][4][0]
    except Exception:
        pass
    return None


# =====================================================================
# DOMAIN ĐỘNG (giống JS client)
# =====================================================================

def init_domain(tpl):
    parts = tpl.split("-")
    out = ""
    for p in parts[:-1]:
        out += p + "".join(random.choice(DOMAIN_CHARS) for _ in range(random.randint(1, 5)))
    return out + parts[-1]


def new_auth_domain():
    return init_domain(AUTH_DOMAIN_TPL) + ".au." + ROOT_DOMAIN


def new_connect_domain():
    return init_domain(CONNECT_DOMAIN_TPL) + ".cq." + ROOT_DOMAIN


# =====================================================================
# PROTOBUF MINI CODEC (đúng theo schema của client)
# =====================================================================
# field spec: num -> (name, type)
#   type: sint32/sint64/int32/int64/uint32/uint64/bool/string/bytes/float/double
#         hoặc tên message con, hoặc "rep:<type>" cho repeated

SCHEMA = {
    "LogonReq": {
        1: ("platform", "sint32"),
        2: ("device", "sint32"),
        3: ("token", "string"),
        4: ("phone", "string"),
        5: ("area", "sint32"),
        6: ("avatar", "string"),
        7: ("nickname", "string"),
        8: ("channel", "string"),
        9: ("promocode", "string"),
    },
    "UserBaseInfo": {
        1: ("userId", "uint64"),
        2: ("gameId", "uint64"),
        3: ("acounts", "string"),
        10: ("phoneNum", "string"),
        13: ("nickname", "string"),
        14: ("avatar", "string"),
        16: ("score", "int64"),
        17: ("bankScore", "int64"),
        19: ("point", "int64"),
    },
    "LogonResponse": {
        1: ("code", "sint32"),
        2: ("account", "UserBaseInfo"),
        3: ("shopLab", "sint32"),
    },
    "RoomListReq": {
        1: ("kindId", "sint32"),
        2: ("roomType", "sint32"),
    },
    "RoomList": {
        1: ("RoomID", "sint32"),
        2: ("RoomLevel", "sint32"),
        3: ("RoomType", "sint32"),
        4: ("CellScore", "uint64"),
        5: ("MinEnterScore", "uint64"),
        6: ("MaxEnterScore", "uint64"),
    },
    "RoomListResponse": {
        1: ("code", "sint32"),
        2: ("roomlistinfo", "rep:RoomList"),
    },
    "EnterGameRoomResponse": {
        1: ("code", "sint32"),
        2: ("roomid", "sint32"),
        3: ("chairid", "sint32"),
        4: ("liveUrl", "string"),
    },
    "ShaiBaoSingleRecord": {
        1: ("systemCardList", "rep:sint32"),
    },
    "ShaiBaoRecordList": {
        1: ("recordList", "rep:ShaiBaoSingleRecord"),
    },
    "MD5ShaiBaoSingleRecord": {
        1: ("gamePlayNum", "sint32"),
        2: ("md5Key", "string"),
        3: ("md5Value", "string"),
        4: ("openTime", "string"),
        5: ("systemCardList", "rep:sint32"),
    },
    "MD5ShaiBaoRecordList": {
        1: ("recordList", "rep:MD5ShaiBaoSingleRecord"),
    },
    "ShaiBaoGameEndInfo": {
        5: ("revenueScore", "sint64"),
        6: ("lotteryArea", "sint32"),
        7: ("curLeftTime", "sint32"),
        8: ("records", "rep:ShaiBaoSingleRecord"),
    },
    "MD5SBGameEndInfo": {
        5: ("revenueScore", "sint64"),
        6: ("lotteryArea", "sint32"),
        7: ("curLeftTime", "sint32"),
        8: ("md5Key", "string"),
        9: ("records", "rep:MD5ShaiBaoSingleRecord"),
    },
    "JackPotLog": {
        1: ("nickname", "string"),
        2: ("kindId", "sint32"),
        3: ("jackpot", "int64"),
        4: ("awardTime", "string"),
        5: ("rank", "sint32"),
        6: ("betScore", "int64"),
    },
    "JackPotLogList": {
        1: ("jackpotLogs", "rep:JackPotLog"),
    },
    "JackPotData": {
        1: ("kindId", "sint32"),
        2: ("jackpot", "int64"),
    },
    "JackPotList": {
        1: ("jackpotInfo", "rep:JackPotData"),
    },
}

# route -> proto name (giống _protosReq / _protosResp của client)
PROTO_REQ = {
    "connector.logon": "LogonReq",
    "lobby.account.getroomlist": "RoomListReq",
}
PROTO_RESP = {
    "connector.logon": "LogonResponse",
    "lobby.account.getroomlist": "RoomListResponse",
    # đổi theo room thật (shaibao1234.shaibaohandler) - lookup theo hậu tố bên dưới
}
# route push / response theo hậu tố (vì route động có số room)
PROTO_RESP_SUFFIX = [
    (".entergameroom", "EnterGameRoomResponse"),
    ("sbgamerecord", "ShaiBaoRecordList"),
    ("sbgameend", "ShaiBaoGameEndInfo"),
    ("mdsbgamerecord", "MD5ShaiBaoRecordList"),
    ("mdsbgameend", "MD5SBGameEndInfo"),
    ("queryjackpotlogs", "JackPotLogList"),
    ("queryjackpot", "JackPotList"),
]


def _lookup_proto(table, route):
    if isinstance(table, dict):
        return table.get(route)
    for suf, name in table:
        if route.endswith(suf):
            return name
    return None


def _write_varint(buf, value):
    if value < 0:
        value += 1 << 64
    while True:
        b = value & 0x7F
        value >>= 7
        if value:
            buf.append(b | 0x80)
        else:
            buf.append(b)
            break


def _read_varint(data, pos):
    result = 0
    shift = 0
    while True:
        b = data[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if b < 0x80:
            break
        shift += 7
    return result, pos


def _zigzag_decode(n):
    return (n >> 1) ^ -(n & 1)


def _zigzag_encode(n):
    return (n << 1) ^ (n >> 63)


SCALAR_TYPES = {
    "sint32", "sint64", "int32", "int64", "uint32", "uint64",
    "bool", "string", "bytes", "float", "double",
}


def pb_encode(schema_name, obj):
    if not schema_name:
        return b""
    schema = SCHEMA.get(schema_name) or {}
    buf = bytearray()
    for num, (name, ftype) in schema.items():
        if name not in obj or obj[name] is None:
            continue
        val = obj[name]
        rep = ftype.startswith("rep:")
        base = ftype[4:] if rep else ftype
        values = val if rep else [val]
        for v in values:
            if base in SCALAR_TYPES:
                if base == "string":
                    raw = str(v).encode()
                    _write_varint(buf, (num << 3) | 2)
                    _write_varint(buf, len(raw))
                    buf += raw
                elif base == "bool":
                    _write_varint(buf, (num << 3) | 0)
                    _write_varint(buf, 1 if v else 0)
                elif base == "sint32":
                    _write_varint(buf, (num << 3) | 0)
                    _write_varint(buf, _zigzag_encode(int(v)) & 0xFFFFFFFF)
                elif base == "sint64":
                    _write_varint(buf, (num << 3) | 0)
                    _write_varint(buf, _zigzag_encode(int(v)))
                elif base in ("uint32", "uint64"):
                    _write_varint(buf, (num << 3) | 0)
                    _write_varint(buf, int(v))
                elif base in ("int32", "int64"):
                    _write_varint(buf, (num << 3) | 0)
                    _write_varint(buf, int(v))
            else:
                sub = pb_encode(base, v)
                _write_varint(buf, (num << 3) | 2)
                _write_varint(buf, len(sub))
                buf += sub
    return bytes(buf)


def pb_decode(schema_name, data):
    if schema_name is None:
        return {}
    schema = SCHEMA.get(schema_name) or {}
    out = {}
    pos = 0
    n = len(data)
    while pos < n:
        try:
            key, pos = _read_varint(data, pos)
        except IndexError:
            break
        num = key >> 3
        wire = key & 7
        spec = schema.get(num)
        if wire == 0:
            val, pos = _read_varint(data, pos)
            if not spec:
                continue
            name, ftype = spec
            rep = ftype.startswith("rep:")
            base = ftype[4:] if rep else ftype
            if base == "sint32":
                val = _zigzag_decode(val & 0xFFFFFFFF)
            elif base == "sint64":
                val = _zigzag_decode(val)
            elif base == "bool":
                val = bool(val)
            elif base in ("string", "bytes"):
                val = str(val)
            _set_field(out, name, val, rep)
        elif wire == 1:
            raw = data[pos:pos + 8]
            pos += 8
            if spec:
                name, ftype = spec
                rep = ftype.startswith("rep:")
                base = ftype[4:] if rep else ftype
                if base == "double":
                    val = struct.unpack("<d", raw)[0]
                else:
                    val = int.from_bytes(raw, "little")
                _set_field(out, name, val, rep)
        elif wire == 2:
            ln, pos = _read_varint(data, pos)
            raw = data[pos:pos + ln]
            pos += ln
            if not spec:
                continue
            name, ftype = spec
            rep = ftype.startswith("rep:")
            base = ftype[4:] if rep else ftype
            if base == "string":
                _set_field(out, name, raw.decode("utf-8", "replace"), rep)
            elif base == "bytes":
                _set_field(out, name, raw, rep)
            elif base in SCALAR_TYPES:
                # repeated scalar đóng gói (packed)
                p2 = 0
                while p2 < len(raw):
                    v, p2 = _read_varint(raw, p2)
                    if base == "sint32":
                        v = _zigzag_decode(v & 0xFFFFFFFF)
                    elif base == "sint64":
                        v = _zigzag_decode(v)
                    elif base == "bool":
                        v = bool(v)
                    _set_field(out, name, v, True)
            else:
                sub = pb_decode(base, raw)
                _set_field(out, name, sub, rep)
        elif wire == 5:
            raw = data[pos:pos + 4]
            pos += 4
            if spec:
                name, ftype = spec
                rep = ftype.startswith("rep:")
                base = ftype[4:] if rep else ftype
                if base == "float":
                    val = struct.unpack("<f", raw)[0]
                else:
                    val = int.from_bytes(raw, "little")
                _set_field(out, name, val, rep)
        else:
            break
    return out


def _set_field(out, name, val, rep):
    if rep:
        out.setdefault(name, []).append(val)
    else:
        out[name] = val


# =====================================================================
# POMELO CLIENT (websocket + protobuf)
# =====================================================================

import websocket  # websocket-client

PKG_HANDSHAKE = 1
PKG_HANDSHAKE_ACK = 2
PKG_HEARTBEAT = 3
PKG_DATA = 4
PKG_KICK = 5


def pack_package(ptype, body=b""):
    n = len(body)
    return bytes([ptype, (n >> 16) & 255, (n >> 8) & 255, n & 255]) + body


def unpack_package(raw):
    if not raw or len(raw) < 4:
        return None, b""
    ptype = raw[0]
    ln = (raw[1] << 16) | (raw[2] << 8) | raw[3]
    body = raw[4:4 + ln]
    return ptype, body


def _is_timeout(exc):
    return isinstance(exc, (websocket.WebSocketTimeoutException, TimeoutError, socket.timeout)) or "timed out" in str(exc).lower()


class PomeloClient:
    def __init__(self):
        self.ws = None
        self.url = None
        self.req_id = 0
        self.pending = {}          # req_id -> {"event": Event, "result": resp}
        self.handlers = {}         # route -> [callback]
        self.abbrs = {}
        self.route_dict = {}
        self.serializer = "protobuf"
        self.hb_interval = 10
        self._hb_thread = None
        self._stop = False
        self._send_lock = threading.Lock()
        self._recv_lock = threading.Lock()
        self.connected = False
        self.logged = False

    # ---------------- low level ----------------
    def _send_raw(self, data):
        with self._send_lock:
            if self.ws is None:
                raise RuntimeError("socket closed")
            self.ws.send(data, opcode=websocket.ABNF.OPCODE_BINARY)

    def connect(self, url, timeout=15):
        self.url = url
        self.ws = websocket.create_connection(
            url, timeout=timeout,
            sslopt={"cert_reqs": ssl.CERT_NONE},
            origin=ORIGIN,
            header=[f"User-Agent: {USER_AGENT}"],
        )
        self.ws.settimeout(timeout)
        self.connected = True

        hs = {"sys": {"platform": "js-websocket", "clientBuildNumber": "0.0.1", "clientVersion": ""}}
        self._send_raw(pack_package(PKG_HANDSHAKE, json.dumps(hs).encode()))
        ptype, body = self._recv_package(timeout)
        if ptype != PKG_HANDSHAKE:
            raise RuntimeError(f"handshake sai type {ptype}")
        data = json.loads(body.decode("utf-8", "ignore"))
        if data.get("code") != 200:
            raise RuntimeError(f"handshake fail: {data}")
        sysinfo = data.get("sys") or {}
        self.route_dict = sysinfo.get("dict") or {}
        self.abbrs = {}
        for k, v in self.route_dict.items():
            try:
                self.abbrs[int(v)] = k
            except Exception:
                self.abbrs[v] = k
        self.serializer = sysinfo.get("serializer", "protobuf")
        self.hb_interval = int(sysinfo.get("heartbeat") or 10)
        self._send_raw(pack_package(PKG_HANDSHAKE_ACK, b""))

        self._stop = False
        self._hb_thread = threading.Thread(target=self._heartbeat_loop, daemon=True)
        self._hb_thread.start()
        return data

    def _heartbeat_loop(self):
        while not self._stop and self.ws is not None:
            time.sleep(max(2, self.hb_interval))
            try:
                self._send_raw(pack_package(PKG_HEARTBEAT, b""))
            except Exception:
                return

    def _recv_package(self, timeout=None):
        if timeout is not None:
            try:
                self.ws.settimeout(timeout)
            except Exception:
                pass
        with self._recv_lock:
            raw = self.ws.recv()
        if isinstance(raw, str):
            raw = raw.encode()
        return unpack_package(raw)

    def _encode_msg(self, msg_type, req_id, route, body):
        compress = 0
        route_val = None
        if route in self.route_dict:
            compress = 1
            try:
                route_val = int(self.route_dict[route])
            except Exception:
                route_val = None
                compress = 0
        buf = bytearray()
        buf.append((msg_type << 1) | compress)
        if msg_type in (0, 2):  # request / response
            _write_varint(buf, req_id)
        if msg_type in (0, 1, 3):  # có route
            if compress and route_val is not None:
                buf += struct.pack(">H", route_val)
            else:
                rb = route.encode()
                buf.append(len(rb))
                buf += rb
        buf += body or b""
        return bytes(buf)

    def _decode_msg(self, data):
        pos = 0
        b0 = data[pos]
        pos += 1
        compress = b0 & 1
        mtype = (b0 >> 1) & 7
        req_id = 0
        if mtype in (0, 2):
            req_id, pos = _read_varint(data, pos)
        route = None
        if mtype in (0, 1, 3):
            if compress:
                route_val = (data[pos] << 8) | data[pos + 1]
                pos += 2
                route = self.abbrs.get(route_val, str(route_val))
            else:
                ln = data[pos]
                pos += 1
                route = data[pos:pos + ln].decode("utf-8", "ignore")
                pos += ln
        return {"type": mtype, "id": req_id, "route": route, "body": data[pos:]}

    def _decode_body(self, route, body):
        name = _lookup_proto(PROTO_RESP, route)
        if not name:
            name = _lookup_proto(PROTO_RESP_SUFFIX, route)
        if not name:
            name = PROTO_RESP.get(route)
        if name and self.serializer == "protobuf":
            try:
                return pb_decode(name, body)
            except Exception as exc:
                log(f"[PB] decode lỗi {route}: {exc}")
        try:
            return json.loads(body.decode("utf-8"))
        except Exception:
            return {"_raw": body.hex()}

    def _encode_body(self, route, payload):
        if self.serializer != "protobuf":
            return json.dumps(payload or {}).encode()
        name = PROTO_REQ.get(route)
        if not name:
            # route động (shaibaoXXX.shaibaohandler.xxx) -> bỏ số giống client
            stripped = re.sub(r"[0-9]", "", route)
            name = PROTO_REQ.get(stripped)
        if name:
            return pb_encode(name, payload or {})
        return b""

    # ---------------- request / listen ----------------
    def send_request(self, route, payload=None, timeout=15):
        self.req_id += 1
        rid = self.req_id
        body = self._encode_body(route, payload or {})
        msg = self._encode_msg(0, rid, route, body)
        ev = threading.Event()
        slot = {"event": ev, "resp": None}
        self.pending[rid] = slot
        self._send_raw(pack_package(PKG_DATA, msg))
        if not ev.wait(timeout):
            self.pending.pop(rid, None)
            raise TimeoutError(f"timeout {route}")
        self.pending.pop(rid, None)
        return slot["resp"]

    def _pump_one(self, timeout=None):
        """Đọc 1 package; trả về (kind, route, decoded) hoặc None nếu timeout."""
        ptype, body = self._recv_package(timeout)
        if ptype is None:
            return None
        if ptype == PKG_HEARTBEAT:
            return ("heartbeat", None, None)
        if ptype == PKG_KICK:
            self.connected = False
            return ("kick", None, None)
        if ptype != PKG_DATA:
            return ("other", None, None)
        m = self._decode_msg(body)
        if m["type"] == 2:
            slot = self.pending.get(m["id"])
            resp = self._decode_body(m["route"] if m["route"] else "?", m["body"]) if m["route"] else None
            # response không có route -> cần biết route của request
            if slot is not None:
                slot["resp"] = {"_raw": m["body"], "_route": m["route"]}
                slot["event"].set()
            return ("response", m["route"], m)
        # push/notify
        route = m["route"]
        decoded = self._decode_body(route, m["body"])
        for cb in list(self.handlers.get(route, [])) + list(self.handlers.get("*", [])):
            try:
                cb(route, decoded)
            except Exception as exc:
                log(f"[PUSH] handler lỗi {route}: {exc}")
        return ("push", route, decoded)

    def wait_push(self, timeout=30):
        """Chờ tới khi có 1 push message (bỏ qua heartbeat)."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            remain = max(0.2, deadline - time.time())
            try:
                res = self._pump_one(timeout=remain)
            except Exception as exc:
                if _is_timeout(exc):
                    return None
                raise
            if res and res[0] in ("push", "kick"):
                return res
        return None

    def close(self):
        self._stop = True
        self.connected = False
        self.logged = False
        try:
            if self.ws is not None:
                self.ws.close()
        except Exception:
            pass
        self.ws = None

    def on(self, route, cb):
        self.handlers.setdefault(route, []).append(cb)


# =====================================================================
# HTTP AUTH (login lấy token)
# =====================================================================

_OCR_LOCK = threading.Lock()
_OCR_OBJ = None


def _get_ocr():
    global _OCR_OBJ
    if _OCR_OBJ is None:
        import ddddocr
        _OCR_OBJ = ddddocr.DdddOcr(show_ad=False)
    return _OCR_OBJ


def solve_captcha(img_bytes):
    if CAPTCHA_OVERRIDE:
        return CAPTCHA_OVERRIDE
    try:
        with _OCR_LOCK:
            ocr = _get_ocr()
            return ocr.classification(img_bytes)
    except Exception as exc:
        log(f"[CAPTCHA] không giải được: {exc}")
        return ""


def http_login():
    """Đăng nhập HTTP, trả về token."""
    if TOKEN_OVERRIDE:
        log("[LOGIN] dùng GB_TOKEN từ env")
        return TOKEN_OVERRIDE

    session = requests.Session()
    session.headers.update({
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json;charset=UTF-8",
        "Accept": "application/json, text/plain, */*",
        "Origin": ORIGIN,
        "Referer": ORIGIN + "/",
    })
    session.verify = False

    last_err = None
    for attempt in range(1, 13):
        try:
            auth_domain = new_auth_domain()
            resolve_host(auth_domain)
            base = "https://" + auth_domain

            r = session.post(base + "/captcha/get", data="null", timeout=15)
            j = r.json()
            if j.get("code") != 200:
                last_err = f"captcha/get code={j.get('code')}"
                continue
            sid = j["data"]["sid"]
            img = base64.b64decode(j["data"]["captcha"])
            code = solve_captcha(img)
            log(f"[LOGIN] lần {attempt} captcha={code!r} sid={sid}")

            body = {
                "lang": LANG_VI,
                "platform": PLATFORM_TELEPHONE,
                "device": DEVICE_DESKTOP_BROWSER,
                "phone": "0084" + re.sub(r"^0+", "", PHONE),
                "password": PASSWORD,
                "captcha": code,
                "sid": sid,
                "token": "",
                "referral": "",
                "channel": WEB_CHANNEL,
                "version": "",
            }
            r = session.post(base + "/logon", data=json.dumps(body), timeout=15)
            j = r.json()
            if j.get("code") == 200 and j.get("data", {}).get("token"):
                token = j["data"]["token"]
                acc = j["data"].get("account", {})
                log(f"[LOGIN] OK user_id={acc.get('user_id')} token={token[:12]}...")
                return token
            last_err = f"logon code={j.get('code')} msg={j.get('msg')}"
            log(f"[LOGIN] lỗi: {last_err}")
        except Exception as exc:
            last_err = str(exc)
            log(f"[LOGIN] exception: {exc}")
        time.sleep(1.5)

    raise RuntimeError(f"login thất bại: {last_err}")


# =====================================================================
# CORE: quản lý dữ liệu + worker
# =====================================================================

class Game68Service:
    def __init__(self):
        self.lock = threading.RLock()
        self.token = None
        self.state = {
            "taixiu": {"data": [], "lastUpdate": None},
            "taixiumd5": {"data": [], "lastUpdate": None},
            "hu": {"data": [], "lastUpdate": None},
        }
        self.started = False
        self.status = {"logged": False, "socket": False, "lastError": None, "lastRun": 0}

    # ---------------- setter ----------------
    def _set(self, key, data):
        with self.lock:
            self.state[key] = {
                "data": data,
                "lastUpdate": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }

    def snapshot(self, key):
        with self.lock:
            return dict(self.state[key])

    # ---------------- socket helpers ----------------
    def _open_socket(self, token):
        cli = None
        for attempt in range(1, 6):
            try:
                host = new_connect_domain()
                resolve_host(host)
                url = "wss://" + host + ":443"
                log(f"[SOCKET] kết nối {url}")
                cli = PomeloClient()
                cli.connect(url, timeout=15)
                # connector.logon
                resp_raw = self._request_raw(cli, "connector.logon", {
                    "platform": PLATFORM_TELEPHONE,
                    "device": DEVICE_DESKTOP_BROWSER,
                    "phone": "0084" + re.sub(r"^0+", "", PHONE),
                    "token": token,
                })
                resp = self._decode_resp(cli, "connector.logon", resp_raw)
                if resp.get("code") != 200:
                    raise RuntimeError(f"connector.logon code={resp.get('code')}")
                cli.logged = True
                self.status["logged"] = True
                self.status["socket"] = True
                log(f"[SOCKET] logon OK account={resp.get('account')}")
                return cli
            except Exception as exc:
                log(f"[SOCKET] lỗi (lần {attempt}): {exc}")
                try:
                    if cli is not None:
                        cli.close()
                except Exception:
                    pass
                time.sleep(2)
        raise RuntimeError("không kết nối được game socket")

    def _request_raw(self, cli, route, payload=None, timeout=15):
        """Gửi request và chờ response tương ứng (xử lý luôn các push chen giữa)."""
        cli.req_id += 1
        rid = cli.req_id
        body = cli._encode_body(route, payload or {})
        msg = cli._encode_msg(0, rid, route, body)
        ev = threading.Event()
        slot = {"event": ev, "body": None}
        cli.pending[rid] = slot
        cli._send_raw(pack_package(PKG_DATA, msg))
        deadline = time.time() + timeout
        while time.time() < deadline:
            remain = max(0.2, deadline - time.time())
            try:
                ptype, pbody = cli._recv_package(timeout=remain)
            except Exception as exc:
                if _is_timeout(exc):
                    break
                raise
            if ptype is None:
                break
            if ptype == PKG_HEARTBEAT:
                continue
            if ptype == PKG_KICK:
                raise RuntimeError("server kick")
            if ptype != PKG_DATA:
                continue
            m = cli._decode_msg(pbody)
            if m["type"] == 2 and m["id"] == rid:
                cli.pending.pop(rid, None)
                return m["body"]
            if m["type"] in (1, 3):
                route_p = m["route"]
                decoded = cli._decode_body(route_p, m["body"])
                for cb in list(cli.handlers.get(route_p, [])) + list(cli.handlers.get("*", [])):
                    try:
                        cb(route_p, decoded)
                    except Exception as exc:
                        log(f"[PUSH] {route_p}: {exc}")
        cli.pending.pop(rid, None)
        raise TimeoutError(f"không có response cho {route}")

    def _decode_resp(self, cli, route, body):
        name = _lookup_proto(PROTO_RESP, route) or _lookup_proto(PROTO_RESP_SUFFIX, route)
        if name:
            return pb_decode(name, body)
        try:
            return json.loads(body.decode())
        except Exception:
            return {"_raw": body.hex()}

    # ---------------- xử lý push ----------------
    def _handle_taixiu_records(self, route, payload):
        # ShaiBaoRecordList / ShaiBaoGameEndInfo
        recs = payload.get("recordList") or payload.get("records") or []
        out = []
        for r in recs:
            dice = list(r.get("systemCardList") or [])
            if len(dice) < 3:
                continue
            total = sum(dice[:3])
            out.append({
                "dice": dice[:3],
                "sum": total,
                "result": "XIU" if total <= 10 else "TAI",
            })
        if out:
            self._set("taixiu", out)
            log(f"[DATA] tài xỉu {len(out)} phiên (route {route})")

    def _handle_md5_records(self, route, payload):
        recs = payload.get("recordList") or payload.get("records") or []
        out = []
        for r in recs:
            dice = list(r.get("systemCardList") or [])
            total = sum(dice[:3]) if len(dice) >= 3 else 0
            out.append({
                "phien": r.get("gamePlayNum"),
                "md5Key": r.get("md5Key", ""),
                "md5Value": r.get("md5Value", ""),
                "openTime": r.get("openTime", ""),
                "dice": dice[:3],
                "sum": total,
                "result": "XIU" if total <= 10 else "TAI" if total > 0 else "",
            })
        if out:
            self._set("taixiumd5", out)
            log(f"[DATA] tài xỉu md5 {len(out)} phiên (route {route})")

    def _handle_hu_logs(self, route, payload):
        logs = payload.get("jackpotLogs") or []
        if logs:
            self._set("hu", logs)
            log(f"[DATA] hũ {len(logs)} bản ghi")

    # ---------------- worker ----------------
    def worker(self):
        while True:
            try:
                if not self.token:
                    self.token = http_login()
                cli = self._open_socket(self.token)
                self.status["lastError"] = None
                self.status["lastRun"] = time.time()

                cli.on("*", lambda route, data: self._dispatch_push(route, data))

                # 1) hũ (jackpot logs)
                try:
                    body = self._request_raw(cli, "gamecen.gamecenter.queryjackpotlogs", None, timeout=15)
                    payload = pb_decode("JackPotLogList", body)
                    self._handle_hu_logs("queryjackpotlogs", payload)
                except Exception as exc:
                    log(f"[HU] lỗi: {exc}")

                # 2) TÀI XỈU
                try:
                    self._play_kind(cli, GAME_TAIXIU)
                except Exception as exc:
                    log(f"[TAIXIU] lỗi: {exc}")

                # 3) TÀI XỈU MD5
                try:
                    self._play_kind(cli, GAME_TAIXIU_MD5)
                except Exception as exc:
                    log(f"[MD5] lỗi: {exc}")

                try:
                    cli.close()
                except Exception:
                    pass
                self.status["socket"] = False
                time.sleep(max(5, INTERVAL))
            except Exception as exc:
                self.status["lastError"] = str(exc)
                self.status["socket"] = False
                log(f"[WORKER] lỗi: {exc}")
                self.token = None
                time.sleep(5)

    def _dispatch_push(self, route, payload):
        r = route or ""
        if "sbgamerecord" in r or r.endswith("sbgameend"):
            self._handle_taixiu_records(r, payload)
        elif "mdsbgamerecord" in r or r.endswith("mdsbgameend"):
            self._handle_md5_records(r, payload)

    def _play_kind(self, cli, kind):
        # room list
        body = self._request_raw(cli, "lobby.account.getroomlist", {"kindId": kind, "roomType": 0}, timeout=15)
        resp = pb_decode("RoomListResponse", body)
        rooms = resp.get("roomlistinfo") or []
        if not rooms:
            log(f"[ROOM] kind={kind} không có phòng")
            return
        room_id = rooms[0].get("RoomID")
        if kind == GAME_TAIXIU:
            head = f"shaibao{room_id}.shaibaohandler"
        else:
            head = f"mdsb{room_id}.mdsbhandler"
        log(f"[ROOM] kind={kind} vào phòng {room_id} ({head})")
        body = self._request_raw(cli, head + ".entergameroom", None, timeout=15)
        resp = pb_decode("EnterGameRoomResponse", body)
        if resp.get("code") != 200:
            log(f"[ROOM] enter lỗi code={resp.get('code')}")
            return
        # chờ push dữ liệu (tối đa ~25s)
        deadline = time.time() + 25
        got = False
        while time.time() < deadline:
            try:
                ptype, pbody = cli._recv_package(timeout=3)
            except Exception as exc:
                if _is_timeout(exc):
                    continue
                raise
            if ptype is None:
                continue
            if ptype == PKG_HEARTBEAT:
                continue
            if ptype == PKG_KICK:
                raise RuntimeError("server kick")
            if ptype != PKG_DATA:
                continue
            m = cli._decode_msg(pbody)
            if m["type"] in (1, 3):
                route_p = m["route"] or ""
                decoded = cli._decode_body(route_p, m["body"])
                self._dispatch_push(route_p, decoded)
                if ("sbgamerecord" in route_p or "mdsbgamerecord" in route_p) and kind in (GAME_TAIXIU, GAME_TAIXIU_MD5):
                    got = True
                    if kind == GAME_TAIXIU and self.state["taixiu"]["data"]:
                        break
                    if kind == GAME_TAIXIU_MD5 and self.state["taixiumd5"]["data"]:
                        break
            elif m["type"] == 2:
                continue
        try:
            self._request_raw(cli, head + ".leavegameroom", None, timeout=8)
        except Exception:
            pass
        log(f"[ROOM] kind={kind} xong (got={got})")

    def start(self):
        with self.lock:
            if self.started:
                return
            self.started = True
        threading.Thread(target=self.worker, daemon=True).start()


SERVICE = Game68Service()


# =====================================================================
# FLASK API (Blueprint tích hợp ZTGGH API STUDIO)
# =====================================================================

def start_background():
    """Khởi động luồng nền lấy dữ liệu 68GB (tương thích main.py)."""
    SERVICE.start()


if Flask is not None:
    bp = Blueprint("game68bai", __name__)

    def json_response(data, status=200):
        payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        return Response(payload, status=status, mimetype="application/json; charset=utf-8")

    @bp.route("/68gb/api/tx", methods=["GET"])
    @bp.route("/68gb/api/taixiu", methods=["GET"])
    def api_taixiu():
        snap = SERVICE.snapshot("taixiu")
        data = snap["data"]
        return json_response({
            "success": True,
            "game": "TÀI XỈU",
            "data": data,
            "total": len(data),
            "lastUpdate": snap["lastUpdate"],
        })

    @bp.route("/68gb/api/md5", methods=["GET"])
    @bp.route("/68gb/api/taixiumd5", methods=["GET"])
    def api_taixiumd5():
        snap = SERVICE.snapshot("taixiumd5")
        data = snap["data"]
        return json_response({
            "success": True,
            "game": "TÀI XỈU MD5",
            "data": data,
            "total": len(data),
            "lastUpdate": snap["lastUpdate"],
        })

    @bp.route("/68gb/api/hu", methods=["GET"])
    @bp.route("/68gb/api/jackpot", methods=["GET"])
    def api_hu():
        snap = SERVICE.snapshot("hu")
        data = snap["data"]
        return json_response({
            "success": True,
            "game": "HŨ",
            "data": data,
            "total": len(data),
            "lastUpdate": snap["lastUpdate"],
        })

    @bp.route("/68gb/api/all", methods=["GET"])
    def api_all():
        tx = SERVICE.snapshot("taixiu")
        md5 = SERVICE.snapshot("taixiumd5")
        hu = SERVICE.snapshot("hu")
        return json_response({
            "success": True,
            "taixiu": {"data": tx["data"], "total": len(tx["data"]), "lastUpdate": tx["lastUpdate"]},
            "taixiumd5": {"data": md5["data"], "total": len(md5["data"]), "lastUpdate": md5["lastUpdate"]},
            "hu": {"data": hu["data"], "total": len(hu["data"]), "lastUpdate": hu["lastUpdate"]},
        })

    @bp.route("/68gb/api/status", methods=["GET"])
    def api_status():
        with SERVICE.lock:
            st = dict(SERVICE.status)
            st.update({
                "taixiu": len(SERVICE.state["taixiu"]["data"]),
                "taixiumd5": len(SERVICE.state["taixiumd5"]["data"]),
                "hu": len(SERVICE.state["hu"]["data"]),
            })
        st["logs"] = list(_LOGS)[-20:]
        return json_response({"success": True, **st})

    @bp.route("/68gb/api/relogin", methods=["GET", "POST"])
    def api_relogin():
        SERVICE.token = None
        return json_response({"success": True, "message": "đã xoá token, sẽ login lại"})

    app = Flask(__name__)
    if CORS:
        CORS(app)
    app.register_blueprint(bp)


def main():
    log("=" * 60)
    log("68GAMEBAI89.INFO API SERVER")
    log(f"Account: {PHONE}")
    log(f"Port: {PORT}")
    log("=" * 60)
    start_background()
    if Flask is not None:
        app.run(host="0.0.0.0", port=PORT, debug=False, threaded=True, use_reloader=False)
    else:
        log("Flask chưa cài - chỉ chạy worker. pip install flask flask-cors")
        while True:
            time.sleep(60)


if __name__ == "__main__":
    main()
