#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
baccarat.py (UEABET -> Sexy Baccarat crawler)
"""

from __future__ import annotations

import argparse
import asyncio
import datetime
import hashlib
import json
import os
import random
import re
import string
import sys
import threading
import uuid
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin, urlparse

import aiohttp
import requests
from flask import Blueprint, Flask, Response, jsonify

DEFAULT_CONFIG: Dict[str, Any] = {
    "base_url": "https://www.ueabetmy.com",
    "merchant_code": "uea",
    "language": "en-sg",
    "username": "HuyDaiXu",
    "password": "GiaHuy2011",
    "provider": "AES2",
    "game_code": "MX-LIVE-001",
    "game_code_candidates": [
        "MX-LIVE-001",
        "MX-LIVE-002",
        "MX-LIVE-003",
        "MX-LIVE-BCR",
        "BACCARAT",
    ],
    "game_type": "baccarat",
    "baccarat_only": True,
    "include_no_comm": True,
    "is_mobile": False,
    "port": 26347,
    "crawl_interval": 1.0,
    "max_tables": 0,
}

UA_DESKTOP = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
API_PREFIX = "/cashmarket/api"
LOGIN_PATH = "/public/portal-authenticate-member"
CHECK_IP_PATH = "/public/check-ip-device"
GAME_LINK_PATH = "/member/get-transferable-balance-and-game-link-v2"
GAME_LINK_PATH_V1 = "/member/get-transferable-balance-and-game-link"

GOOD_ROAD_MAP = {
    1: "Cầu bệt Cái",
    2: "Cầu bệt Con",
    3: "Cầu đơn",
    4: "Cầu 2-2",
    5: "Cầu bệt cặp",
    6: "Cầu 2 Con 1 Cái",
    7: "Cầu 2 Cái 1 Con",
    8: "Cầu dính Cái",
    9: "Cầu dính Con",
    10: "Cầu nghiêng Cái",
    11: "Cầu nghiêng Con",
}

FORMULAS = [
    "bpbb", "bppb", "pbbp", "bbbb", "pppp", "bppb", "pbbb", "bppb", "pbpp", "bbpb",
    "bpbb", "bbpp", "pppb", "bbbb", "ppbb", "bbpp", "pppp", "bbbp", "bppp", "bppb",
    "pbpp", "bppb", "pbpb", "ppbp", "bbpp", "ppbb", "pbbp", "bpbb", "bbbp", "pppb",
    "pbpb", "ppbb", "bbbb", "pppb", "ppbb", "bpbb", "bppb", "ppbp", "bpbp", "pbbp",
    "bpbb", "ppbb", "ppbp", "pbbb", "bbbp", "pppb", "bbpb", "bppp", "pbpb", "bbpp",
    "bppb", "pbpb", "bbpb", "bpbp", "bpbp", "bbbb", "pppp", "pppb", "bbbp", "pbpp",
    "pbpb", "bpbb", "bbpp", "bbbb", "bbpp", "bbpp", "ppbb", "ppbb", "pppp", "bbpp",
    "bpbb", "bppp", "ppbp", "bppb", "pbpb", "bbpp", "pbbp", "bpbp", "ppbp", "bpbb",
    "pbbb", "pbbb", "bppb", "bbbb", "ppbb", "bbpb", "pbbp", "ppbb", "pbbp", "bppp",
    "bppb", "ppbp", "pbpp", "pbpb", "pbpb", "bpbp", "bppb", "pbpb", "bbbb", "ppbb",
    "bpbb", "ppbb", "pppb", "ppbb", "pbpp", "pbbb", "ppbb", "pppb", "pbpb", "pppp",
    "ppbp", "bpbb", "pbpb", "ppbb", "bbpp", "pbpb", "pbbp", "bbbb", "bbbp", "pbpp",
    "bbpb", "bbpb", "bpbp", "bpbp", "bpbb",
]

filtered_data: List[Dict[str, Any]] = []
last_sync_info: Dict[str, Any] = {"time": "", "tables": 0, "lobby": "", "ok": False}


class LoginResult:
    def __init__(self, ok: bool, token: str = "", message: str = "", raw: Any = None):
        self.ok = ok
        self.token = token
        self.message = message
        self.raw = raw

    def __repr__(self) -> str:
        return f"<LoginResult ok={self.ok} msg={self.message}>"


class UeaClient:
    ERROR_CODES = {
        1201: "Tài khoản bị khóa",
        1203: "Sai tài khoản hoặc mật khẩu",
    }

    def __init__(self, base: str, merchant: str, language: str, timeout: int = 30):
        self.base = base.rstrip("/")
        self.merchant = merchant
        self.language = language
        self.timeout = timeout
        self.fp = hashlib.md5(uuid.uuid4().bytes).hexdigest()
        self.fr = "".join(random.choices(string.ascii_letters + string.digits, k=10))
        self.token = ""
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": UA_DESKTOP,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "en-US,en;q=0.9",
            "Content-Type": "application/json;charset=UTF-8",
            "Origin": self.base,
            "Referer": f"{self.base}/{self.language}/",
        })
        self.session.cookies.set("f", self.fp, domain=self.host)
        self.session.cookies.set("fr", self.fr, domain=self.host)

    @property
    def host(self) -> str:
        return self.base.split("://", 1)[-1].split("/")[0]

    def _url(self, path: str) -> str:
        if path.startswith("http"):
            return path
        if not path.startswith("/"):
            path = "/" + path
        return f"{self.base}{API_PREFIX}{path}"

    def _headers(self, auth: bool = False) -> Dict[str, str]:
        h = {"request-id": self.fp, "request-code": self.fr}
        if auth and self.token:
            h["authorization"] = f"Bearer {self.token}"
        return h

    def check_ip_device(self, login: str) -> bool:
        try:
            r = self.session.post(
                self._url(CHECK_IP_PATH),
                params={"login": login, "fingerPrint": self.fp, "createdBy": self.merchant},
                headers=self._headers(),
                timeout=self.timeout,
            )
            return r.status_code in (200, 204)
        except Exception:
            return False

    def login(self, login: str, password: str, remember: bool = True) -> LoginResult:
        payload = {
            "domain": self.host,
            "isAffiliate": False,
            "isAgent": False,
            "isVipLogin": False,
            "language": self.language.split("-")[0],
            "merchantCode": self.merchant,
            "login": login,
            "password": password,
            "rememberMe": remember,
            "isPhoneLogin": False,
            "captchaToken": "",
            "currentLoginLanguage": self.language.replace("-", "_").upper(),
            "defaultLoginLanguage": ["EN_TH", "EN_MY", "EN_SG"],
        }
        try:
            r = self.session.post(
                self._url(LOGIN_PATH),
                data=json.dumps(payload),
                headers=self._headers(),
                timeout=self.timeout,
            )
        except requests.RequestException as e:
            return LoginResult(False, message=f"Lỗi mạng: {e.__class__.__name__}")

        if r.status_code == 200:
            try:
                data = r.json()
            except Exception:
                return LoginResult(False, message="Phản hồi không phải JSON")
            token = data.get("idToken") or ""
            if token:
                self.token = token
                self.session.cookies.set("t", token, domain=self.host)
                return LoginResult(True, token=token, message="Đăng nhập thành công", raw=data)
            return LoginResult(False, message="Không có token trả về", raw=data)

        code = None
        try:
            code = r.json().get("errorCode")
        except Exception:
            pass
        msg = self.ERROR_CODES.get(code or 0) or f"Đăng nhập thất bại (HTTP {r.status_code})"
        return LoginResult(False, message=msg, raw={"errorCode": code})

    def get(self, path: str, **params) -> requests.Response:
        return self.session.get(
            self._url(path), params=params or None,
            headers=self._headers(auth=True), timeout=self.timeout,
        )

    def basic_info(self) -> Dict[str, Any]:
        r = self.get("/member/basic-info", bioEnabled="false")
        return r.json() if r.status_code == 200 else {}

    def balance(self) -> Optional[float]:
        r = self.get("/member/wallet/main")
        if r.status_code != 200:
            return None
        try:
            return float(r.json().get("balance", 0))
        except Exception:
            return None

    def launch_link(self, provider: str, game_codes: List[str], is_mobile: bool = False) -> str:
        base_params = {
            "domain": self.host,
            "provider": provider,
            "isMobile": str(bool(is_mobile)).lower(),
            "isFun": "false",
            "isMenuMode": "false",
            "isMiniGame": "false",
            "languageKey": "",
        }
        last_err = ""
        for code in game_codes:
            for path in (GAME_LINK_PATH, GAME_LINK_PATH_V1):
                try:
                    r = self.get(path, gameCode=code, **base_params)
                except requests.RequestException as e:
                    last_err = f"lỗi mạng: {e.__class__.__name__}"
                    continue
                if r.status_code != 200:
                    last_err = f"HTTP {r.status_code}: {r.text[:120]}"
                    continue
                try:
                    link = (r.json() or {}).get("gameLink") or ""
                except Exception:
                    last_err = "phản hồi không phải JSON"
                    continue
                if link:
                    return link
        raise RuntimeError(f"Không lấy được link game {provider}: {last_err}")


class FormParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.in_form = False
        self.form_action: Optional[str] = None
        self.form_method: Optional[str] = None
        self.form_data: Dict[str, str] = {}
        self.form_found = False

    def handle_starttag(self, tag, attrs):
        if self.form_found and not self.in_form:
            return
        a = dict(attrs)
        if tag.lower() == "form":
            self.in_form = True
            self.form_found = True
            self.form_action = a.get("action")
            self.form_method = (a.get("method") or "get").lower()
        elif tag.lower() == "input" and self.in_form:
            name = a.get("name")
            if name and "disabled" not in a:
                self.form_data[name] = a.get("value", "")

    def handle_endtag(self, tag):
        if tag.lower() == "form":
            self.in_form = False


def _sec_fetch_site(prev: Optional[str], nxt: str) -> str:
    if not prev:
        return "none"
    return "same-origin" if urlparse(prev).netloc == urlparse(nxt).netloc else "cross-site"


async def open_sexy_lobby(game_link: str) -> Dict[str, Any]:
    base_headers = {
        "User-Agent": UA_DESKTOP,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
        "Upgrade-Insecure-Requests": "1",
        "Connection": "keep-alive",
    }
    session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25))
    url, method, data, prev = game_link, "GET", None, None

    for _ in range(15):
        headers = dict(base_headers)
        if prev:
            headers["Referer"] = prev
        headers["Sec-Fetch-Site"] = _sec_fetch_site(prev, url)
        prev = url

        if method == "POST":
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            ctx = session.post(url, headers=headers, data=data, allow_redirects=False, ssl=False)
        else:
            ctx = session.get(url, headers=headers, allow_redirects=False, ssl=False)

        async with ctx as resp:
            html = await resp.text(errors="ignore")
            loc = resp.headers.get("Location")
            if loc:
                url, method, data = urljoin(url, loc), "GET", None
                continue

            if "webMain.jsp" in str(resp.url):
                final = str(resp.url)
                js = [c.value for c in session.cookie_jar if getattr(c, "key", "").upper() == "JSESSIONID"]
                jsession = f";jsessionid={js[0]}" if js else ""
                return {"session": session, "base": final, "jsession": jsession}

            parser = FormParser()
            parser.feed(html)
            if parser.form_action:
                url = urljoin(url, parser.form_action)
                method = (parser.form_method or "post").upper()
                data = parser.form_data
                continue

            m = re.search(r'<meta[^>]+refresh[^>]*content=["\']\d+;\s*url=([^"\']+)', html, re.I)
            if m:
                url, method, data = urljoin(url, m.group(1)), "GET", None
                continue

            m = re.search(r'location\.(?:href|replace)\s*[=(]\s*["\']([^"\']+)', html, re.I)
            if m:
                url, method, data = urljoin(url, m.group(1)), "GET", None
                continue

            await session.close()
            raise RuntimeError(f"Chuỗi redirect dừng ở: {str(resp.url)[:150]}")

    await session.close()
    raise RuntimeError("Không tới được lobby (webMain.jsp) sau 15 bước")


def map_short_result(road_code, count: int = 0) -> str:
    try:
        code = int(road_code)
    except (TypeError, ValueError):
        return ""
    outcome = "B" if code < 8 else "P"
    return outcome + "T" * count if count > 0 else outcome


def map_full_result(road_code) -> str:
    try:
        code = int(road_code)
    except (TypeError, ValueError):
        return "N/A"
    return "Cái" if code < 8 else "Con"


def get_prediction_for_prefix(clean_prefix: str) -> str:
    if len(clean_prefix) < 3:
        return ""
    last_3 = clean_prefix[-3:].lower()
    for formula in FORMULAS:
        if len(formula) >= 4 and formula.startswith(last_3):
            return formula[3].upper()
    return ""


def get_prediction(result_string: str) -> str:
    if not result_string or not FORMULAS:
        return ""
    clean = result_string.upper().replace("T", "")
    if len(clean) < 3:
        return ""
    return get_prediction_for_prefix(clean)


def reconstruct_history(result_string: str) -> List[Dict[str, Any]]:
    if not result_string:
        return []
    history: List[Dict[str, Any]] = []
    clean_prefix = ""
    for idx, char in enumerate(result_string):
        actual = char.upper()
        prediction = get_prediction_for_prefix(clean_prefix) if len(clean_prefix) >= 3 else ""
        status = ""
        if actual == "T":
            status = "TIE" if prediction else ""
        else:
            if prediction:
                status = "WIN" if prediction == actual else "LOSE"
            clean_prefix += actual
        history.append({
            "round": idx + 1,
            "prediction": prediction,
            "result": actual,
            "status": status,
        })
    return history


def _detect_game_type(info: Dict[str, Any], item: Dict[str, Any]) -> str:
    raw_type = info.get("gameType") or info.get("gameCode") or item.get("gameType") or ""
    table_name = str(info.get("tableName") or "").lower()
    text = f"{raw_type} {table_name}".lower()

    if any(k in text for k in ("dt", "dragon", "tiger", "rồng hổ")):
        return "dragon_tiger"
    if any(k in text for k in ("roul", "cò quay")):
        return "roulette"
    if any(k in text for k in ("sicbo", "sic", "tài xỉu")):
        return "sicbo"
    if "bcr" in text or "baccarat" in text or str(raw_type) in ("", "0", "1", "baccarat"):
        return "baccarat"
    return str(raw_type).lower()


def _is_baccarat_table(info: Dict[str, Any], item: Dict[str, Any]) -> bool:
    return _detect_game_type(info, item) == "baccarat"


def _build_table_row(item: Dict[str, Any], base: str, dealer_base: str, now: str) -> Dict[str, Any]:
    info = item.get("tableInfo", {})
    road = item.get("roadInfo", {})
    big_roads = road.get("bigRoads", [])

    result_str = "".join(
        map_short_result(b.get("road"), b.get("count", 0))
        for b in reversed(big_roads) if b.get("road") is not None
    )
    prediction = get_prediction(result_str)

    good_type = road.get("goodRoadType", 0)
    good_count = road.get("goodRoadCount", 0)
    label = GOOD_ROAD_MAP.get(good_type, "")
    if good_type == 1 and good_count > 0:
        label = f"{good_count} bệt Cái"
    elif good_type == 2 and good_count > 0:
        label = f"{good_count} bệt Con"

    api_round = info.get("gameRound")
    calc_round = str(api_round) if api_round is not None else str(len(result_str) + 1)

    dealer_raw = info.get("dealerID", "N/A")
    dealer_name = dealer_raw.split("/")[0] if "/" in dealer_raw else dealer_raw
    img_name = info.get("dealerImage", "")
    img_link = urljoin(base, f"{dealer_base}{img_name}") if img_name else ""
    is_shuffle = bool(info.get("shuffle", 0))
    table_name = info.get("tableName", "N/A")
    game_type = _detect_game_type(info, item)

    return {
        "table_name": table_name,
        "game_type": game_type,
        "is_baccarat": game_type == "baccarat",
        "result": result_str,
        "prediction": prediction,
        "goodRoad": label,
        "round": calc_round,
        "shuffle": is_shuffle,
        "time": now,
        "dealer_name": dealer_name,
        "image_dealer": img_link,
    }


async def _ajax_headers(base: str, jsession: str) -> Dict[str, str]:
    return {
        "User-Agent": UA_DESKTOP,
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
        "X-Requested-With": "XMLHttpRequest",
        "Origin": f"{urlparse(base).scheme}://{urlparse(base).netloc}",
        "Referer": urljoin(base, f"/player/webMain.jsp{jsession}?dm=1&title=1"),
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Dest": "empty",
    }


def _is_active_table(info: Dict[str, Any]) -> bool:
    if not info.get("supportWeb"):
        return False
    maintenance = info.get("maintenance", 0)
    try:
        return int(maintenance) < 1
    except (TypeError, ValueError):
        return not bool(maintenance)


async def fetch_game_hall_data(cfg: Dict[str, Any]) -> None:
    global filtered_data, last_sync_info

    client = UeaClient(cfg["base_url"], cfg["merchant_code"], cfg["language"])
    res = client.login(cfg["username"], cfg["password"])
    if not res.ok:
        raise RuntimeError(f"Đăng nhập thất bại: {res.message}")
    print(f"✅ Đăng nhập {cfg['username']} thành công (token {len(res.token)} ký tự)")

    codes = [cfg["game_code"]] + [c for c in cfg.get("game_code_candidates", []) if c != cfg["game_code"]]
    link = client.launch_link(cfg["provider"], codes, is_mobile=bool(cfg.get("is_mobile", False)))
    print(f"🔗 Link game: {link[:110]}...")

    lobby = await open_sexy_lobby(link)
    base, jsession, session = lobby["base"], lobby["jsession"], lobby["session"]
    print(f"🏁 Vào lobby: {base}")

    baccarat_only = bool(cfg.get("baccarat_only", True)) and str(cfg.get("game_type", "baccarat")).lower() == "baccarat"
    no_comm_val = "true" if cfg.get("include_no_comm", True) else "false"

    try:
        async with session:
            ah = await _ajax_headers(base, jsession)

            for path, payload in (
                ("/player/query/queryGameHallActiveBetLimit", None),
                ("/player/query/queryEnableFunctionForWebsite", {"key": "enabledNoCommBaccarat", "value": no_comm_val}),
                ("/player/query/queryWebGameHallDatas", {"hallType": "1"}),
                ("/player/query/queryGiftList", None),
            ):
                try:
                    async with session.post(urljoin(base, path + jsession), headers=ah, data=payload, ssl=False) as r:
                        await r.text()
                except Exception:
                    pass

            print("🚀 Đồng bộ dữ liệu bàn Baccarat...")
            while True:
                hall_url = urljoin(base, "/player/query/queryInitWebGameHall" + jsession)
                async with session.post(hall_url, headers=ah, data="gameHall=0&gameType=0", ssl=False) as r:
                    if "application/json" not in r.headers.get("Content-Type", ""):
                        raise RuntimeError("API game hall trả về không phải JSON (session hết hạn?)")
                    body = await r.text()
                data = json.loads(body)
                if not data or "tableItems" not in data:
                    raise RuntimeError("API trả về rỗng / session hết hạn")

                items = data.get("tableItems", [])
                dealer_base = data.get("dealerImageUrl", "/images/player/dealers/png/")
                now = datetime.datetime.now().strftime("%H:%M:%S")
                rows: List[Dict[str, Any]] = []
                inactive: List[str] = []
                non_baccarat: List[str] = []
                shuffling: List[str] = []

                for item in items:
                    info = item.get("tableInfo", {})
                    table_name = str(info.get("tableName", "N/A"))
                    if not _is_active_table(info):
                        inactive.append(table_name)
                        continue
                    if baccarat_only and not _is_baccarat_table(info, item):
                        non_baccarat.append(table_name)
                        continue

                    row = _build_table_row(item, base, dealer_base, now)
                    if row["shuffle"]:
                        shuffling.append(table_name)
                    rows.append(row)

                max_tables = int(cfg.get("max_tables") or 0)
                rows.sort(key=lambda x: x["table_name"])
                if max_tables > 0:
                    rows = rows[:max_tables]

                inactive.sort()
                shuffling.sort()
                filtered_data = rows
                should_log = (not last_sync_info.get("ok")) or (last_sync_info.get("tables") != len(rows))
                last_sync_info.update({
                    "time": now,
                    "game_type": "baccarat" if baccarat_only else "all",
                    "tables": len(rows),
                    "filtered_out": len(inactive),
                    "skipped_non_baccarat": len(non_baccarat),
                    "inactive_tables": inactive,
                    "shuffling_tables": shuffling,
                    "lobby": base,
                    "ok": True,
                })
                if should_log and rows:
                    print(
                        f"🔄 {len(rows)} bàn ({'Baccarat' if baccarat_only else 'All'}) "
                        f"| lọc {len(inactive)} bàn bảo trì/đóng | {now} | "
                        f"dự đoán mẫu: {rows[0]['table_name']} -> {rows[0]['prediction'] or '-'}"
                    )

                await asyncio.sleep(float(cfg.get("crawl_interval", 1.0)))
    finally:
        try:
            await session.close()
        except Exception:
            pass


async def async_main(cfg: Dict[str, Any]) -> None:
    while True:
        try:
            await fetch_game_hall_data(cfg)
        except Exception as e:
            last_sync_info["ok"] = False
            print(f"❌ {e}")
        print("🔄 Thử lại sau 3 giây...")
        await asyncio.sleep(3)


def start_async_loop(cfg: Dict[str, Any]) -> None:
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(async_main(cfg))


app = Flask(__name__)
app.config["JSON_SORT_KEYS"] = False
try:
    app.json.sort_keys = False
except AttributeError:
    pass


@app.route("/")
def home():
    baccarat_count = sum(1 for t in filtered_data if t.get("game_type") == "baccarat")
    return jsonify({
        "status": "running",
        "last_sync": last_sync_info,
        "endpoints": {
            "all_tables_overview": "/data",
            "baccarat_tables": "/baccarat",
            "single_table_detail": "/data/<table_name>",
            "all_tables_win_lose_summary": "/history",
        },
        "formulas_loaded": len(FORMULAS),
        "tables_count": len(filtered_data),
        "baccarat_tables_count": baccarat_count,
    })


@app.route("/data")
def get_data():
    return jsonify(sorted(filtered_data, key=lambda x: x["table_name"]))


@app.route("/baccarat")
def get_baccarat():
    tables = [t for t in filtered_data if t.get("game_type") == "baccarat"]
    return jsonify(sorted(tables, key=lambda x: x["table_name"]))


@app.route("/data/<path:table_name>")
def get_table_detail(table_name: str):
    target = next((t for t in filtered_data if t["table_name"].lower() == table_name.lower()), None)
    if not target:
        return jsonify({"error": f"Không tìm thấy bàn chơi: {table_name}"}), 404
    history = reconstruct_history(target.get("result", ""))
    return jsonify({
        "table_name": target.get("table_name", ""),
        "game_type": target.get("game_type", "baccarat"),
        "round": target.get("round", "0"),
        "result": target.get("result", ""),
        "current_prediction": get_prediction(target.get("result", "")),
        "goodRoad": target.get("goodRoad", ""),
        "shuffle": bool(target.get("shuffle", False)),
        "time": target.get("time", ""),
        "dealer_name": target.get("dealer_name", ""),
        "image_dealer": target.get("image_dealer", ""),
        "history_count": len(history),
        "history": history,
    })


@app.route("/history")
def get_history():
    out = []
    for t in sorted(filtered_data, key=lambda x: x["table_name"]):
        seq = [h["status"] for h in reconstruct_history(t.get("result", ""))
               if h["status"] in ("WIN", "LOSE", "TIE")]
        out.append({
            "table_name": t.get("table_name", ""),
            "game_type": t.get("game_type", "baccarat"),
            "round": t.get("round", "0"),
            "results": seq,
            "dealer_name": t.get("dealer_name", ""),
            "image_dealer": t.get("image_dealer", ""),
        })
    return jsonify(out)


def load_config(path: str) -> Dict[str, Any]:
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception as e:
            print(f"⚠️ Không đọc được {path}: {e}")
    return cfg


def run_once(cfg: Dict[str, Any]) -> int:
    async def _one():
        client = UeaClient(cfg["base_url"], cfg["merchant_code"], cfg["language"])
        res = client.login(cfg["username"], cfg["password"])
        print(f"1) Đăng nhập: {'OK' if res.ok else 'FAIL'} — {res.message}")
        if not res.ok:
            return 1
        info = client.basic_info()
        print(f"   Tài khoản: {info.get('login')} | {info.get('name')} | "
              f"{info.get('currency')} | số dư {client.balance()}")

        codes = [cfg["game_code"]] + [c for c in cfg.get("game_code_candidates", []) if c != cfg["game_code"]]
        link = client.launch_link(cfg["provider"], codes, is_mobile=bool(cfg.get("is_mobile", False)))
        print(f"2) Link game: {link[:90]}...")
        print(f"   Host trong link: {urlparse(link).netloc}")

        lobby = await open_sexy_lobby(link)
        base, jsession, session = lobby["base"], lobby["jsession"], lobby["session"]
        print(f"3) Vào lobby: {base}")
        try:
            async with session:
                ah = await _ajax_headers(base, jsession)
                async with session.post(urljoin(base, "/player/query/queryInitWebGameHall" + jsession),
                                        headers=ah, data="gameHall=0&gameType=0", ssl=False) as r:
                    data = json.loads(await r.text())
                items = [it for it in data.get("tableItems", []) if _is_active_table(it.get("tableInfo", {}))]
                if bool(cfg.get("baccarat_only", True)):
                    items = [it for it in items if _is_baccarat_table(it.get("tableInfo", {}), it)]
                print(f"4) Số bàn Baccarat hoạt động lấy được: {len(items)}")

                preview = []
                for item in items[: int(cfg.get("max_tables") or 5)]:
                    info = item.get("tableInfo", {})
                    road = item.get("roadInfo", {})
                    big = road.get("bigRoads", [])
                    s = "".join(map_short_result(b.get("road"), b.get("count", 0))
                                for b in reversed(big) if b.get("road") is not None)
                    preview.append({
                        "table": info.get("tableName"),
                        "game_type": _detect_game_type(info, item),
                        "round": info.get("gameRound"),
                        "dealer": (info.get("dealerID") or "").split("/")[0],
                        "result": s,
                        "prediction": get_prediction(s),
                        "goodRoad": GOOD_ROAD_MAP.get(road.get("goodRoadType", 0), ""),
                        "dealer_image": urljoin(base, f"{data.get('dealerImageUrl', '/images/player/dealers/png/')}{info.get('dealerImage','')}"),
                    })
                print(json.dumps(preview, ensure_ascii=False, indent=2))
                print("\n✅ Lấy dữ liệu Baccarat THÀNH CÔNG.")
                return 0
        finally:
            try:
                await session.close()
            except Exception:
                pass

    return asyncio.run(_one())


def main() -> None:
    ap = argparse.ArgumentParser(description="UEABET -> Sexy Baccarat crawler")
    ap.add_argument("--config", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"))
    ap.add_argument("-u", "--username")
    ap.add_argument("-p", "--password")
    ap.add_argument("--base-url")
    ap.add_argument("--provider")
    ap.add_argument("--game-code")
    ap.add_argument("--game-type", choices=["baccarat", "all"], help="lọc loại game")
    ap.add_argument("--all-games", action="store_true", help="không lọc riêng Baccarat")
    ap.add_argument("--port", type=int)
    ap.add_argument("--once", action="store_true", help="chạy 1 vòng rồi thoát")
    args = ap.parse_args()

    cfg = load_config(args.config)
    if args.username: cfg["username"] = args.username
    if args.password: cfg["password"] = args.password
    if args.base_url: cfg["base_url"] = args.base_url
    if args.provider: cfg["provider"] = args.provider
    if args.game_code: cfg["game_code"] = args.game_code
    if args.game_type:
        cfg["game_type"] = args.game_type
        cfg["baccarat_only"] = args.game_type == "baccarat"
    if args.all_games:
        cfg["game_type"] = "all"
        cfg["baccarat_only"] = False
    if args.port: cfg["port"] = args.port

    if args.once:
        sys.exit(run_once(cfg))

    threading.Thread(target=start_async_loop, args=(cfg,), daemon=True).start()
    port = int(cfg.get("port", 26347))
    print(f"🚀 API server: http://[::]:{port}  (/data, /baccarat, /data/<ban>, /history)")
    app.run(host="::", port=port, debug=False, threaded=True)



bp = Blueprint("baccart", __name__)
_bg_started = False


def start_background():
    global _bg_started
    if _bg_started:
        return
    _bg_started = True
    cfg_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json")
    cfg = load_config(cfg_path)
    if not cfg.get("username") or not cfg.get("password"):
        last_sync_info["ok"] = False
        last_sync_info["message"] = "Chưa cấu hình username/password trong config.json"
        return
    threading.Thread(target=start_async_loop, args=(cfg,), daemon=True).start()


def _bcr_json_response(payload):
    return Response(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
        mimetype="application/json; charset=utf-8",
    )


@bp.route("/baccart/api/status", methods=["GET"])
def bp_baccart_status():
    baccarat_count = sum(1 for t in filtered_data if t.get("game_type") == "baccarat")
    return _bcr_json_response({
        "status": "running",
        "last_sync": last_sync_info,
        "formulas_loaded": len(FORMULAS),
        "tables_count": len(filtered_data),
        "baccarat_tables_count": baccarat_count,
    })


@bp.route("/baccart/api/tables", methods=["GET"])
def bp_baccart_tables():
    tables = [t for t in filtered_data if t.get("game_type") == "baccarat"]
    return _bcr_json_response(sorted(tables, key=lambda x: x["table_name"]))


@bp.route("/baccart/api/history", methods=["GET"])
def bp_baccart_history():
    out = []
    for t in sorted(filtered_data, key=lambda x: x["table_name"]):
        seq = [h["status"] for h in reconstruct_history(t.get("result", ""))
               if h["status"] in ("WIN", "LOSE", "TIE")]
        out.append({
            "table_name": t.get("table_name", ""),
            "game_type": t.get("game_type", "baccarat"),
            "round": t.get("round", "0"),
            "results": seq,
            "dealer_name": t.get("dealer_name", ""),
            "image_dealer": t.get("image_dealer", ""),
        })
    return _bcr_json_response(out)


@bp.route("/baccart/api/table/<path:table_name>", methods=["GET"])
def bp_baccart_table_detail(table_name: str):
    target = next((t for t in filtered_data if t["table_name"].lower() == table_name.lower()), None)
    if not target:
        return jsonify({"error": f"Không tìm thấy bàn chơi: {table_name}"}), 404
    history = reconstruct_history(target.get("result", ""))
    return _bcr_json_response({
        "table_name": target.get("table_name", ""),
        "game_type": target.get("game_type", "baccarat"),
        "round": target.get("round", "0"),
        "result": target.get("result", ""),
        "current_prediction": get_prediction(target.get("result", "")),
        "goodRoad": target.get("goodRoad", ""),
        "shuffle": bool(target.get("shuffle", False)),
        "time": target.get("time", ""),
        "dealer_name": target.get("dealer_name", ""),
        "image_dealer": target.get("image_dealer", ""),
        "history_count": len(history),
        "history": history,
    })


if __name__ == "__main__":
    main()
