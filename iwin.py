#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
iwin.py - Chạy full 2 bàn IWIN (vgmn_100 & vgmn_101) in-memory, không lưu file JSON.
"""

import json
import logging
import os
import threading
import time
from datetime import datetime
import requests
from flask import Blueprint, Response
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

BASE_API_URL = "https://jakpotgwab.geightdors.net/glms/v1/notify/taixiu"
PLATFORM_ID = "iw"
TABLES = {
    "100": {"gid": "vgmn_100", "label": "IW-TX"},
    "101": {"gid": "vgmn_101", "label": "IW-TX-MD5"},
}

POLL_INTERVAL = 5
MAX_HISTORY = 100
DEFAULT_LIMIT = 10
CREATOR_ID = "HuyDaiXuVn"

state_lock = threading.Lock()
states = {
    code: {
        "history": [],
        "sid_for_tx": None,
        "last_sid": None,
        "fail_streak": 0,
    }
    for code in TABLES
}


def build_session():
    session = requests.Session()
    retry = Retry(
        total=2,
        backoff_factor=0.5,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET"],
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)

    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8",
        "Connection": "keep-alive",
    })

    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("PROXY_URL")
    if proxy:
        session.proxies.update({"http": proxy, "https": proxy})
    return session


http_session = build_session()


def get_tai_xiu(d1, d2, d3):
    return "Xỉu" if (d1 + d2 + d3) <= 10 else "Tài"


def fetch_and_process(code):
    cfg = TABLES[code]
    st = states[code]
    params = {"platform_id": PLATFORM_ID, "gid": cfg["gid"]}

    try:
        response = http_session.get(BASE_API_URL, params=params, timeout=10)
        response.raise_for_status()
        payload = response.json()

        with state_lock:
            st["fail_streak"] = 0

        if payload.get("status") != "OK" or not isinstance(payload.get("data"), list):
            return

        rows = payload["data"]

        # Pass 1: bắt sid phiên (cmd 1008)
        for game in rows:
            if game.get("cmd") == 1008 and game.get("sid") is not None:
                with state_lock:
                    st["sid_for_tx"] = game.get("sid")

        # Pass 2: xử lý kết quả mở bát (cmd 1003)
        for game in rows:
            if game.get("cmd") == 1003:
                d1, d2, d3 = game.get("d1"), game.get("d2"), game.get("d3")
                if d1 is None or d2 is None or d3 is None:
                    continue

                with state_lock:
                    active_sid = game.get("sid") if game.get("sid") is not None else st["sid_for_tx"]
                    if active_sid and active_sid != st["last_sid"]:
                        st["last_sid"] = active_sid
                        total = int(d1) + int(d2) + int(d3)
                        ket_qua = get_tai_xiu(int(d1), int(d2), int(d3))
                        entry = {
                            "phien": active_sid,
                            "xuc_xac_1": int(d1),
                            "xuc_xac_2": int(d2),
                            "xuc_xac_3": int(d3),
                            "tong": total,
                            "ket_qua": ket_qua,
                            "id": CREATOR_ID,
                        }
                        st["history"].insert(0, entry)
                        if len(st["history"]) > MAX_HISTORY:
                            del st["history"][MAX_HISTORY:]
                        st["sid_for_tx"] = None

                        out = json.dumps(st["history"][:DEFAULT_LIMIT], ensure_ascii=False, separators=(",", ":"))
                        print(f"[{cfg['label']} {datetime.now().strftime('%H:%M:%S')}] {out}", flush=True)
    except requests.exceptions.RequestException as e:
        with state_lock:
            st["fail_streak"] += 1
            streak = st["fail_streak"]
        logger.error(f"[{cfg['label']}] Lỗi fetch (lần {streak}): {e}")
    except Exception as e:
        logger.error(f"[{cfg['label']}] Lỗi xử lý: {e}")


def run_worker(code):
    while True:
        fetch_and_process(code)
        with state_lock:
            streak = states[code]["fail_streak"]
        sleep_time = min(POLL_INTERVAL * (2 ** min(streak, 4)), 60) if streak >= 3 else POLL_INTERVAL
        time.sleep(sleep_time)



bp = Blueprint("iwin", __name__)
_started = False


def _json_response(items):
    return Response(
        json.dumps(items, ensure_ascii=False, separators=(",", ":")),
        mimetype="application/json; charset=utf-8",
    )


def start_background():
    global _started
    if _started:
        return
    _started = True
    for code in ("100", "101"):
        threading.Thread(target=run_worker, args=(code,), daemon=True).start()


@bp.route("/iwin/api/tx", methods=["GET"])
def get_iwin_tx():
    with state_lock:
        data = list(states["100"]["history"][:DEFAULT_LIMIT])
    return _json_response(data)


@bp.route("/iwin/api/tx/history/<int:n>", methods=["GET"])
def get_iwin_tx_history(n):
    limit = max(1, min(n, MAX_HISTORY))
    with state_lock:
        data = list(states["100"]["history"][:limit])
    return _json_response(data)


@bp.route("/iwin/api/md5", methods=["GET"])
def get_iwin_md5():
    with state_lock:
        data = list(states["101"]["history"][:DEFAULT_LIMIT])
    return _json_response(data)


@bp.route("/iwin/api/md5/history/<int:n>", methods=["GET"])
def get_iwin_md5_history(n):
    limit = max(1, min(n, MAX_HISTORY))
    with state_lock:
        data = list(states["101"]["history"][:limit])
    return _json_response(data)


if __name__ == "__main__":
    # Chạy full cả 2 bàn (không lưu JSON)
    for code in ("100", "101"):
        threading.Thread(target=run_worker, args=(code,), daemon=True).start()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nĐã dừng.")
