import importlib.util
import os
from flask import Flask, send_from_directory
from flask_cors import CORS

import lc79
import lc79md5
import betvip
import betvipmd5
import hitclub
import hitclubmd5
import hitclubsicbo
import rikvip
import rikvipmd5
import rikvipsicbo
import max789
import max789md5
import b52
import b52md5
import b52sicbo
import haywin
import haywinmd5
import sunwin
import sunwinsicbo
import sicbo789
import baccaratsexy

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _load_789club():
    path = os.path.join(BASE_DIR, "789club.py")
    spec = importlib.util.spec_from_file_location("c789club", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Không thể nạp {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


club789 = _load_789club()

app = Flask(__name__, static_folder=BASE_DIR)
CORS(app)

# Đăng ký toàn bộ blueprint API: LC79, BetVip, HitClub, RikVip, Max789, B52Club, HayWin, SunWin, 789Club & Baccarat Sexy
modules = [
    lc79, lc79md5,
    betvip, betvipmd5,
    hitclub, hitclubmd5, hitclubsicbo,
    rikvip, rikvipmd5, rikvipsicbo,
    max789, max789md5,
    b52, b52md5, b52sicbo,
    haywin, haywinmd5,
    sunwin, sunwinsicbo,
    sicbo789,
    club789,
    baccaratsexy,
]
for mod in modules:
    app.register_blueprint(mod.bp)
    mod.start_background()


@app.route("/", methods=["GET"])
def serve_index():
    """Phục vụ giao diện web ZTGGH API STUDIO."""
    return send_from_directory(BASE_DIR, "index.html")


@app.route("/<path:filename>", methods=["GET"])
def serve_static(filename):
    """Phục vụ file tĩnh (nếu có)."""
    target = os.path.join(BASE_DIR, filename)
    if os.path.isfile(target) and not filename.endswith(".py"):
        return send_from_directory(BASE_DIR, filename)
    return send_from_directory(BASE_DIR, "index.html")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print(f"🚀 ZTGGH API STUDIO đang chạy tại: http://127.0.0.1:{port}")
    routes = [
        ("LC79 Hũ (TX)", "/lc79/api/tx"),
        ("LC79 MD5", "/lc79/api/md5"),
        ("BetVip Hũ (TX)", "/betvip/api/tx"),
        ("BetVip MD5", "/betvip/api/md5"),
        ("HitClub Hũ (TX)", "/hitclub/api/tx"),
        ("HitClub MD5", "/hitclub/api/md5"),
        ("HitClub Sicbo", "/hitclub/api/sicbo"),
        ("RikVip Hũ (TX)", "/rikvip/api/tx"),
        ("RikVip MD5", "/rikvip/api/md5"),
        ("RikVip Sicbo", "/rikvip/api/sicbo"),
        ("Max789 Hũ (TX)", "/max789/api/tx"),
        ("Max789 MD5", "/max789/api/md5"),
        ("B52Club Hũ (TX)", "/b52/api/tx"),
        ("B52Club MD5", "/b52/api/md5"),
        ("B52Club Sicbo", "/b52/api/sicbo"),
        ("HayWin Hũ (TX)", "/haywin/api/tx"),
        ("HayWin MD5", "/haywin/api/md5"),
        ("SunWin Hũ (TX)", "/sunwin/api/tx"),
        ("SunWin Sicbo", "/sunwin/api/sicbo"),
        ("789 Sicbo", "/789/api/sicbo"),
        ("789Club Hũ (TX)", "/789club/api/tx"),
        ("Baccarat Sexy", "/baccarat/api/sexy"),
        ("Baccarat Sexy Latest", "/baccarat/api/sexy/latest"),
        ("Baccarat Sexy Status", "/baccarat/api/sexy/status"),
        ("Baccarat Sexy Debug", "/baccarat/api/sexy/debug"),
    ]
    for label, path in routes:
        print(f"   • {label:<18} http://127.0.0.1:{port}{path}")
    app.run(host="0.0.0.0", port=port, debug=False)
