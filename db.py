import os
import json
import psycopg2
import psycopg2.extras
from contextlib import contextmanager

DATABASE_URL = os.getenv("DATABASE_URL")


@contextmanager
def get_conn():
    conn = psycopg2.connect(DATABASE_URL)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


DEFAULT_SETTINGS = {
    "onjoin": True,
    "onlog": True,
    "banasync": True,
}


def init_db():
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value BOOLEAN NOT NULL
            )
        """)
        for k, v in DEFAULT_SETTINGS.items():
            cur.execute("""
                INSERT INTO settings (key, value) VALUES (%s, %s)
                ON CONFLICT (key) DO NOTHING
            """, (k, v))
        cur.execute("""
            CREATE TABLE IF NOT EXISTS bans (
                id SERIAL PRIMARY KEY,
                userid TEXT NOT NULL UNIQUE,
                username TEXT,
                display_name TEXT,
                reason TEXT DEFAULT '',
                ban_type TEXT DEFAULT 'normal',
                duration INTEGER DEFAULT -1,
                executor TEXT DEFAULT 'System',
                timestamp BIGINT DEFAULT 0,
                data JSONB DEFAULT '{}'
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS blacklist (
                id SERIAL PRIMARY KEY,
                asset_id TEXT NOT NULL UNIQUE
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS whitelist (
                id SERIAL PRIMARY KEY,
                userid TEXT NOT NULL UNIQUE
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS suspicious_accounts (
                id SERIAL PRIMARY KEY,
                userid TEXT NOT NULL UNIQUE,
                data JSONB DEFAULT '{}'
            )
        """)


# ── BANS ──────────────────────────────────────────────────────────────

def get_bans():
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("SELECT * FROM bans ORDER BY id DESC")
        rows = cur.fetchall()
    result = []
    for r in rows:
        entry = dict(r.get("data") or {})
        entry.update({
            "userid": r["userid"],
            "username": r["username"] or entry.get("username", "Unknown"),
            "display_name": r["display_name"] or entry.get("display_name", "Unknown"),
            "reason": r["reason"],
            "banType": r["ban_type"],
            "duration": r["duration"],
            "executor": r["executor"],
            "timestamp": r["timestamp"],
        })
        result.append(entry)
    return result


def add_ban(data: dict):
    uid = str(data.get("userid", ""))
    if not uid:
        return False
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO bans (userid, username, display_name, reason, ban_type, duration, executor, timestamp, data)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (userid) DO UPDATE SET
                username = EXCLUDED.username,
                display_name = EXCLUDED.display_name,
                reason = EXCLUDED.reason,
                ban_type = EXCLUDED.ban_type,
                duration = EXCLUDED.duration,
                executor = EXCLUDED.executor,
                timestamp = EXCLUDED.timestamp,
                data = EXCLUDED.data
        """, (
            uid,
            data.get("username", "Unknown"),
            data.get("display_name", data.get("username", "Unknown")),
            data.get("reason", ""),
            data.get("banType", data.get("type", "normal")),
            data.get("duration", -1),
            data.get("executor", data.get("bannedBy", "System")),
            data.get("timestamp", 0),
            json.dumps(data),
        ))
    return True


def remove_ban(userid: str):
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM bans WHERE userid = %s", (str(userid),))
    return True


def is_banned(userid: str) -> bool:
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT 1 FROM bans WHERE userid = %s", (str(userid),))
        return cur.fetchone() is not None


# ── BLACKLIST ──────────────────────────────────────────────────────────

def get_blacklist():
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT asset_id FROM blacklist")
        return [r[0] for r in cur.fetchall()]


def add_blacklist(asset_id: str):
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("INSERT INTO blacklist (asset_id) VALUES (%s) ON CONFLICT DO NOTHING", (asset_id,))


def remove_blacklist(asset_id: str):
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM blacklist WHERE asset_id = %s", (asset_id,))


# ── WHITELIST ──────────────────────────────────────────────────────────

def get_whitelist():
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT userid FROM whitelist")
        return [r[0] for r in cur.fetchall()]


def add_whitelist(userid: str):
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("INSERT INTO whitelist (userid) VALUES (%s) ON CONFLICT DO NOTHING", (str(userid),))


def remove_whitelist(userid: str):
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM whitelist WHERE userid = %s", (str(userid),))


# ── SUSPICIOUS ─────────────────────────────────────────────────────────

def get_suspicious():
    with get_conn() as conn:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        cur.execute("SELECT data FROM suspicious_accounts")
        return [dict(r["data"]) for r in cur.fetchall()]


def add_suspicious(data: dict):
    uid = str(data.get("userid", ""))
    if not uid:
        return
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("""
            INSERT INTO suspicious_accounts (userid, data) VALUES (%s, %s)
            ON CONFLICT (userid) DO UPDATE SET data = EXCLUDED.data
        """, (uid, json.dumps(data)))


# ── SETTINGS ───────────────────────────────────────────────────────────

def get_settings() -> dict:
    with get_conn() as conn:
        cur = conn.cursor()
        cur.execute("SELECT key, value FROM settings")
        return {row[0]: row[1] for row in cur.fetchall()}


def update_settings(updates: dict):
    with get_conn() as conn:
        cur = conn.cursor()
        for k, v in updates.items():
            if k in DEFAULT_SETTINGS:
                cur.execute("""
                    INSERT INTO settings (key, value) VALUES (%s, %s)
                    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                """, (k, bool(v)))
