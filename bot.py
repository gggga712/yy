import os
import discord
import requests
import logging
import asyncio
import json
import time
import hashlib
import base64
import re
from typing import Optional, Dict, List, Any
from datetime import datetime, timedelta
from collections import defaultdict
from discord.ext import commands, tasks
from discord import app_commands
from discord.ui import View, Button, Select, Modal, TextInput
from dotenv import load_dotenv

load_dotenv()

import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

VERSION = "11.5.0"
TOKEN           = os.getenv("DISCORD_TOKEN")
ALLOWED_ROLE_ID = int(os.getenv("ALLOWED_ROLE_ID", "0"))
ADMIN_ROLE_ID   = int(os.getenv("ADMIN_ROLE_ID", "0"))
LOG_CHANNEL_ID  = int(os.getenv("LOG_CHANNEL_ID", "0"))
ALERT_CHANNEL_ID= int(os.getenv("ALERT_CHANNEL_ID", "0"))
API_URL         = os.getenv("API_URL", "https://02bab1f2-9ec5-4748-8513-c41b0a3759d4-00-3lv2ler3wjcfr.sisko.replit.dev/")
GITHUB_BANS_URL = os.getenv("GITHUB_BANS_URL", "https://raw.githubusercontent.com/code002s/Maincode/refs/heads/main/bans.json")
SERVER_API_KEY  = os.getenv("SERVER_API_KEY", "")

for d in ["banlists", "logs", "config", "temp", "encrypted_data", "appeals"]:
    os.makedirs(d, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(f"logs/bot_{datetime.now().strftime('%Y%m%d')}.log", encoding="utf-8"),
    ],
)
logger = logging.getLogger(__name__)

intents = discord.Intents.default()
bot  = commands.Bot(command_prefix="!", intents=intents)
tree = bot.tree

_ENC_KEY = hashlib.sha256(os.getenv("DISCORD_TOKEN", "kynxss").encode()).digest()

def _xor(data: bytes) -> bytes:
    return bytes(b ^ _ENC_KEY[i % len(_ENC_KEY)] for i, b in enumerate(data))

def encrypt_data(s: str) -> str:
    return base64.b64encode(_xor(s.encode())).decode()

def decrypt_data(s: str) -> str:
    try:
        return _xor(base64.b64decode(s)).decode()
    except Exception:
        return "{}"

_cache: Dict[str, Dict] = {
    "bans":     {"data": None, "ts": 0},
    "players":  {"data": None, "ts": 0},
    "settings": {"data": None, "ts": 0},
}
CACHE_TTL = 30

_rate: Dict = defaultdict(lambda: {"n": 0, "reset": 0.0})
RATE_LIMIT, RATE_WIN = 5, 3

def check_rate(uid: int) -> bool:
    now = time.time()
    r = _rate[uid]
    if now > r["reset"]:
        r["n"] = 0
        r["reset"] = now + RATE_WIN
    r["n"] += 1
    return r["n"] <= RATE_LIMIT

_cmd_stats: Dict = defaultdict(int)
_mod_log: List[Dict] = []

def _log_action(action: str, mod: str, target: str, reason: str = ""):
    _mod_log.append({"action": action, "moderator": mod, "target": target, "reason": reason, "ts": time.time()})
    if len(_mod_log) > 500:
        _mod_log.pop(0)

_temp_bans: List[Dict] = []

def _save_temp():
    with open("config/temp_bans.json", "w") as f:
        json.dump(_temp_bans, f, indent=2)

def _load_temp():
    global _temp_bans
    if os.path.exists("config/temp_bans.json"):
        with open("config/temp_bans.json") as f:
            _temp_bans = json.load(f)

_appeals: List[Dict] = []

def _save_appeals():
    with open("appeals/appeals.json", "w") as f:
        json.dump(_appeals, f, indent=2)

def _load_appeals():
    global _appeals
    if os.path.exists("appeals/appeals.json"):
        with open("appeals/appeals.json") as f:
            _appeals = json.load(f)

class LocalStorage:
    def __init__(self):
        self.path = "encrypted_data/storage.enc"
        self.data: Dict = {}
        self._load()

    def _load(self):
        try:
            if os.path.exists(self.path):
                raw = open(self.path).read().strip()
                self.data = json.loads(decrypt_data(raw)) if raw else {}
        except Exception:
            self.data = {}

    def save(self):
        with open(self.path, "w") as f:
            f.write(encrypt_data(json.dumps(self.data)))

    def get(self, k, default=None): return self.data.get(k, default)
    def set(self, k, v): self.data[k] = v; self.save()
    def delete(self, k): self.data.pop(k, None); self.save()

storage = LocalStorage()

class AssetBlacklist:
    def __init__(self):
        self._bl: Dict[str, bool] = {}
        self._add: List[str] = []
        self._rem: List[str] = []
        self._last = 0.0

    def is_bl(self, aid: str) -> bool: return self._bl.get(str(aid), False)
    def add(self, aid: str): aid = str(aid); self._bl[aid] = True; self._add.append(aid)
    def remove(self, aid: str): aid = str(aid); self._bl[aid] = False; self._rem.append(aid)
    def all(self) -> List[str]: return [k for k, v in self._bl.items() if v]

    async def sync(self):
        if time.time() - self._last < 60: return
        for aid in self._add[:]:
            await _post(f"{API_URL}/add_blacklist", {"asset_id": aid})
            self._add.remove(aid)
        for aid in self._rem[:]:
            await _post(f"{API_URL}/remove_blacklist", {"asset_id": aid})
            self._rem.remove(aid)
        self._last = time.time()

    async def load(self):
        d = await _get(f"{API_URL}/get_blacklist")
        if d and "assets" in d:
            for a in d["assets"]:
                self._bl[str(a)] = True

abl = AssetBlacklist()

def _fix_trailing(s: str) -> str:
    return re.sub(r",\s*([}\]])", r"\1", s)

_API_HEADERS = {"X-API-Key": SERVER_API_KEY} if SERVER_API_KEY else {}

async def _get(url: str, params=None, timeout: int = 10) -> Optional[Any]:
    def _do():
        try:
            r = requests.get(url, params=params, headers=_API_HEADERS, timeout=timeout, verify=False)
            r.raise_for_status()
            t = r.text.strip()
            if not t or not (t[0] in "{["):
                return None
            return json.loads(_fix_trailing(t))
        except Exception as e:
            logger.error(f"GET {url}: {e}")
            return None
    return await asyncio.to_thread(_do)

async def _post(url: str, data: Dict = None, timeout: int = 10) -> Optional[Any]:
    def _do():
        try:
            r = requests.post(url, json=data, headers=_API_HEADERS, timeout=timeout, verify=False)
            r.raise_for_status()
            return r.json()
        except Exception as e:
            logger.error(f"POST {url}: {e}")
            return None
    return await asyncio.to_thread(_do)

async def _github_bans() -> List[Dict]:
    def _do():
        try:
            r = requests.get(GITHUB_BANS_URL, timeout=10, verify=False)
            if r.status_code != 200: return []
            t = r.text.strip()
            if not t.startswith("["): return []
            raw = json.loads(_fix_trailing(t))
            out = []
            for b in raw:
                if not isinstance(b, dict): continue
                if "Roblox" in b and "username" not in b:
                    b["username"] = b.pop("Roblox")
                b.setdefault("banType", b.pop("type", "normal"))
                b.setdefault("duration", -1)
                b.setdefault("reason", "No reason")
                b.setdefault("executor", b.pop("bannedBy", "GitHub"))
                b.setdefault("timestamp", 0)
                out.append(b)
            return out
        except Exception as e:
            logger.error(f"GitHub bans: {e}")
            return []
    return await asyncio.to_thread(_do)

async def _merged_bans() -> List[Dict]:
    api_raw = await _get(f"{API_URL}/get_bans", timeout=10) or []
    if isinstance(api_raw, dict): api_raw = api_raw.get("bans", [])
    gh = await _github_bans()
    out, seen = [], set()
    for b in api_raw + gh:
        uid = str(b.get("userid", ""))
        if uid and uid not in seen:
            seen.add(uid); out.append(b)
    return out

async def _enrich(bans: list) -> list:
    enriched = []
    for i, b in enumerate(bans):
        eb = dict(b)
        uid = str(eb.get("userid", ""))
        un  = eb.get("username", "Unknown")
        eb.setdefault("banType", eb.pop("type", "normal"))
        eb.setdefault("duration", -1)
        eb.setdefault("reason", "No reason")
        if "executor" not in eb:
            eb["executor"] = eb.pop("bannedBy", "System")
        if "timestamp" not in eb:
            eb["timestamp"] = eb.pop("time", 0)
        if uid.isdigit() and (not un or un in ["Unknown", "", "1"]):
            rd = await _roblox_user(uid)
            if rd:
                eb["username"] = rd["name"]
                eb["display_name"] = rd.get("display", rd["name"])
            else:
                eb["username"] = f"User_{uid}"
                eb["display_name"] = f"User_{uid}"
        else:
            eb.setdefault("display_name", un)
        enriched.append(eb)
        if i % 3 == 2: await asyncio.sleep(0.4)
    return enriched

_roblox_cache: Dict = {}
_ROBLOX_CACHE_MAX = 500

async def _roblox_user(uid: str) -> Optional[Dict]:
    if uid in _roblox_cache and time.time() - _roblox_cache[uid]["ts"] < 300:
        return _roblox_cache[uid]["data"]
    if len(_roblox_cache) >= _ROBLOX_CACHE_MAX:
        oldest = min(_roblox_cache, key=lambda k: _roblox_cache[k]["ts"])
        del _roblox_cache[oldest]
    d = await _get(f"https://users.roblox.com/v1/users/{uid}", timeout=5)
    if not d: return None
    th = await _get(f"https://thumbnails.roblox.com/v1/users/avatar-headshot?userIds={uid}&size=420x420&format=Png", timeout=5)
    avatar = th["data"][0]["imageUrl"] if th and th.get("data") else None
    result = {"name": d.get("name", f"User_{uid}"), "display": d.get("displayName", f"User_{uid}"), "avatar": avatar, "created": d.get("created", "Unknown"), "userid": uid}
    _roblox_cache[uid] = {"data": result, "ts": time.time()}
    return result

async def _roblox_by_name(username: str) -> Optional[Dict]:
    d = await _post("https://users.roblox.com/v1/usernames/users", {"usernames": [username], "excludeBannedUsers": False})
    if not d or not d.get("data"): return None
    return await _roblox_user(str(d["data"][0]["id"]))

async def _game_data(place: str) -> Optional[Dict]:
    d = await _get(f"https://games.roblox.com/v1/games/multiget-place-details?placeIds={place}", timeout=10)
    if not d: return None
    g = d[0]
    ic = await _get(f"https://thumbnails.roblox.com/v1/places/gameicons?placeIds={place}&size=512x512&format=Png", timeout=5)
    icon = ic["data"][0]["imageUrl"] if ic and ic.get("data") else None
    return {"name": g.get("name","Unknown"), "description": g.get("description","No description"), "icon": icon, "url": f"https://www.roblox.com/games/{place}"}

class KynxEmbed(discord.Embed):
    def __init__(self, title: str, description: str = "", color: int = 0x00b0ff, **kw):
        desc = str(description or "")
        if len(desc) > 3900: desc = desc[:3897] + "..."
        super().__init__(title=f" {title}", description=f"```{desc}```" if desc else "", color=color, timestamp=datetime.utcnow())
        for k, v in kw.items():
            if v is not None:
                self.add_field(name=k.replace("_"," ").title(), value=str(v), inline=True)
        self.set_footer(text=f"Kynx SS  v{VERSION}")

    @classmethod
    def success(cls, t, d="", **kw): return cls(t, d, 0x00e676, **kw)
    @classmethod
    def error(cls, t, d="", **kw):   return cls(t, d, 0xff1744, **kw)
    @classmethod
    def warn(cls, t, d="", **kw):    return cls(t, d, 0xffa000, **kw)
    @classmethod
    def info(cls, t, d="", **kw):    return cls(t, d, 0x2979ff, **kw)
    @classmethod
    def ban(cls, t, d="", **kw):     return cls(t, d, 0x8b0000, **kw)

ZeroTwoEmbed = KynxEmbed

async def _send_log(embed: discord.Embed):
    if not LOG_CHANNEL_ID: return
    ch = bot.get_channel(LOG_CHANNEL_ID)
    if ch:
        try: await ch.send(embed=embed)
        except Exception as e: logger.error(f"log channel: {e}")

async def _send_alert(embed: discord.Embed):
    if not ALERT_CHANNEL_ID: return
    ch = bot.get_channel(ALERT_CHANNEL_ID)
    if ch:
        try: await ch.send(embed=embed)
        except Exception as e: logger.error(f"alert channel: {e}")

def _auth(i: discord.Interaction) -> bool:
    if ALLOWED_ROLE_ID == 0: return True
    if not isinstance(i.user, discord.Member): return False
    return any(r.id == ALLOWED_ROLE_ID for r in i.user.roles)

def _admin(i: discord.Interaction) -> bool:
    if ADMIN_ROLE_ID == 0: return True
    if not isinstance(i.user, discord.Member): return False
    return any(r.id == ADMIN_ROLE_ID for r in i.user.roles)

def _export(bans: list, fmt: str = "both") -> Dict[str, str]:
    ts  = datetime.now().strftime("%Y%m%d_%H%M%S")
    out: Dict[str, str] = {}
    if fmt in ("json","both"):
        fp = f"banlists/banlist_{ts}.json"
        with open(fp, "w", encoding="utf-8") as f:
            json.dump({"version": VERSION, "total": len(bans), "generated": datetime.now().isoformat(), "bans": bans}, f, indent=2, ensure_ascii=False)
        out["json"] = fp
    if fmt in ("txt","both"):
        fp = f"banlists/banlist_{ts}.txt"
        with open(fp, "w", encoding="utf-8") as f:
            f.write("="*80+"\n")
            f.write(f" KYNX SS BAN LIST v{VERSION}  {datetime.now().strftime('%Y-%m-%d %H:%M')} ".center(80,"=")+"\n")
            f.write(f" Total: {len(bans)} ".center(80,"=")+"\n\n")
            for idx, b in enumerate(bans, 1):
                dur  = b.get("duration",-1)
                ts_b = b.get("timestamp",0)
                try:   date_s = datetime.fromtimestamp(ts_b).strftime("%Y-%m-%d %H:%M") if ts_b else "N/A"
                except: date_s = str(ts_b)
                f.write(f"{''*80}\n")
                f.write(f"#{idx:4d}  {b.get('banType','normal').upper():8}  {b.get('username','?')}")
                f.write(f" (@{b.get('display_name',b.get('username','?'))})\n")
                f.write(f"       ID       : {b.get('userid','?')}\n")
                f.write(f"       Reason   : {b.get('reason','No reason')}\n")
                f.write(f"       Duration : {'Permanent' if dur==-1 else f'{dur} days'}\n")
                f.write(f"       By       : {b.get('executor','Unknown')}\n")
                f.write(f"       Date     : {date_s}\n\n")
        out["txt"] = fp
    return out

class _BV(View):
    def __init__(self, owner, timeout=120):
        super().__init__(timeout=timeout)
        self.owner = owner

    def _own(self, i): return i.user == self.owner
    async def _deny(self, i): await i.response.send_message("Not your session.", ephemeral=True)

class BanSearchModal(Modal, title="Search Bans"):
    q = TextInput(label="Username, ID or reason", max_length=64)
    def __init__(self, v): super().__init__(); self.bv = v
    async def on_submit(self, i):
        self.bv._sq = self.q.value.strip()
        self.bv.page = 0; self.bv._recalc(); self.bv._nav()
        await i.response.edit_message(embed=self.bv._embed(), view=self.bv)

class AppealModal(Modal, title="Ban Appeal"):
    reason   = TextInput(label="Why should you be unbanned?", style=discord.TextStyle.paragraph, max_length=1000)
    evidence = TextInput(label="Evidence / additional info", style=discord.TextStyle.paragraph, required=False, max_length=500)
    def __init__(self, uid, un): super().__init__(); self.uid = str(uid); self.un = un
    async def on_submit(self, i):
        a = {"id": len(_appeals)+1, "userid": self.uid, "username": self.un, "discord_id": str(i.user.id), "discord_name": i.user.name, "reason": self.reason.value, "evidence": self.evidence.value or "None", "status": "pending", "ts": time.time()}
        _appeals.append(a); _save_appeals()
        embed = KynxEmbed.success(" Appeal Submitted", f"Appeal #{a['id']} submitted.")
        await i.response.send_message(embed=embed, ephemeral=True)
        await _send_log(KynxEmbed.warn(" New Appeal", f"#{a['id']}  {self.un} ({self.uid})"))

class MassBanModal(Modal, title="Mass Ban"):
    ids    = TextInput(label="User IDs (one per line)", style=discord.TextStyle.paragraph, max_length=2000)
    reason = TextInput(label="Reason", max_length=256)
    async def on_submit(self, i):
        await i.response.defer(ephemeral=True)
        valid = [x.strip() for x in self.ids.value.splitlines() if x.strip().isdigit()]
        if not valid:
            return await i.followup.send(embed=KynxEmbed.error("No valid IDs", "Enter one numeric ID per line."), ephemeral=True)
        ok = fail = 0
        for uid in valid:
            r = await _post(f"{API_URL}/send_command", {"command":"ban","userid":uid,"reason":self.reason.value,"executor":i.user.name,"banType":"normal","duration":-1})
            if r: ok += 1; _log_action("massban", i.user.name, uid, self.reason.value)
            else: fail += 1
            await asyncio.sleep(0.3)
        embed = KynxEmbed.success("Mass Ban Done", f"Banned {ok} | Failed {fail}", reason=self.reason.value)
        await i.followup.send(embed=embed, ephemeral=True)
        await _send_log(embed)

class ConfirmActionView(_BV):
    def __init__(self, action, uid, reason, username, owner, duration=-1, ban_type="normal", extra=None):
        super().__init__(owner)
        self.action=action; self.uid=uid; self.reason=reason; self.username=username
        self.duration=duration; self.ban_type=ban_type; self.extra=extra or {}

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.danger)
    async def confirm(self, i, btn):
        if not self._own(i): return await self._deny(i)
        btn.disabled=True; btn.label="Processing"
        await i.response.edit_message(view=self)
        try:
            if self.action in ("restart","shutdown"):
                payload = {"command":self.action,"executor":i.user.name}
            elif self.action == "ban":
                payload = {"command":"ban","userid":self.uid,"reason":self.reason,"duration":self.duration,"executor":i.user.name,"banType":self.ban_type}
                if self.extra.get("ban_linked"): payload["ban_linked"]=True
            elif self.action == "mute":
                payload = {"command":"mute","userid":self.uid,"reason":self.reason,"duration":self.duration,"executor":i.user.name}
            else:
                payload = {"command":self.action,"userid":self.uid,"reason":self.reason,"executor":i.user.name}
            await _post(f"{API_URL}/send_command", payload)
            _log_action(self.action, i.user.name, f"{self.username}({self.uid})", self.reason)
            embed = _action_embed(self.action, self.username, self.uid, self.reason, self.duration, self.ban_type, i.user, self.extra)
            await i.edit_original_response(content=None, embed=embed, view=None)
            await _send_log(embed)
            if self.action == "ban" and self.duration > 0:
                _temp_bans.append({"userid":self.uid,"username":self.username,"expires":time.time()+(self.duration*86400),"reason":self.reason,"executor":i.user.name})
                _save_temp()
        except Exception as e:
            await i.edit_original_response(content=f"Error: {e}", view=None)

    @discord.ui.button(label=" Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, i, btn):
        if not self._own(i): return await self._deny(i)
        await i.response.edit_message(content="Cancelled.", embed=None, view=None)

def _action_embed(action, un, uid, reason, dur, bt, mod, extra) -> KynxEmbed:
    target = f"{un} ({uid})"
    if action == "ban":
        dur_t = "Permanent" if dur==-1 else f"{dur} days"
        pfx = "PC " if bt=="pc" else ""
        e = KynxEmbed.ban(f" {pfx}Ban Executed", f"{un} banned {dur_t.lower()}.")
        e.add_field(name=" Target", value=target, inline=True)
        e.add_field(name=" Moderator", value=mod.display_name if hasattr(mod,"display_name") else str(mod), inline=True)
        e.add_field(name=" Reason", value=reason, inline=False)
        e.add_field(name=" Duration", value=dur_t, inline=True)
        if bt=="pc": e.add_field(name=" Type", value="PC Ban (Device-based)", inline=True)
        if extra.get("ban_linked"): e.add_field(name=" Linked", value="All linked accounts banned", inline=True)
    elif action == "kick":
        e = KynxEmbed.warn(" Kicked", f"{un} kicked.")
        e.add_field(name=" Target", value=target, inline=True); e.add_field(name=" Reason", value=reason, inline=True)
    elif action == "warn":
        e = KynxEmbed.warn(" Warned", f"{un} warned.")
        e.add_field(name=" Target", value=target, inline=True); e.add_field(name=" Reason", value=reason, inline=True)
    elif action == "mute":
        dur_t = f"{dur} min" if dur>0 else "Indefinite"
        e = KynxEmbed.warn(" Muted", f"{un} muted {dur_t.lower()}.")
        e.add_field(name=" Target", value=target, inline=True); e.add_field(name=" Duration", value=dur_t, inline=True)
    elif action == "umute":
        e = KynxEmbed.success(" Unmuted", f"{un} unmuted.")
        e.add_field(name=" Target", value=target, inline=True)
    elif action == "restart":
        e = KynxEmbed.warn(" Server Restarting", "Restart command sent.")
    elif action == "shutdown":
        e = KynxEmbed.ban(" Server Shutdown", "Shutdown command sent.")
    elif action in ("announce","broadcast"):
        icon = "" if action=="announce" else ""
        e = KynxEmbed.success(f"{icon} {action.title()} Sent", reason)
    else:
        e = KynxEmbed.success(" Done", f"{action} executed.")
    return e

class BanListView(_BV):
    def __init__(self, bans, owner):
        super().__init__(owner, timeout=300)
        self.bans=bans; self.page=0; self._per=5
        self._ft="all"; self._fd="all"; self._fs="date_desc"; self._sq=""
        self._recalc(); self._nav()

    def _filtered(self):
        f=list(self.bans)
        if self._ft!="all": f=[b for b in f if b.get("banType")==self._ft]
        if self._fd=="permanent": f=[b for b in f if b.get("duration",-1)==-1]
        elif self._fd=="temporary": f=[b for b in f if b.get("duration",-1)>0]
        if self._sq:
            q=self._sq.lower()
            f=[b for b in f if q in b.get("username","").lower() or q in str(b.get("userid","")) or q in b.get("reason","").lower()]
        key_map={"date_desc":(lambda x:x.get("timestamp",0),True),"date_asc":(lambda x:x.get("timestamp",0),False),"name_asc":(lambda x:x.get("username","").lower(),False),"name_desc":(lambda x:x.get("username","").lower(),True)}
        k,rev=key_map.get(self._fs,(lambda x:x.get("timestamp",0),True))
        f.sort(key=k,reverse=rev)
        return f

    def _recalc(self): self._total=max(1,(len(self._filtered())+self._per-1)//self._per)
    def _nav(self):
        self.prev_btn.disabled=self.page<=0
        self.next_btn.disabled=self.page>=self._total-1

    def _embed(self):
        fi=self._filtered()
        s,e=self.page*self._per,min(self.page*self._per+self._per,len(fi))
        stats={"t":len(self.bans),"n":sum(1 for b in self.bans if b.get("banType")!="pc"),"pc":sum(1 for b in self.bans if b.get("banType")=="pc"),"perm":sum(1 for b in self.bans if b.get("duration",-1)==-1),"tmp":sum(1 for b in self.bans if b.get("duration",-1)>0)}
        sq_note=f' |  "{self._sq}"' if self._sq else ""
        em=KynxEmbed.ban(" Ban List",f"Total:{stats['t']} | Normal:{stats['n']} PC:{stats['pc']} | Perm:{stats['perm']} Temp:{stats['tmp']}{sq_note}")
        if not fi: em.add_field(name="No Results",value="No bans match filters.",inline=False); return em
        for idx in range(s,e):
            b=fi[idx]; uid=b.get("userid","?"); un=b.get("username","Unknown"); dn=b.get("display_name",un)
            dur=b.get("duration",-1); ts=b.get("timestamp",0); bt=b.get("banType","normal")
            dur_t="Permanent" if dur==-1 else f"{dur}d"
            try: ds=datetime.fromtimestamp(ts).strftime("%Y-%m-%d") if ts else "N/A"
            except: ds=str(ts)
            icon="" if bt=="pc" else ""
            em.add_field(name=f"#{idx+1} {icon} {un}",value=f"**ID:** `{uid}`\n**Reason:** {b.get('reason','?')[:80]}\n**Dur:** {dur_t} | **By:** {b.get('executor','?')} | **Date:** {ds}",inline=False)
        em.set_footer(text=f"Page {self.page+1}/{self._total} | {self._ft} | v{VERSION}")
        return em

    @discord.ui.button(label="Prev",style=discord.ButtonStyle.secondary,row=0)
    async def prev_btn(self,i,btn):
        if not self._own(i): return await self._deny(i)
        if self.page>0: self.page-=1; self._nav(); await i.response.edit_message(embed=self._embed(),view=self)
        else: await i.response.defer()

    @discord.ui.button(label="Next",style=discord.ButtonStyle.secondary,row=0)
    async def next_btn(self,i,btn):
        if not self._own(i): return await self._deny(i)
        if self.page<self._total-1: self.page+=1; self._nav(); await i.response.edit_message(embed=self._embed(),view=self)
        else: await i.response.defer()

    @discord.ui.button(label="Search",style=discord.ButtonStyle.primary,row=0)
    async def search_btn(self,i,btn):
        if not self._own(i): return await self._deny(i)
        await i.response.send_modal(BanSearchModal(self))

    @discord.ui.button(label="Clear",style=discord.ButtonStyle.secondary,row=0)
    async def clear_btn(self,i,btn):
        if not self._own(i): return await self._deny(i)
        self._sq=""; self.page=0; self._recalc(); self._nav()
        await i.response.edit_message(embed=self._embed(),view=self)

    @discord.ui.select(placeholder="Filter type",row=1,options=[discord.SelectOption(label="All",value="all"),discord.SelectOption(label="Normal",value="normal"),discord.SelectOption(label="PC",value="pc")])
    async def sel_type(self,i,sel):
        if not self._own(i): return await self._deny(i)
        self._ft=sel.values[0]; self.page=0; self._recalc(); self._nav()
        await i.response.edit_message(embed=self._embed(),view=self)

    @discord.ui.select(placeholder="Filter duration",row=2,options=[discord.SelectOption(label="All",value="all"),discord.SelectOption(label="Permanent",value="permanent"),discord.SelectOption(label="Temporary",value="temporary")])
    async def sel_dur(self,i,sel):
        if not self._own(i): return await self._deny(i)
        self._fd=sel.values[0]; self.page=0; self._recalc(); self._nav()
        await i.response.edit_message(embed=self._embed(),view=self)

    @discord.ui.select(placeholder="Sort",row=3,options=[discord.SelectOption(label="Date Newest",value="date_desc"),discord.SelectOption(label="Date Oldest",value="date_asc"),discord.SelectOption(label="Name AZ",value="name_asc"),discord.SelectOption(label="Name ZA",value="name_desc")])
    async def sel_sort(self,i,sel):
        if not self._own(i): return await self._deny(i)
        self._fs=sel.values[0]; self.page=0; self._recalc(); self._nav()
        await i.response.edit_message(embed=self._embed(),view=self)

    @discord.ui.button(label=" Refresh",style=discord.ButtonStyle.primary,row=4)
    async def refresh_btn(self,i,btn):
        if not self._own(i): return await self._deny(i)
        await i.response.defer()
        fresh=await _merged_bans()
        if fresh:
            self.bans=await _enrich(fresh); self.page=0; self._recalc(); self._nav()
            await i.edit_original_response(embed=self._embed(),view=self)

    @discord.ui.button(label=" Export",style=discord.ButtonStyle.success,row=4)
    async def export_btn(self,i,btn):
        if not self._own(i): return await self._deny(i)
        await i.response.defer()
        saved=_export(self.bans)
        em=KynxEmbed.success(" Exported","Banlist saved.")
        em.add_field(name="JSON",value=f"`{os.path.basename(saved['json'])}`",inline=True)
        em.add_field(name="TXT",value=f"`{os.path.basename(saved['txt'])}`",inline=True)
        await i.followup.send(embed=em,ephemeral=True)

    @discord.ui.button(label=" Close",style=discord.ButtonStyle.danger,row=4)
    async def close_btn(self,i,btn):
        if not self._own(i): return await self._deny(i)
        await i.message.delete()

class UnbanView(_BV):
    def __init__(self, uid, un, dn, owner, bt="normal"):
        super().__init__(owner); self.uid=uid; self.un=un; self.dn=dn; self.bt=bt

    @discord.ui.button(label=" Confirm Unban",style=discord.ButtonStyle.success)
    async def confirm(self,i,btn):
        if not self._own(i): return await self._deny(i)
        btn.disabled=True; await i.response.edit_message(view=self)
        cmd="unpcban" if self.bt=="pc" else "unban"
        await _post(f"{API_URL}/send_command",{"command":cmd,"userid":self.uid,"executor":i.user.name})
        pfx="PC " if self.bt=="pc" else ""
        em=KynxEmbed.success(f"{pfx}Unbanned",f"{self.un} unbanned.")
        em.add_field(name=" Target",value=f"{self.un}({self.uid})",inline=True)
        _log_action(cmd,i.user.name,f"{self.un}({self.uid})")
        await i.edit_original_response(content=None,embed=em,view=None); await _send_log(em)

    @discord.ui.button(label=" Cancel",style=discord.ButtonStyle.secondary)
    async def cancel(self,i,btn):
        if not self._own(i): return await self._deny(i)
        await i.response.edit_message(content="Cancelled.",embed=None,view=None)

class PCBanView(_BV):
    def __init__(self, uid, reason, un, dn, owner):
        super().__init__(owner); self.uid=uid; self.reason=reason; self.un=un; self.dn=dn

    @discord.ui.button(label=" Confirm PC Ban",style=discord.ButtonStyle.danger)
    async def confirm(self,i,btn):
        if not self._own(i): return await self._deny(i)
        btn.disabled=True; await i.response.edit_message(view=self)
        await _post(f"{API_URL}/send_command",{"command":"pcban","userid":self.uid,"reason":self.reason,"executor":i.user.name})
        em=KynxEmbed.ban(" PC Ban Executed",f"{self.un} PC banned permanently.")
        em.add_field(name=" Target",value=f"{self.un}(@{self.dn})",inline=True)
        em.add_field(name=" Reason",value=self.reason,inline=True)
        _log_action("pcban",i.user.name,f"{self.un}({self.uid})",self.reason)
        await i.edit_original_response(content=None,embed=em,view=None); await _send_log(em)

    @discord.ui.button(label=" Cancel",style=discord.ButtonStyle.secondary)
    async def cancel(self,i,btn):
        if not self._own(i): return await self._deny(i)
        await i.response.edit_message(content="Cancelled.",embed=None,view=None)

class NoteView(_BV):
    def __init__(self, uid, note, un, dn, owner):
        super().__init__(owner); self.uid=uid; self.note=note; self.un=un; self.dn=dn

    @discord.ui.button(label=" Add Note",style=discord.ButtonStyle.primary)
    async def confirm(self,i,btn):
        if not self._own(i): return await self._deny(i)
        btn.disabled=True; await i.response.edit_message(view=self)
        await _post(f"{API_URL}/send_command",{"command":"addnote","userid":self.uid,"note":self.note,"executor":i.user.name})
        em=KynxEmbed.success(" Note Added",f"Note added to {self.un}.")
        em.add_field(name=" Note",value=self.note,inline=False)
        await i.edit_original_response(content=None,embed=em,view=None)

    @discord.ui.button(label=" Cancel",style=discord.ButtonStyle.secondary)
    async def cancel(self,i,btn):
        if not self._own(i): return await self._deny(i)
        await i.response.edit_message(content="Cancelled.",embed=None,view=None)

class CleanNotesView(_BV):
    def __init__(self, uid, un, dn, owner):
        super().__init__(owner); self.uid=uid; self.un=un; self.dn=dn

    @discord.ui.button(label=" Confirm Clean",style=discord.ButtonStyle.danger)
    async def confirm(self,i,btn):
        if not self._own(i): return await self._deny(i)
        btn.disabled=True; await i.response.edit_message(view=self)
        await _post(f"{API_URL}/send_command",{"command":"cleannotes","userid":self.uid,"executor":i.user.name})
        em=KynxEmbed.success(" Notes Cleared",f"All notes for {self.un} removed.")
        await i.edit_original_response(content=None,embed=em,view=None)

    @discord.ui.button(label=" Cancel",style=discord.ButtonStyle.secondary)
    async def cancel(self,i,btn):
        if not self._own(i): return await self._deny(i)
        await i.response.edit_message(content="Cancelled.",embed=None,view=None)

class AnnounceView(_BV):
    def __init__(self, msg, owner): super().__init__(owner); self.msg=msg

    @discord.ui.button(label=" Send",style=discord.ButtonStyle.primary)
    async def confirm(self,i,btn):
        if not self._own(i): return await self._deny(i)
        btn.disabled=True; await i.response.edit_message(view=self)
        await _post(f"{API_URL}/send_command",{"command":"announce","message":self.msg,"executor":i.user.name})
        em=KynxEmbed.success(" Announced",f"Message: {self.msg}")
        await i.edit_original_response(content=None,embed=em,view=None)

    @discord.ui.button(label=" Cancel",style=discord.ButtonStyle.secondary)
    async def cancel(self,i,btn):
        if not self._own(i): return await self._deny(i)
        await i.response.edit_message(content="Cancelled.",embed=None,view=None)

class BroadcastView(_BV):
    def __init__(self, msg, owner): super().__init__(owner); self.msg=msg

    @discord.ui.button(label=" Send",style=discord.ButtonStyle.primary)
    async def confirm(self,i,btn):
        if not self._own(i): return await self._deny(i)
        btn.disabled=True; await i.response.edit_message(view=self)
        await _post(f"{API_URL}/send_command",{"command":"broadcast","message":self.msg,"executor":i.user.name})
        em=KynxEmbed.info(" Broadcast Sent",f"Message: {self.msg}")
        await i.edit_original_response(content=None,embed=em,view=None)

    @discord.ui.button(label=" Cancel",style=discord.ButtonStyle.secondary)
    async def cancel(self,i,btn):
        if not self._own(i): return await self._deny(i)
        await i.response.edit_message(content="Cancelled.",embed=None,view=None)

class WarnView(_BV):
    def __init__(self, uid, reason, un, owner):
        super().__init__(owner); self.uid=uid; self.reason=reason; self.un=un

    @discord.ui.button(label=" Confirm Warn",style=discord.ButtonStyle.secondary)
    async def confirm(self,i,btn):
        if not self._own(i): return await self._deny(i)
        btn.disabled=True; await i.response.edit_message(view=self)
        await _post(f"{API_URL}/send_command",{"command":"warn","userid":self.uid,"reason":self.reason,"executor":i.user.name})
        em=KynxEmbed.warn(" Warned",f"{self.un} warned.")
        em.add_field(name=" Reason",value=self.reason,inline=True)
        _log_action("warn",i.user.name,f"{self.un}({self.uid})",self.reason)
        await i.edit_original_response(content=None,embed=em,view=None); await _send_log(em)

    @discord.ui.button(label=" Cancel",style=discord.ButtonStyle.secondary)
    async def cancel(self,i,btn):
        if not self._own(i): return await self._deny(i)
        await i.response.edit_message(content="Cancelled.",embed=None,view=None)

class ClearBlView(_BV):
    def __init__(self, count, owner): super().__init__(owner); self.count=count

    @discord.ui.button(label=" Confirm Clear",style=discord.ButtonStyle.danger)
    async def confirm(self,i,btn):
        if not self._own(i): return await self._deny(i)
        btn.disabled=True; await i.response.edit_message(view=self)
        for a in abl.all(): abl.remove(a)
        await abl.sync()
        await i.edit_original_response(embed=KynxEmbed.success(" Cleared",f"{self.count} assets removed."),view=None)

    @discord.ui.button(label=" Cancel",style=discord.ButtonStyle.secondary)
    async def cancel(self,i,btn):
        if not self._own(i): return await self._deny(i)
        await i.response.edit_message(content="Cancelled.",embed=None,view=None)

class AppealActionView(_BV):
    def __init__(self, aid, owner): super().__init__(owner); self.aid=aid

    @discord.ui.button(label=" Approve",style=discord.ButtonStyle.success)
    async def approve(self,i,btn):
        if not self._own(i): return await self._deny(i)
        for a in _appeals:
            if a["id"]==self.aid:
                a.update({"status":"approved","reviewed_by":i.user.name,"reviewed_at":time.time()}); _save_appeals()
                return await i.response.edit_message(embed=KynxEmbed.success(f" Appeal #{self.aid} Approved",""),view=None)
        await i.response.send_message("Not found.",ephemeral=True)

    @discord.ui.button(label=" Deny",style=discord.ButtonStyle.danger)
    async def deny(self,i,btn):
        if not self._own(i): return await self._deny(i)
        for a in _appeals:
            if a["id"]==self.aid:
                a.update({"status":"denied","reviewed_by":i.user.name,"reviewed_at":time.time()}); _save_appeals()
                return await i.response.edit_message(embed=KynxEmbed.error(f" Appeal #{self.aid} Denied",""),view=None)
        await i.response.send_message("Not found.",ephemeral=True)

# ============================================================
# WHITELIST VIEWS (v11.5.0)
# ============================================================
class WhitelistAddView(_BV):
    def __init__(self, uid, un, owner):
        super().__init__(owner); self.uid=uid; self.un=un

    @discord.ui.button(label=" Confirm Whitelist", style=discord.ButtonStyle.success)
    async def confirm(self, i, btn):
        if not self._own(i): return await self._deny(i)
        btn.disabled=True; await i.response.edit_message(view=self)
        r = await _post(f"{API_URL}/add_whitelist", {"userid": self.uid})
        if r and r.get("status") == "added":
            em = KynxEmbed.success(" Whitelisted", f"{self.un} added to whitelist.")
            em.add_field(name=" Player", value=f"{self.un} (`{self.uid}`)", inline=True)
            em.add_field(name=" By", value=i.user.display_name, inline=True)
            _log_action("whitelist", i.user.name, f"{self.un}({self.uid})")
            await _send_log(em)
        else:
            em = KynxEmbed.error(" Failed", "Failed to whitelist player.")
        await i.edit_original_response(content=None, embed=em, view=None)

    @discord.ui.button(label=" Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, i, btn):
        if not self._own(i): return await self._deny(i)
        await i.response.edit_message(content="Cancelled.", embed=None, view=None)

class WhitelistRemoveView(_BV):
    def __init__(self, uid, un, owner):
        super().__init__(owner); self.uid=uid; self.un=un

    @discord.ui.button(label=" Confirm Remove", style=discord.ButtonStyle.danger)
    async def confirm(self, i, btn):
        if not self._own(i): return await self._deny(i)
        btn.disabled=True; await i.response.edit_message(view=self)
        r = await _post(f"{API_URL}/remove_whitelist", {"userid": self.uid})
        if r and r.get("status") == "removed":
            em = KynxEmbed.warn(" Removed from Whitelist", f"{self.un} removed from whitelist.")
            em.add_field(name=" Player", value=f"{self.un} (`{self.uid}`)", inline=True)
            em.add_field(name=" By", value=i.user.display_name, inline=True)
            _log_action("unwhitelist", i.user.name, f"{self.un}({self.uid})")
            await _send_log(em)
        else:
            em = KynxEmbed.error(" Failed", "Failed to remove from whitelist.")
        await i.edit_original_response(content=None, embed=em, view=None)

    @discord.ui.button(label=" Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, i, btn):
        if not self._own(i): return await self._deny(i)
        await i.response.edit_message(content="Cancelled.", embed=None, view=None)

# ============================================================
# TASKS
# ============================================================
@tasks.loop(minutes=5)
async def task_sync_bl(): await abl.sync(); storage.save()

@tasks.loop(minutes=1)
async def task_cache():
    try:
        p = await _get(f"{API_URL}/get_players",timeout=5)
        if p: _cache["players"]={"data":p,"ts":time.time()}
        b = await _get(f"{API_URL}/get_bans",timeout=5)
        if b: _cache["bans"]={"data":b,"ts":time.time()}
    except Exception as e: logger.error(f"cache: {e}")

@tasks.loop(hours=1)
async def task_cleanup():
    now = time.time()
    for folder in ["temp", "banlists", "logs"]:
        if not os.path.exists(folder): continue
        for fn in os.listdir(folder):
            try:
                fp = os.path.join(folder, fn)
                age = now - os.path.getmtime(fp)
                max_age = 604800 if folder=="logs" else 259200 if folder=="banlists" else 86400
                if age > max_age: os.remove(fp)
            except Exception: pass

@tasks.loop(minutes=5)
async def task_tempbans():
    now=time.time()
    expired=[t for t in _temp_bans if t.get("expires",0)<=now]
    for t in expired:
        r=await _post(f"{API_URL}/send_command",{"command":"unban","userid":t["userid"],"executor":"AutoUnban"})
        if r:
            _temp_bans.remove(t)
            await _send_log(KynxEmbed.success(" Auto-Unban",f"{t['username']} ({t['userid']}) temp ban expired."))
    if expired: _save_temp()

_empty_since: Optional[float] = None
_alerted = False

@tasks.loop(minutes=2)
async def task_monitor():
    global _empty_since, _alerted
    try:
        d=_cache["players"].get("data") or {}
        cnt=d.get("count",-1)
        if cnt==0:
            if _empty_since is None: _empty_since=time.time()
            elif not _alerted and time.time()-_empty_since>600:
                await _send_alert(KynxEmbed.warn(" Server Alert","Server empty for 10+ min."))
                _alerted=True
        else: _empty_since=None; _alerted=False
    except Exception as e: logger.error(f"monitor: {e}")

# ============================================================
# SLASH COMMANDS  PLAYER
# ============================================================
@tree.command(name="kick",description="Kick a player")
@app_commands.describe(userid="Roblox UserID",reason="Reason")
async def cmd_kick(i,userid:str,reason:str):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    if not check_rate(i.user.id): return await i.response.send_message("Rate limited!",ephemeral=True)
    await i.response.defer()
    if not userid.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    d=await _roblox_user(userid)
    if not d: return await i.followup.send(embed=KynxEmbed.error("Not Found",f"ID `{userid}` not found."))
    em=KynxEmbed.warn("Confirm Kick",f"Kick **{d['name']}**?")
    em.add_field(name=" Target",value=f"{d['name']}(@{d['display']})",inline=True)
    em.add_field(name=" Reason",value=reason,inline=True)
    if d["avatar"]: em.set_thumbnail(url=d["avatar"])
    await i.followup.send(embed=em,view=ConfirmActionView("kick",userid,reason,d["name"],i.user))

@tree.command(name="kickall",description="Kick all players from the server (Admin)")
@app_commands.describe(reason="Reason for kicking all players")
async def cmd_kickall(i,reason:str="Server maintenance"):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    if not check_rate(i.user.id): return await i.response.send_message("Rate limited!",ephemeral=True)
    await i.response.defer()
    r=await _post(f"{API_URL}/send_command",{"command":"kickall","reason":reason,"executor":i.user.name})
    if r and r.get("success"):
        kicked=r.get("kicked",0)
        em=KynxEmbed.warn(" Kicked All",f"Kicked **{kicked}** player(s).")
        em.add_field(name=" Reason",value=reason,inline=True)
        em.add_field(name=" By",value=i.user.display_name,inline=True)
        _log_action("kickall",i.user.name,"all",reason)
        await _send_log(em)
    else:
        em=KynxEmbed.error(" Failed","Could not kick all players.")
    await i.followup.send(embed=em)

@tree.command(name="warn",description="Warn a player")
@app_commands.describe(userid="Roblox UserID",reason="Reason")
async def cmd_warn(i,userid:str,reason:str):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    if not check_rate(i.user.id): return await i.response.send_message("Rate limited!",ephemeral=True)
    await i.response.defer()
    if not userid.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    d=await _roblox_user(userid)
    if not d: return await i.followup.send(embed=KynxEmbed.error("Not Found",f"ID `{userid}` not found."))
    em=KynxEmbed.warn("Confirm Warn",f"Warn **{d['name']}**?")
    em.add_field(name=" Target",value=f"{d['name']}(@{d['display']})",inline=True)
    em.add_field(name=" Reason",value=reason,inline=True)
    if d["avatar"]: em.set_thumbnail(url=d["avatar"])
    await i.followup.send(embed=em,view=WarnView(userid,reason,d["name"],i.user))

@tree.command(name="mute",description="Mute a player")
@app_commands.describe(userid="Roblox UserID",duration="Minutes (0=indefinite)",reason="Reason")
async def cmd_mute(i,userid:str,duration:int,reason:str):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    if not check_rate(i.user.id): return await i.response.send_message("Rate limited!",ephemeral=True)
    await i.response.defer()
    if not userid.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    d=await _roblox_user(userid); un=d["name"] if d else f"User_{userid}"
    em=KynxEmbed.warn("Confirm Mute",f"Mute **{un}**?")
    em.add_field(name=" Duration",value=f"{duration} min" if duration else "Indefinite",inline=True)
    em.add_field(name=" Reason",value=reason,inline=True)
    await i.followup.send(embed=em,view=ConfirmActionView("mute",userid,reason,un,i.user,duration=duration))

@tree.command(name="umute",description="Unmute a player")
@app_commands.describe(userid="Roblox UserID")
async def cmd_umute(i,userid:str):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    await i.response.defer()
    if not userid.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    d=await _roblox_user(userid); un=d["name"] if d else f"User_{userid}"
    await i.followup.send(embed=KynxEmbed.success("Confirm Unmute",f"Unmute **{un}**?"),view=ConfirmActionView("umute",userid,"Unmuted",un,i.user))

@tree.command(name="addnote",description="Add a note to a player")
@app_commands.describe(userid="Roblox UserID",note="Note")
async def cmd_addnote(i,userid:str,note:str):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    await i.response.defer()
    if not userid.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    d=await _roblox_user(userid)
    if not d: return await i.followup.send(embed=KynxEmbed.error("Not Found",f"ID `{userid}` not found."))
    em=KynxEmbed.info("Confirm Note",f"Add note to **{d['name']}**?")
    em.add_field(name=" Note",value=note,inline=False)
    if d["avatar"]: em.set_thumbnail(url=d["avatar"])
    await i.followup.send(embed=em,view=NoteView(userid,note,d["name"],d["display"],i.user))

@tree.command(name="getnotes",description="Get player notes")
@app_commands.describe(userid="Roblox UserID")
async def cmd_getnotes(i,userid:str):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    await i.response.defer()
    if not userid.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    d=await _roblox_user(userid); un=d["name"] if d else f"User_{userid}"
    r=await _post(f"{API_URL}/send_command",{"command":"playerinfo","userid":userid})
    em=KynxEmbed.info(" Player Notes",f"Notes for **{un}**")
    if d and d["avatar"]: em.set_thumbnail(url=d["avatar"])
    notes=(r or {}).get("info",{}).get("notes",[]) if r else []
    if notes:
        for idx,n in enumerate(notes[:10],1):
            em.add_field(name=f"#{idx}  {n.get('date','?')}", value=f"{n.get('note','')} | by {n.get('executor','?')}",inline=False)
    else: em.add_field(name="Empty",value="No notes found.",inline=False)
    await i.followup.send(embed=em)

@tree.command(name="cleannotes",description="Remove all player notes (Admin)")
@app_commands.describe(userid="Roblox UserID")
async def cmd_cleannotes(i,userid:str):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    await i.response.defer()
    if not userid.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    d=await _roblox_user(userid)
    if not d: return await i.followup.send(embed=KynxEmbed.error("Not Found","User not found."))
    em=KynxEmbed.warn("Confirm Clean Notes",f"Clear ALL notes for **{d['name']}**?")
    em.add_field(name=" Warning",value="Cannot be undone!",inline=False)
    if d["avatar"]: em.set_thumbnail(url=d["avatar"])
    await i.followup.send(embed=em,view=CleanNotesView(userid,d["name"],d["display"],i.user))

@tree.command(name="userlogs",description="View player mod history")
@app_commands.describe(userid="Roblox UserID",limit="Entries (default 10)")
async def cmd_userlogs(i,userid:str,limit:int=10):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    await i.response.defer()
    if not userid.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    d=await _roblox_user(userid); un=d["name"] if d else f"User_{userid}"
    logs=await _get(f"{API_URL}/user_logs?userid={userid}")
    em=KynxEmbed.info(" User Logs",f"History for **{un}**")
    if d and d["avatar"]: em.set_thumbnail(url=d["avatar"])
    if logs and isinstance(logs,list):
        for l in logs[:limit]:
            em.add_field(name=f"{l.get('action','?').title()}  {l.get('date','?')}",value=l.get('reason','No reason'),inline=False)
    else: em.add_field(name="Empty",value="No logs found.",inline=False)
    await i.followup.send(embed=em)

@tree.command(name="userinfo",description="Roblox user profile")
@app_commands.describe(userid="Roblox UserID")
async def cmd_userinfo(i,userid:str):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    await i.response.defer()
    if not userid.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    d=await _roblox_user(userid)
    if not d: return await i.followup.send(embed=KynxEmbed.error("Not Found",f"ID `{userid}` not found."))
    bans=await _merged_bans()
    ban=next((b for b in bans if str(b.get("userid"))==userid),None)
    em=KynxEmbed.info(" User Info",d["name"])
    if d["avatar"]: em.set_thumbnail(url=d["avatar"])
    em.add_field(name="Username",value=d["name"],inline=True)
    em.add_field(name="Display",value=d["display"],inline=True)
    em.add_field(name="UserID",value=f"`{userid}`",inline=True)
    em.add_field(name="Created",value=str(d.get("created","?"))[:10],inline=True)
    if ban:
        em.add_field(name=" Status",value="PC Banned" if ban.get("banType")=="pc" else "Banned",inline=True)
        em.add_field(name=" Reason",value=ban.get("reason","?"),inline=False)
    else: em.add_field(name=" Status",value=" Not Banned",inline=True)
    await i.followup.send(embed=em)

@tree.command(name="finduser",description="Look up Roblox user by username")
@app_commands.describe(username="Roblox username")
async def cmd_finduser(i,username:str):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    await i.response.defer()
    d=await _roblox_by_name(username)
    if not d: return await i.followup.send(embed=KynxEmbed.error("Not Found",f"Username `{username}` not found."))
    em=KynxEmbed.info(" User Found",d["name"])
    if d["avatar"]: em.set_thumbnail(url=d["avatar"])
    em.add_field(name="Username",value=d["name"],inline=True)
    em.add_field(name="Display",value=d["display"],inline=True)
    em.add_field(name="UserID",value=f"`{d['userid']}`",inline=True)
    em.add_field(name="Created",value=str(d.get("created","?"))[:10],inline=True)
    await i.followup.send(embed=em)

@tree.command(name="gameinfo",description="Roblox game info")
@app_commands.describe(placeid="Roblox Place ID")
async def cmd_gameinfo(i,placeid:str):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    await i.response.defer()
    if not placeid.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    g=await _game_data(placeid)
    if not g: return await i.followup.send(embed=KynxEmbed.error("Not Found",f"Place `{placeid}` not found."))
    em=KynxEmbed.info(" Game Info",g["name"])
    if g.get("icon"): em.set_thumbnail(url=g["icon"])
    em.add_field(name="Place ID",value=f"`{placeid}`",inline=True)
    em.add_field(name="URL",value=f"[Open]({g['url']})",inline=True)
    desc=g["description"][:100]+("" if len(g["description"])>100 else "")
    em.add_field(name="Description",value=desc or "None",inline=False)
    p=await _get(f"{API_URL}/get_players",timeout=5)
    if p: em.add_field(name="Online",value=str(p.get("count",0)),inline=True)
    await i.followup.send(embed=em)

# ============================================================
# SLASH COMMANDS  BANS
# ============================================================
@tree.command(name="ban",description="Ban a player")
@app_commands.describe(userid="Roblox UserID",reason="Reason",duration="Days (-1=permanent)",ban_type="normal or pc",ban_linked="Also ban linked accounts")
async def cmd_ban(i,userid:str,reason:str,duration:int=-1,ban_type:str="normal",ban_linked:bool=False):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    if not check_rate(i.user.id): return await i.response.send_message("Rate limited!",ephemeral=True)
    await i.response.defer()
    if not userid.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    d=await _roblox_user(userid)
    if not d: return await i.followup.send(embed=KynxEmbed.error("Not Found",f"ID `{userid}` not found."))
    if ban_type not in ("normal","pc"): ban_type="normal"
    dur_t="Permanent" if duration==-1 else f"{duration} days"
    em=KynxEmbed.ban(f"Confirm {'PC ' if ban_type=='pc' else ''}Ban",f"Ban **{d['name']}**  {dur_t}?")
    em.add_field(name=" Target",value=f"{d['name']}(@{d['display']})",inline=True)
    em.add_field(name=" Reason",value=reason,inline=True)
    em.add_field(name=" Duration",value=dur_t,inline=True)
    if ban_linked: em.add_field(name=" Linked",value="All linked accounts too",inline=True)
    if d["avatar"]: em.set_thumbnail(url=d["avatar"])
    await i.followup.send(embed=em,view=ConfirmActionView("ban",userid,reason,d["name"],i.user,duration,ban_type,{"ban_linked":ban_linked}))

@tree.command(name="banall",description="Full ban across all systems (Admin)")
@app_commands.describe(userid="Roblox UserID",reason="Reason")
async def cmd_banall(i,userid:str,reason:str):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    if not check_rate(i.user.id): return await i.response.send_message("Rate limited!",ephemeral=True)
    await i.response.defer()
    if not userid.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    d=await _roblox_user(userid)
    if not d: return await i.followup.send(embed=KynxEmbed.error("Not Found",f"ID `{userid}` not found."))
    r=await _post(f"{API_URL}/send_command",{"command":"banall","userid":userid,"reason":reason,"executor":i.user.name,"username":d["name"]})
    if r and r.get("success"):
        det=r.get("details",{})
        em=KynxEmbed.ban(" Full Ban Executed",f"{d['name']} banned across all systems.")
        em.add_field(name=" Target",value=f"{d['name']}(`{userid}`)",inline=True)
        em.add_field(name=" Reason",value=reason,inline=False)
        em.add_field(name=" PC Ban",value="" if det.get("pcBan") else "",inline=True)
        em.add_field(name=" Normal Ban",value="" if det.get("normalBan") else "",inline=True)
        em.add_field(name=" Official API",value="" if det.get("officialBan") else "",inline=True)
        em.add_field(name=" Linked Banned",value=str(det.get("linkedBanned",0)),inline=True)
        em.add_field(name=" Kicked",value="" if det.get("playerKicked") else "N/A",inline=True)
        if d["avatar"]: em.set_thumbnail(url=d["avatar"])
        _log_action("banall",i.user.name,f"{d['name']}({userid})",reason)
        await _send_log(em)
    else:
        em=KynxEmbed.error(" Failed","Could not execute full ban.")
    await i.followup.send(embed=em)

@tree.command(name="banbyname",description="Ban a player by username (must be online)")
@app_commands.describe(username="Roblox username",reason="Reason",duration="Days (-1=permanent)")
async def cmd_banbyname(i,username:str,reason:str,duration:int=-1):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    if not check_rate(i.user.id): return await i.response.send_message("Rate limited!",ephemeral=True)
    await i.response.defer()
    r=await _post(f"{API_URL}/send_command",{"command":"ban_by_name","username":username,"reason":reason,"duration":duration,"executor":i.user.name})
    if r and r.get("success"):
        em=KynxEmbed.ban(" Banned by Name",f"{username} banned.")
        em.add_field(name=" Reason",value=reason,inline=True)
        em.add_field(name=" Duration",value="Permanent" if duration==-1 else f"{duration}d",inline=True)
        _log_action("ban_by_name",i.user.name,username,reason)
        await _send_log(em)
    else:
        msg=(r or {}).get("message","Player not found online or ban failed.")
        em=KynxEmbed.error(" Failed",msg)
    await i.followup.send(embed=em)

@tree.command(name="banhistory",description="View a player's ban history")
@app_commands.describe(userid="Roblox UserID")
async def cmd_banhistory(i,userid:str):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    await i.response.defer()
    if not userid.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    d=await _roblox_user(userid); un=d["name"] if d else f"User_{userid}"
    r=await _post(f"{API_URL}/send_command",{"command":"ban_history","userid":userid})
    em=KynxEmbed.info(" Ban History",f"History for **{un}**")
    if d and d["avatar"]: em.set_thumbnail(url=d["avatar"])
    history=(r or {}).get("history",[])
    if history:
        for idx,h in enumerate(history[:10],1):
            dur=h.get("duration",-1)
            dur_t="Permanent" if dur==-1 else f"{dur}d"
            em.add_field(
                name=f"#{idx} {h.get('action','ban').upper()}  {h.get('date','?')}",
                value=f"Reason: {h.get('reason','?')} | By: {h.get('executor','?')} | {dur_t}",
                inline=False
            )
    else: em.add_field(name="Empty",value="No ban history found.",inline=False)
    await i.followup.send(embed=em)

@tree.command(name="unban",description="Unban a player")
@app_commands.describe(userid="Roblox UserID",ban_type="normal, pc, or auto")
async def cmd_unban(i,userid:str,ban_type:str="auto"):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    if not check_rate(i.user.id): return await i.response.send_message("Rate limited!",ephemeral=True)
    await i.response.defer()
    if not userid.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    bans=await _merged_bans()
    ban=next((b for b in bans if str(b.get("userid"))==userid),None)
    if not ban: return await i.followup.send(embed=KynxEmbed.warn("Not Banned",f"UserID `{userid}` is not banned."))
    d=await _roblox_user(userid)
    un=d["name"] if d else ban.get("username","Unknown")
    dn=d["display"] if d else ban.get("display_name",un)
    bt=ban.get("banType","normal") if ban_type=="auto" else ban_type
    em=KynxEmbed.warn(f"Confirm {'PC ' if bt=='pc' else ''}Unban",f"Unban **{un}**?")
    em.add_field(name=" Original Reason",value=ban.get("reason","?"),inline=False)
    em.add_field(name=" Banned By",value=ban.get("executor","?"),inline=True)
    em.add_field(name=" Type",value="PC" if bt=="pc" else "Normal",inline=True)
    if d and d["avatar"]: em.set_thumbnail(url=d["avatar"])
    await i.followup.send(embed=em,view=UnbanView(userid,un,dn,i.user,bt))

@tree.command(name="pcban",description="PC Ban a player (device-based, permanent)")
@app_commands.describe(userid="Roblox UserID",reason="Reason")
async def cmd_pcban(i,userid:str,reason:str):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    if not check_rate(i.user.id): return await i.response.send_message("Rate limited!",ephemeral=True)
    await i.response.defer()
    if not userid.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    d=await _roblox_user(userid)
    if not d: return await i.followup.send(embed=KynxEmbed.error("Not Found",f"ID `{userid}` not found."))
    bans=await _merged_bans()
    if next((b for b in bans if str(b.get("userid"))==userid),None):
        return await i.followup.send(embed=KynxEmbed.warn("Already Banned",f"{d['name']} is already banned."))
    em=KynxEmbed.ban("Confirm PC Ban",f"PC Ban **{d['name']}** permanently?")
    em.add_field(name=" Note",value="Device-based. Cannot rejoin even on other accounts.",inline=False)
    em.add_field(name=" Reason",value=reason,inline=True)
    if d["avatar"]: em.set_thumbnail(url=d["avatar"])
    await i.followup.send(embed=em,view=PCBanView(userid,reason,d["name"],d["display"],i.user))

@tree.command(name="unpcban",description="Remove PC ban")
@app_commands.describe(userid="Roblox UserID")
async def cmd_unpcban(i,userid:str):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    await i.response.defer()
    if not userid.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    d=await _roblox_user(userid); un=d["name"] if d else f"User_{userid}"; dn=d["display"] if d else un
    em=KynxEmbed.warn("Confirm PC Unban",f"Remove PC Ban for **{un}**?")
    if d and d["avatar"]: em.set_thumbnail(url=d["avatar"])
    await i.followup.send(embed=em,view=UnbanView(userid,un,dn,i.user,"pc"))

@tree.command(name="banasync",description="Quick-ban without confirmation")
@app_commands.describe(userid="Roblox UserID",reason="Reason")
async def cmd_banasync(i,userid:str,reason:str):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    if not check_rate(i.user.id): return await i.response.send_message("Rate limited!",ephemeral=True)
    await i.response.defer()
    d=await _roblox_user(userid); un=d["name"] if d else f"User_{userid}"
    r=await _post(f"{API_URL}/send_command",{"command":"ban","userid":userid,"reason":reason,"executor":i.user.name,"username":un,"banType":"normal"})
    em=KynxEmbed.success(" Banned",f"{un} banned.",reason=reason) if r else KynxEmbed.error(" Failed","Could not ban.")
    if r: _log_action("ban",i.user.name,f"{un}({userid})",reason); await _send_log(em)
    await i.followup.send(embed=em)

@tree.command(name="unbanasync",description="Quick-unban without confirmation")
@app_commands.describe(userid="Roblox UserID")
async def cmd_unbanasync(i,userid:str):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    await i.response.defer()
    d=await _roblox_user(userid); un=d["name"] if d else f"User_{userid}"
    r=await _post(f"{API_URL}/send_command",{"command":"unban","userid":userid,"executor":i.user.name})
    em=KynxEmbed.success("Unbanned",f"{un} unbanned.") if r else KynxEmbed.error("Failed","Could not unban.")
    await i.followup.send(embed=em)

@tree.command(name="banlist",description="View all bans with filters and search")
async def cmd_banlist(i):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    if not check_rate(i.user.id): return await i.response.send_message("Rate limited!",ephemeral=True)
    await i.response.defer()
    bans=await _merged_bans()
    if not bans: return await i.followup.send(embed=KynxEmbed.warn("Empty","No bans found."))
    enriched=await _enrich(bans)
    v=BanListView(enriched,i.user)
    await i.followup.send(embed=v._embed(),view=v)

@tree.command(name="isbanned",description="Quick ban status check")
@app_commands.describe(userid="Roblox UserID")
async def cmd_isbanned(i,userid:str):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    await i.response.defer()
    if not userid.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    bans=await _merged_bans()
    ban=next((b for b in bans if str(b.get("userid"))==userid),None)
    d=await _roblox_user(userid); un=d["name"] if d else f"User_{userid}"
    if ban:
        dur=ban.get("duration",-1)
        em=KynxEmbed.ban("Player Banned",f"{un} is banned.")
        em.add_field(name="Reason",value=ban.get("reason","?"),inline=False)
        em.add_field(name="Duration",value="Permanent" if dur==-1 else f"{dur} days",inline=True)
        em.add_field(name="Banned By",value=ban.get("executor","?"),inline=True)
        em.add_field(name="Type",value="PC Ban" if ban.get("banType")=="pc" else "Normal",inline=True)
    else: em=KynxEmbed.success(" Not Banned",f"{un} is not banned.")
    if d and d["avatar"]: em.set_thumbnail(url=d["avatar"])
    await i.followup.send(embed=em)

@tree.command(name="massban",description="Ban multiple players at once (Admin)")
async def cmd_massban(i):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    await i.response.send_modal(MassBanModal())

@tree.command(name="tempbans",description="View active temporary bans")
async def cmd_tempbans(i):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    await i.response.defer(ephemeral=True)
    now=time.time()
    active=[t for t in _temp_bans if t.get("expires",0)>now]
    em=KynxEmbed.info(" Temp Bans",f"{len(active)} active")
    for t in active[:10]:
        rem=t["expires"]-now
        em.add_field(name=f"{t.get('username','?')} ({t.get('userid','?')})",value=f"Reason: {t.get('reason','?')} | Expires: {int(rem//3600)}h {int((rem%3600)//60)}m | By: {t.get('executor','?')}",inline=False)
    if not active: em.add_field(name="Empty",value="No active temp bans.",inline=False)
    await i.followup.send(embed=em,ephemeral=True)

@tree.command(name="syncbans",description="Sync bans from GitHub (Admin)")
async def cmd_syncbans(i):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    await i.response.defer()
    gh=await _github_bans()
    if not gh: return await i.followup.send(embed=KynxEmbed.error("Error","Failed to fetch GitHub bans."))
    cur=await _get(f"{API_URL}/get_bans",timeout=10) or []
    if isinstance(cur,dict): cur=cur.get("bans",[])
    existing={str(b.get("userid")) for b in cur if b.get("userid")}
    added=fail=0
    for b in gh:
        uid=str(b.get("userid",""))
        if uid and uid not in existing:
            r=await _post(f"{API_URL}/send_command",{"command":"ban","userid":uid,"reason":b.get("reason","GitHub import"),"executor":i.user.name,"username":b.get("username",f"User_{uid}"),"banType":b.get("banType","normal"),"duration":b.get("duration",-1)})
            if r: added+=1
            else: fail+=1
            await asyncio.sleep(0.2)
    await i.followup.send(embed=KynxEmbed.success(" Synced",f"Added {added} | Failed {fail}"))

@tree.command(name="linkaccounts",description="Link two accounts (Admin)")
@app_commands.describe(userid="Primary UserID",target_userid="Account to link")
async def cmd_link(i,userid:str,target_userid:str):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    await i.response.defer()
    r=await _post(f"{API_URL}/send_command",{"command":"link_accounts","userid":userid,"target_userid":target_userid,"executor":i.user.name})
    em=KynxEmbed.success(" Linked",f"`{userid}`  `{target_userid}`") if (r and r.get("success")) else KynxEmbed.error(" Failed","Could not link.")
    await i.followup.send(embed=em)

@tree.command(name="appeal",description="Submit a ban appeal")
@app_commands.describe(userid="Your Roblox UserID")
async def cmd_appeal(i,userid:str):
    if not userid.isdigit(): return await i.response.send_message(embed=KynxEmbed.error("Invalid ID","Numbers only."),ephemeral=True)
    bans=await _merged_bans()
    if not next((b for b in bans if str(b.get("userid"))==userid),None):
        return await i.response.send_message(embed=KynxEmbed.warn("Not Banned",f"`{userid}` is not banned."),ephemeral=True)
    existing=next((a for a in _appeals if a["userid"]==userid and a["status"]=="pending"),None)
    if existing: return await i.response.send_message(embed=KynxEmbed.warn("Already Pending",f"Appeal #{existing['id']} already submitted."),ephemeral=True)
    d=await _roblox_user(userid); un=d["name"] if d else f"User_{userid}"
    await i.response.send_modal(AppealModal(userid,un))

@tree.command(name="appeals",description="View ban appeals (Admin)")
@app_commands.describe(status="pending, approved, denied, or all")
async def cmd_appeals(i,status:str="pending"):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    await i.response.defer(ephemeral=True)
    filtered=[a for a in _appeals if status=="all" or a.get("status")==status]
    em=KynxEmbed.info(f" Appeals  {status.title()}",f"{len(filtered)} found")
    for a in filtered[:8]:
        em.add_field(name=f"#{a['id']} | {a['username']}({a['userid']})  {a['status'].upper()}",value=f"Discord: {a['discord_name']} | Reason: {a['reason'][:80]}",inline=False)
    if not filtered: em.add_field(name="Empty",value=f"No {status} appeals.",inline=False)
    await i.followup.send(embed=em,ephemeral=True)

@tree.command(name="reviewappeal",description="Approve or deny an appeal (Admin)")
@app_commands.describe(appeal_id="Appeal ID")
async def cmd_reviewappeal(i,appeal_id:int):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    a=next((x for x in _appeals if x["id"]==appeal_id),None)
    if not a: return await i.response.send_message(embed=KynxEmbed.error("Not Found",f"Appeal #{appeal_id} not found."),ephemeral=True)
    em=KynxEmbed.info(f" Appeal #{appeal_id}",f"Status: {a['status'].upper()}")
    em.add_field(name="Player",value=f"{a['username']}(`{a['userid']}`)",inline=True)
    em.add_field(name="Discord",value=a["discord_name"],inline=True)
    em.add_field(name="Reason",value=a["reason"][:300],inline=False)
    em.add_field(name="Evidence",value=a.get("evidence","None")[:200],inline=False)
    await i.response.send_message(embed=em,view=AppealActionView(appeal_id,i.user),ephemeral=True)

# ============================================================
# SLASH COMMANDS  WHITELIST (v11.5.0)
# ============================================================
@tree.command(name="whitelist", description="Add a player to the ban whitelist  cannot be banned (Admin)")
@app_commands.describe(userid="Roblox UserID")
async def cmd_whitelist(i, userid: str):
    if not _admin(i): return await i.response.send_message("Admin only.", ephemeral=True)
    await i.response.defer()
    if not userid.isdigit():
        return await i.followup.send(embed=KynxEmbed.error("Invalid ID", "Numbers only."))
    d = await _roblox_user(userid)
    un = d["name"] if d else f"User_{userid}"
    em = KynxEmbed.info("Confirm Whitelist", f"Add **{un}** to the ban whitelist?")
    em.add_field(name=" Player", value=f"{un} (`{userid}`)", inline=True)
    em.add_field(name=" Effect", value="This player **cannot** be banned by any method.", inline=False)
    if d and d["avatar"]: em.set_thumbnail(url=d["avatar"])
    await i.followup.send(embed=em, view=WhitelistAddView(userid, un, i.user))

@tree.command(name="unwhitelist", description="Remove a player from the ban whitelist (Admin)")
@app_commands.describe(userid="Roblox UserID")
async def cmd_unwhitelist(i, userid: str):
    if not _admin(i): return await i.response.send_message("Admin only.", ephemeral=True)
    await i.response.defer()
    if not userid.isdigit():
        return await i.followup.send(embed=KynxEmbed.error("Invalid ID", "Numbers only."))
    d = await _roblox_user(userid)
    un = d["name"] if d else f"User_{userid}"
    em = KynxEmbed.warn("Confirm Remove Whitelist", f"Remove **{un}** from the ban whitelist?")
    em.add_field(name=" Player", value=f"{un} (`{userid}`)", inline=True)
    em.add_field(name=" Effect", value="This player **can** be banned again after removal.", inline=False)
    if d and d["avatar"]: em.set_thumbnail(url=d["avatar"])
    await i.followup.send(embed=em, view=WhitelistRemoveView(userid, un, i.user))

@tree.command(name="getwhitelist", description="View all whitelisted players (Admin)")
async def cmd_getwhitelist(i):
    if not _admin(i): return await i.response.send_message("Admin only.", ephemeral=True)
    await i.response.defer(ephemeral=True)
    r = await _get(f"{API_URL}/get_whitelist")
    wl = (r or {}).get("whitelist", [])
    count = len(wl)
    em = KynxEmbed.info(" Ban Whitelist", f"{count} whitelisted player(s)")
    if wl:
        lines = []
        for uid in wl[:25]:
            cached = _roblox_cache.get(str(uid))
            name = cached["data"]["name"] if cached else f"UserId {uid}"
            lines.append(f"`{uid}` — {name}")
        em.add_field(name="Players", value="\n".join(lines), inline=False)
        if count > 25:
            em.add_field(name="", value=f"+{count - 25} more", inline=False)
    else:
        em.add_field(name="Empty", value="No whitelisted players.", inline=False)
    await i.followup.send(embed=em, ephemeral=True)

# ============================================================
# SLASH COMMANDS  SERVER
# ============================================================
@tree.command(name="players",description="Show online player list")
async def cmd_players(i):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    if not check_rate(i.user.id): return await i.response.send_message("Rate limited!",ephemeral=True)
    await i.response.defer()
    d=await _get(f"{API_URL}/get_players",timeout=10)
    if not d: return await i.followup.send(embed=KynxEmbed.error("Error","Cannot fetch players."))
    count=d.get("count",0); pl=d.get("players",[])
    em=KynxEmbed.info(" Online Players",f"**{count}** player(s) online")
    for idx,p in enumerate(pl[:25],1):
        em.add_field(name=f"{idx}. {p.get('username','?')}", value=f"`{p.get('userid','?')}`",inline=True)
    await i.followup.send(embed=em)

@tree.command(name="find",description="Find online player by username")
@app_commands.describe(username="Username to find")
async def cmd_find(i,username:str):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    await i.response.defer()
    d=await _get(f"{API_URL}/get_players",timeout=10)
    em=KynxEmbed.info(" Player Search",f"Searching `{username}`")
    if d:
        matches=[p for p in d.get("players",[]) if username.lower() in p.get("username","").lower()]
        if matches: em.add_field(name=f"{len(matches)} match(es)",value="\n".join([f" **{p['username']}** (`{p['userid']}`)" for p in matches[:10]]),inline=False)
        else: em.add_field(name="No Matches",value="Not online.",inline=False)
    else: em.add_field(name="Error",value="Cannot connect.",inline=False)
    await i.followup.send(embed=em)

@tree.command(name="lookup",description="Full moderation profile")
@app_commands.describe(userid="Roblox UserID")
async def cmd_lookup(i,userid:str):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    if not check_rate(i.user.id): return await i.response.send_message("Rate limited!",ephemeral=True)
    await i.response.defer()
    if not userid.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    d=await _roblox_user(userid); un=d["name"] if d else f"ID:{userid}"
    bans=await _merged_bans(); ban=next((b for b in bans if str(b.get("userid"))==userid),None)
    nr=await _post(f"{API_URL}/send_command",{"command":"playerinfo","userid":userid})
    info=(nr or {}).get("info",{}) if nr else {}
    notes=info.get("notes",[])
    cd=await _post(f"{API_URL}/send_command",{"command":"check_suspicious","userid":userid})
    linked=len((cd or {}).get("linkedAccounts",[])); sus=(cd or {}).get("suspiciousScore",0)
    em=KynxEmbed.info(" Lookup",f"Full profile for **{un}**")
    if d:
        if d["avatar"]: em.set_thumbnail(url=d["avatar"])
        em.add_field(name="Username",value=d["name"],inline=True)
        em.add_field(name="Display",value=d["display"],inline=True)
    em.add_field(name="UserID",value=f"`{userid}`",inline=True)
    # Whitelist status
    is_wl = info.get("isWhitelisted", False)
    if is_wl: em.add_field(name=" Whitelist", value=" Whitelisted", inline=True)
    if ban:
        dur=ban.get("duration",-1)
        pfx="PC " if ban.get("banType")=="pc" else ""
        em.add_field(name="Status",value=f"{pfx}Banned",inline=True)
        em.add_field(name="Reason",value=ban.get("reason","?"),inline=False)
        em.add_field(name="Duration",value="Permanent" if dur==-1 else f"{dur}d",inline=True)
        em.add_field(name="Banned By",value=ban.get("executor","?"),inline=True)
    else: em.add_field(name="Status",value="Not Banned",inline=True)
    if notes:
        nt="\n".join([f" {n.get('note','')}" for n in notes[:3]])
        if len(notes)>3: nt+=f"\n+{len(notes)-3} more"
        em.add_field(name=" Notes",value=nt,inline=False)
    if linked: em.add_field(name=" Linked",value=str(linked),inline=True)
    if sus: em.add_field(name=" Suspicious",value=str(sus),inline=True)
    pa=next((a for a in _appeals if a["userid"]==userid and a["status"]=="pending"),None)
    if pa: em.add_field(name=" Appeal",value=f"Pending (#{pa['id']})",inline=True)
    await i.followup.send(embed=em)

@tree.command(name="execute",description="Execute Lua code on the server (Admin)")
@app_commands.describe(code="Lua code to execute")
async def cmd_execute(i,code:str):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    await i.response.defer(ephemeral=True)
    r=await _post(f"{API_URL}/send_command",{"command":"execute","code":code,"executor":i.user.name})
    if not r:
        return await i.followup.send(embed=KynxEmbed.error(" No Response","Server did not respond."),ephemeral=True)
    if r.get("status")=="OK":
        em=KynxEmbed.success(" Sent","Code sent to server successfully.")
        em.add_field(name=" Code",value=f"```lua\n{code[:500]}\n```",inline=False)
        _log_action("execute",i.user.name,"server",code[:100])
    else:
        err=r.get("message","Failed to send command.")
        em=KynxEmbed.error(" Error",err)
        em.add_field(name=" Code",value=f"```lua\n{code[:500]}\n```",inline=False)
    await i.followup.send(embed=em,ephemeral=True)

@tree.command(name="stats",description="Server statistics")
async def cmd_stats(i):
    if not check_rate(i.user.id): return await i.response.send_message("Rate limited!",ephemeral=True)
    await i.response.defer()
    pd=await _get(f"{API_URL}/get_players",timeout=5)
    br=await _get(f"{API_URL}/get_bans",timeout=5)
    sd=await _get(f"{API_URL}/get_suspicious_accounts",timeout=5)
    wld=await _get(f"{API_URL}/get_whitelist",timeout=5)
    pc=(pd or {}).get("count",0)
    bans=br.get("bans",[]) if isinstance(br,dict) else (br if isinstance(br,list) else [])
    wl_count=(wld or {}).get("count",0)
    em=KynxEmbed.info("Statistics","Kynx YY Live")
    em.add_field(name="Online",value=str(pc),inline=True)
    em.add_field(name="Total Bans",value=str(len(bans)),inline=True)
    em.add_field(name="Normal",value=str(sum(1 for b in bans if b.get("banType")!="pc")),inline=True)
    em.add_field(name="PC Bans",value=str(sum(1 for b in bans if b.get("banType")=="pc")),inline=True)
    em.add_field(name="Permanent",value=str(sum(1 for b in bans if b.get("duration",-1)==-1)),inline=True)
    em.add_field(name="Temp Bans",value=str(len(_temp_bans)),inline=True)
    em.add_field(name=" Whitelisted",value=str(wl_count),inline=True)
    em.add_field(name="Blacklist",value=str(len(abl.all())),inline=True)
    em.add_field(name="Suspicious",value=str(len((sd or {}).get("suspiciousAccounts",[]))),inline=True)
    em.add_field(name="Mod Actions",value=str(len(_mod_log)),inline=True)
    em.add_field(name="Pending Appeals",value=str(len([a for a in _appeals if a["status"]=="pending"])),inline=True)
    em.add_field(name="Version",value=f"v{VERSION}",inline=True)
    await i.followup.send(embed=em)

@tree.command(name="check",description="Quick server status")
async def cmd_check(i):
    if not check_rate(i.user.id): return await i.response.send_message("Rate limited!",ephemeral=True)
    await i.response.defer()
    d=await _get(f"{API_URL}/get_players",timeout=5)
    if not d: return await i.followup.send(embed=KynxEmbed.error("Offline","Cannot connect."))
    cnt=d.get("count",0); pl=d.get("players",[])
    if cnt==0: em=KynxEmbed(" Empty","No players online.",0x808080)
    elif cnt<10: em=KynxEmbed.success(" Online",f"**{cnt}** player(s)")
    elif cnt<30: em=KynxEmbed.warn(" Busy",f"**{cnt}** players")
    else: em=KynxEmbed.error(" Full",f"**{cnt}** players")
    em.add_field(name="Player Count",value=str(cnt),inline=True)
    def _pname(p): return p.get("username") or p.get("Username") or p.get("name") or p.get("Name") or p.get("displayName") or p.get("DisplayName") or str(p) if isinstance(p,dict) else str(p)
    names="\n".join([_pname(p) for p in pl[:20]]) if pl else "None"
    em.add_field(name="Player List",value=names,inline=False)
    await i.followup.send(embed=em)

@tree.command(name="modlog",description="Recent mod actions (Admin)")
@app_commands.describe(limit="Entries (default 10)")
async def cmd_modlog(i,limit:int=10):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    await i.response.defer(ephemeral=True)
    recent=_mod_log[-limit:][::-1]
    em=KynxEmbed.info(" Mod Log",f"Last {len(recent)} actions")
    for e in recent:
        ts=datetime.fromtimestamp(e["ts"]).strftime("%m/%d %H:%M")
        em.add_field(name=f"{e['action'].upper()}  {ts}",value=f"By: {e['moderator']} | Target: {e['target']} | {e.get('reason') or ''}",inline=False)
    if not recent: em.add_field(name="Empty",value="No actions yet.",inline=False)
    await i.followup.send(embed=em,ephemeral=True)

@tree.command(name="blacklist",description="Blacklist an asset")
@app_commands.describe(asset_id="Asset ID")
async def cmd_bl(i,asset_id:str):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    await i.response.defer()
    if not asset_id.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    if abl.is_bl(asset_id): return await i.followup.send(embed=KynxEmbed.warn("Already Blacklisted",f"`{asset_id}` already in list."))
    abl.add(asset_id)
    await _post(f"{API_URL}/add_blacklist", {"asset_id": asset_id})
    await i.followup.send(embed=KynxEmbed.success(" Blacklisted",f"`{asset_id}` added."))

@tree.command(name="unblacklist",description="Remove asset from blacklist")
@app_commands.describe(asset_id="Asset ID")
async def cmd_ubl(i,asset_id:str):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    await i.response.defer()
    if not asset_id.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    if not abl.is_bl(asset_id): return await i.followup.send(embed=KynxEmbed.warn("Not Blacklisted",f"`{asset_id}` not in list."))
    abl.remove(asset_id)
    await _post(f"{API_URL}/remove_blacklist", {"asset_id": asset_id})
    await i.followup.send(embed=KynxEmbed.success(" Removed",f"`{asset_id}` removed."))

@tree.command(name="viewblacklist",description="View all blacklisted assets")
async def cmd_vbl(i):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    await i.response.defer()
    assets=abl.all()
    em=KynxEmbed.info(" Blacklist",f"{len(assets)} asset(s)")
    if assets: em.add_field(name="Assets",value="\n".join([f"`{a}`" for a in assets[:20]]),inline=False)
    else: em.add_field(name="Empty",value="No blacklisted assets.",inline=False)
    await i.followup.send(embed=em)

@tree.command(name="checkasset",description="Check if asset is blacklisted")
@app_commands.describe(asset_id="Asset ID")
async def cmd_cas(i,asset_id:str):
    if not _auth(i): return await i.response.send_message("No permission.",ephemeral=True)
    await i.response.defer()
    if not asset_id.isdigit(): return await i.followup.send(embed=KynxEmbed.error("Invalid ID","Numbers only."))
    em=KynxEmbed.error(" Blacklisted",f"`{asset_id}` is blacklisted.") if abl.is_bl(asset_id) else KynxEmbed.success(" Allowed",f"`{asset_id}` is not blacklisted.")
    await i.followup.send(embed=em)

@tree.command(name="clearblacklist",description="Clear all blacklisted assets (Admin)")
async def cmd_clbl(i):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    await i.response.defer()
    assets=abl.all()
    if not assets: return await i.followup.send(embed=KynxEmbed.warn("Empty","Nothing to clear."))
    em=KynxEmbed.error("Confirm Clear",f"Clear all {len(assets)} assets? Cannot be undone.")
    await i.followup.send(embed=em,view=ClearBlView(len(assets),i.user))

@tree.command(name="restart",description="Restart the game server (Admin)")
async def cmd_restart(i):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    em=KynxEmbed.warn("Confirm Restart","Restart the server? All players will be disconnected.")
    await i.response.send_message(embed=em,view=ConfirmActionView("restart","","","",i.user))

@tree.command(name="shutdown",description="Shutdown the game server (Admin)")
async def cmd_shutdown(i):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    em=KynxEmbed.error("Confirm Shutdown","Completely shutdown the server?")
    await i.response.send_message(embed=em,view=ConfirmActionView("shutdown","","","",i.user))

@tree.command(name="announce",description="Send announcement to all players (Admin)")
@app_commands.describe(message="Announcement text")
async def cmd_announce(i,message:str):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    await i.response.send_message(embed=KynxEmbed.warn("Preview",message),view=AnnounceView(message,i.user))

@tree.command(name="broadcast",description="Broadcast message to all players (Admin)")
@app_commands.describe(message="Broadcast text")
async def cmd_broadcast(i,message:str):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    await i.response.send_message(embed=KynxEmbed.info("Preview",message),view=BroadcastView(message,i.user))

@tree.command(name="logs",description="View server logs (Admin)")
@app_commands.describe(lines="Lines (default 10)")
async def cmd_logs(i,lines:int=10):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    await i.response.defer()
    d=await _get(f"{API_URL}/get_logs?lines={lines}",timeout=10)
    em=KynxEmbed.info("Server Logs","")
    entries=(d or {}).get("logs",[])
    if entries:
        txt="\n".join([f"{idx:2d}. {l}" for idx,l in enumerate(entries[:lines],1)])[:1000]
        em.add_field(name=f"{len(entries)} entries",value=f"```\n{txt}\n```",inline=False)
    else: em.add_field(name="Empty",value="No logs available.",inline=False)
    await i.followup.send(embed=em)

@tree.command(name="settings",description="View/update system settings (Admin)")
@app_commands.describe(onjoin="Enable on-join checks",onlog="Enable logging",banasync="Enable auto-ban")
async def cmd_settings(i,onjoin:Optional[str]=None,onlog:Optional[str]=None,banasync:Optional[str]=None):
    if not _admin(i): return await i.response.send_message("Admin only.",ephemeral=True)
    def tb(v): return v.lower() in ("true","yes","1","on") if v else None
    upd={k:v for k,v in [("onjoin",tb(onjoin)),("onlog",tb(onlog)),("banasync",tb(banasync))] if v is not None}
    if upd:
        r=await _post(f"{API_URL}/update_settings",upd); msg=" Updated."
    else:
        r=await _get(f"{API_URL}/get_settings"); msg=" Current settings:"
    em=KynxEmbed.info("Settings",msg)
    if r:
        for k,v in (r.get("settings",r) or {}).items():
            em.add_field(name=k.capitalize(),value=" On" if v else " Off",inline=True)
    await i.response.send_message(embed=em)

@tree.command(name="client_fix",description="Send a client-side fix")
@app_commands.describe(type="Fix type")
@app_commands.choices(type=[app_commands.Choice(name="Server Reset",value="reset"),app_commands.Choice(name="Fix Camera",value="camera")])
async def cmd_client_fix(i,type:str):
    if not check_rate(i.user.id): return await i.response.send_message("Rate limited!",ephemeral=True)
    r=await _post(f"{API_URL}/client_fix",{"type":type})
    em=KynxEmbed.success(" Fix Sent",f"Client fix `{type}` sent.") if r else KynxEmbed.error(" Failed","Could not send fix.")
    await i.response.send_message(embed=em)

@tree.command(name="ping",description="Bot status and latency")
async def cmd_ping(i):
    if not check_rate(i.user.id): return await i.response.send_message("Rate limited!",ephemeral=True)
    ms=round(bot.latency*1000,2)
    api_ok=await _get(f"{API_URL}/get_players",timeout=5) is not None
    if ms<100: c,mood=0x00e676," Lightning fast!"
    elif ms<200: c,mood=0x00b0ff," Solid."
    elif ms<300: c,mood=0xffa000," Acceptable."
    elif ms<500: c,mood=0xff6d00," Slow"
    else: c,mood=0xff1744," Very slow!"
    em=KynxEmbed("Kynx SS Status",f"v{VERSION}",c)
    em.add_field(name=" Latency",value=f"```{ms}ms```",inline=True)
    em.add_field(name=" API",value=" Online" if api_ok else " Offline",inline=True)
    em.add_field(name=" Version",value=f"```v{VERSION}```",inline=True)
    em.add_field(name=" Actions",value=f"```{len(_mod_log)}```",inline=True)
    uptime=str(timedelta(seconds=int(time.time()-bot.start_time))) if hasattr(bot,"start_time") else "Unknown"
    em.add_field(name=" Uptime",value=f"```{uptime}```",inline=True)
    em.add_field(name=" Status",value=mood,inline=True)
    await i.response.send_message(embed=em)



@tree.command(name="help",description="All available commands")
async def cmd_help(i):
    if not check_rate(i.user.id): return await i.response.send_message("Rate limited!",ephemeral=True)
    em=KynxEmbed.info(f"Kynx YY  v{VERSION} Help","")
    em.add_field(name=" Player",value="`/kick` `/kickall` `/mute` `/umute` `/warn` `/addnote` `/getnotes` `/cleannotes` `/userlogs` `/userinfo` `/finduser` `/gameinfo`",inline=False)
    em.add_field(name=" Bans",value="`/ban` `/banall` `/banbyname` `/banhistory` `/unban` `/pcban` `/unpcban` `/banasync` `/unbanasync` `/banlist` `/isbanned` `/massban` `/tempbans`",inline=False)
    em.add_field(name=" Whitelist",value="`/whitelist` `/unwhitelist` `/getwhitelist`",inline=False)
    em.add_field(name="Appeals",value="`/appeal` `/appeals` `/reviewappeal`",inline=False)
    em.add_field(name="Accounts",value="`/linkaccounts` `/syncbans`",inline=False)
    em.add_field(name="Server",value="`/players` `/find` `/lookup` `/stats` `/check` `/modlog` `/execute`",inline=False)
    em.add_field(name="Assets",value="`/blacklist` `/unblacklist` `/viewblacklist` `/checkasset` `/clearblacklist`",inline=False)
    em.add_field(name="Admin",value="`/restart` `/shutdown` `/announce` `/broadcast` `/logs` `/settings`",inline=False)
    em.add_field(name="Utility",value="`/ping` `/help` `/cmds` `/client_fix`",inline=False)
    await i.response.send_message(embed=em,ephemeral=True)
@bot.event
async def on_ready():
    bot.start_time=time.time()
    logger.info(f"Kynx SS v{VERSION} online as {bot.user}")
    _load_appeals(); _load_temp()
    await abl.load()
    task_sync_bl.start(); task_cache.start(); task_cleanup.start()
    task_tempbans.start(); task_monitor.start()
    try:
        synced=await tree.sync()
        logger.info(f"Synced {len(synced)} slash commands")
    except Exception as e:
        logger.error(f"Sync failed: {e}")
    if LOG_CHANNEL_ID:
        ch=bot.get_channel(LOG_CHANNEL_ID)
        if ch: await ch.send(embed=KynxEmbed.success(" Bot Online",f"Kynx SS v{VERSION} started."))

@tree.error
async def on_tree_error(i, error):
    orig = getattr(error, "original", error)
    if isinstance(orig, discord.errors.NotFound) and orig.code == 10062:
        return
    logger.error(f"Slash error [{getattr(i.command,'name','?')}]: {error}")
    msg = "An error occurred. Please try again."
    try:
        if i.response.is_done(): await i.followup.send(embed=KynxEmbed.error("Error", msg), ephemeral=True)
        else: await i.response.send_message(embed=KynxEmbed.error("Error", msg), ephemeral=True)
    except Exception: pass

def run():
    if not TOKEN:
        logger.error("DISCORD_TOKEN missing from .env")
        return
    logger.info(f"Starting KynxYY Bot v{VERSION}")
    bot.run(TOKEN)

if __name__=="__main__":
    run()