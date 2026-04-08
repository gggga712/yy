import os
from functools import wraps
from flask import Flask, request, jsonify, render_template, send_from_directory
import db

app = Flask(__name__)

SERVER_API_KEY = os.getenv("SERVER_API_KEY", "")
GAME_API_KEY   = os.getenv("GAME_API_KEY", "")

commands     = []
player_count = 0
player_list  = []


def require_api_key(f):
    """Require SERVER_API_KEY  used by the Discord bot."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if not SERVER_API_KEY:
            return jsonify({"error": "Server not configured"}), 503
        key = request.headers.get("X-API-Key", "")
        if key != SERVER_API_KEY:
            return jsonify({"error": "Unauthorized"}), 401
        return f(*args, **kwargs)
    return decorated


def require_game_key(f):
    """Require GAME_API_KEY  used by the Roblox game script."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if not GAME_API_KEY:
            return jsonify({"error": "Server not configured"}), 503
        key = request.headers.get("X-API-Key", "")
        if key != GAME_API_KEY:
            return jsonify({"error": "Unauthorized"}), 401
        return f(*args, **kwargs)
    return decorated


@app.route("/favicon.ico")
def favicon():
    return send_from_directory("static", "favicon.ico", mimetype="image/x-icon")


@app.route("/")
def index():
    return render_template("index.html")


#  COMMANDS  (Roblox game  server) 

@app.route("/send_command", methods=["POST"])
@require_api_key
def send_command():
    data = request.json
    commands.append(data)
    return jsonify({"status": "OK"})


@app.route("/get_commands", methods=["GET"])
def get_commands():
    return jsonify(commands)


@app.route("/clear_commands", methods=["POST"])
def clear_commands():
    commands.clear()
    return jsonify({"status": "cleared"})


@app.route("/update_players", methods=["POST"])
def update_players():
    global player_count, player_list
    data = request.json or {}
    player_count = data.get("count", 0)
    player_list  = data.get("players", [])
    if player_list:
        app.logger.info(f"[update_players] sample player keys: {list(player_list[0].keys()) if isinstance(player_list[0], dict) else type(player_list[0])}")
    return jsonify({"status": "updated"})


@app.route("/get_players")
@require_api_key
def get_players():
    return jsonify({"count": player_count, "players": player_list})


#  BAN SYSTEM 

@app.route("/get_bans", methods=["GET"])
def get_bans():
    return jsonify({"bans": db.get_bans()})


@app.route("/add_ban", methods=["POST"])
@require_api_key
def add_ban():
    data = request.json
    if data and db.add_ban(data):
        return jsonify({"status": "added"})
    return jsonify({"error": "No data"}), 400


@app.route("/remove_ban", methods=["POST"])
@require_api_key
def remove_ban():
    data = request.json or {}
    userid = str(data.get("userid", ""))
    if userid:
        db.remove_ban(userid)
    return jsonify({"status": "removed"})


@app.route("/is_banned/<int:user_id>")
def is_banned(user_id):
    return jsonify({"banned": db.is_banned(str(user_id))})


@app.route("/ban", methods=["POST"])
@require_api_key
def ban():
    data = request.json or {}
    user_id = data.get("user_id") or data.get("userid")
    if user_id is not None:
        entry = {
            "userid": str(user_id),
            "reason": data.get("reason", ""),
            "banType": "normal",
            "duration": -1,
            "executor": data.get("executor", "System"),
            "timestamp": data.get("timestamp", 0),
        }
        db.add_ban(entry)
        return jsonify({"status": "banned"})
    return jsonify({"error": "Missing user_id"}), 400


@app.route("/unban", methods=["POST"])
@require_api_key
def unban():
    data = request.json or {}
    user_id = str(data.get("user_id") or data.get("userid") or "")
    if user_id:
        db.remove_ban(user_id)
        return jsonify({"status": "unbanned"})
    return jsonify({"error": "Missing user_id"}), 400


#  BLACKLIST SYSTEM 

@app.route("/get_blacklist", methods=["GET"])
@require_api_key
def get_blacklist():
    return jsonify({"assets": db.get_blacklist()})


@app.route("/add_blacklist", methods=["POST"])
@require_api_key
def add_blacklist():
    data = request.json or {}
    asset_id = str(data.get("asset_id", ""))
    if asset_id:
        db.add_blacklist(asset_id)
    return jsonify({"status": "added"})


@app.route("/remove_blacklist", methods=["POST"])
@require_api_key
def remove_blacklist():
    data = request.json or {}
    asset_id = str(data.get("asset_id", ""))
    if asset_id:
        db.remove_blacklist(asset_id)
    return jsonify({"status": "removed"})


#  WHITELIST SYSTEM 

@app.route("/get_whitelist", methods=["GET"])
@require_api_key
def get_whitelist():
    wl = db.get_whitelist()
    return jsonify({"whitelist": wl, "count": len(wl)})


@app.route("/add_whitelist", methods=["POST"])
@require_api_key
def add_whitelist():
    data = request.json or {}
    userid = str(data.get("userid", ""))
    if userid:
        db.add_whitelist(userid)
    return jsonify({"status": "added"})


@app.route("/remove_whitelist", methods=["POST"])
@require_api_key
def remove_whitelist():
    data = request.json or {}
    userid = str(data.get("userid", ""))
    if userid:
        db.remove_whitelist(userid)
    return jsonify({"status": "removed"})


#  SUSPICIOUS ACCOUNTS 

@app.route("/get_suspicious_accounts", methods=["GET"])
@require_api_key
def get_suspicious_accounts():
    return jsonify({"suspiciousAccounts": db.get_suspicious()})


@app.route("/add_suspicious", methods=["POST"])
@require_api_key
def add_suspicious():
    data = request.json
    if data:
        db.add_suspicious(data)
    return jsonify({"status": "added"})


#  SETTINGS 

@app.route("/get_settings", methods=["GET"])
@require_api_key
def get_settings():
    return jsonify({"settings": db.get_settings()})


@app.route("/update_settings", methods=["POST"])
@require_api_key
def update_settings():
    data = request.json or {}
    db.update_settings(data)
    return jsonify({"status": "updated", "settings": db.get_settings()})


def run():
    db.init_db()
    app.run(host="0.0.0.0", port=5000, use_reloader=False, threaded=True)