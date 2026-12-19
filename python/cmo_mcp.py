"""CMO adjutant MCP server (stdio JSON-RPC 2.0, stdlib only).

Bridges an LLM to Command: Modern Operations through an injected native DLL
(cmo_bridge.dll) that runs Lua inside the game process.  No screenshots, no
UI automation: state comes from the game's own simulation objects, orders go
through the official ScenEdit API.
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import re
import xml.etree.ElementTree as ET
import struct
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cmo_inject

HERE = os.path.dirname(os.path.abspath(__file__))
DLL = os.path.join(HERE, "..", "build", "cmo_bridge.dll")

# ---------------------------------------------------------------- lua helpers

LUA_BOOT = r"""
__cmo = __cmo or {}

function __cmo.esc(s)
  s = s:gsub('\\', '\\\\'):gsub('"', '\\"'):gsub('\n', '\\n'):gsub('\r', '\\r'):gsub('\t', '\\t')
  return '"' .. s .. '"'
end

function __cmo.num(v)
  local n = tonumber(v)
  if not n then return "null" end
  if n ~= n then return "null" end
  if n == math.floor(n) and math.abs(n) < 1e15 then return string.format("%d", n) end
  return string.format("%.6f", n)
end

function __cmo.isarray(t)
  local n = 0
  for k, _ in pairs(t) do
    if type(k) ~= "number" then return false end
    n = n + 1
  end
  if n == 0 then return true end
  for i = 1, n do if t[i] == nil then return false end end
  return true
end

__cmo.enc = function(v, depth)
  depth = depth or 0
  if depth > 6 then return '"..."' end
  local t = type(v)
  if v == nil then return "null" end
  if t == "boolean" then return v and "true" or "false" end
  if t == "number" then return __cmo.num(v) end
  if t == "string" then return __cmo.esc(v) end
  if t == "table" then
    if __cmo.isarray(v) then
      local out = {}
      for i = 1, #v do out[i] = __cmo.enc(v[i], depth + 1) end
      return "[" .. table.concat(out, ",") .. "]"
    end
    local out = {}
    local keys = {}
    for k, _ in pairs(v) do keys[#keys + 1] = tostring(k) end
    table.sort(keys)
    for _, k in ipairs(keys) do
      out[#out + 1] = __cmo.esc(k) .. ":" .. __cmo.enc(v[k], depth + 1)
    end
    return "{" .. table.concat(out, ",") .. "}"
  end
  return __cmo.esc(tostring(v))
end

function __cmo.sides()
  local out = {}
  local ok, s = pcall(VP_GetSides)
  if not ok or type(s) ~= "table" then return out end
  for _, v in pairs(s) do out[#out + 1] = v.name end
  table.sort(out)
  return out
end

function __cmo.sum_unit(guid, withclass)
  local d = ScenEdit_GetUnit({ guid = guid })
  if not d then return nil end
  return {
    guid = tostring(d.guid or guid), name = tostring(d.name), side = tostring(d.side),
    type = tostring(d.type), subtype = tostring(d.subtype), dbid = tostring(d.dbid or ""),
    lat = tonumber(d.latitude), lon = tonumber(d.longitude), alt = tonumber(d.altitude),
    heading = tonumber(d.heading), speed = tonumber(d.speed),
    fuel = tostring(d.fuelstate), weapons = tostring(d.weaponstate),
    state = tostring(d.unitstate), mission = tostring(d.mission),
    proficiency = tostring(d.proficiency), throttle = tostring(d.throttle),
    loadoutdbid = tonumber(d.loadoutdbid),
    loadout = d.loadout and tostring(d.loadout.name) or nil
  }
end

function __cmo.units(side, limit)
  limit = limit or 200
  local out = {}
  local t0 = os.clock()
  local truncated = false
  local okv, s = pcall(VP_GetSides)
  if not okv or type(s) ~= "table" then s = {} end
  for _, sv in pairs(s) do
    if side == nil or side == "" or sv.name == side then
      for _, u in pairs(sv.units or {}) do
        if #out >= limit or (os.clock() - t0) > 2.5 then truncated = true break end
        local ok, rec = pcall(__cmo.sum_unit, tostring(u.guid), false)
        if ok and rec then out[#out + 1] = rec end
      end
    end
    if truncated then break end
  end
  __cmo.meta = { truncated = truncated, count = #out, limit = limit,
                 elapsed_ms = (os.clock() - t0) * 1000 }
  return out
end

function __cmo.contacts(side, limit, types)
  limit = limit or 200
  local want = nil
  if types and types ~= "" then
    want = {}
    for t in string.gmatch(types, "[^,]+") do want[t] = true end
  end
  local out = {}
  local t0 = os.clock()
  local truncated = false
  local names = __cmo.sides()
  for _, n in ipairs(names) do
    if side == nil or side == "" or n == side then
      local ok, cs = pcall(ScenEdit_GetContacts, n)
      if ok and type(cs) == "table" then
        for _, c in pairs(cs) do
          if #out >= limit or (os.clock() - t0) > 1.5 then truncated = true break end
          local tp = tostring(c.type)
          if want == nil or want[tp] then
          local ok2, rec = pcall(function()
            return {
              side = n, name = tostring(c.name), type = tp,
              lat = tonumber(c.latitude), lon = tonumber(c.longitude),
              heading = tonumber(c.heading), speed = tonumber(c.speed),
              altitude = tonumber(c.altitude), guid = tostring(c.guid),
              posture = tostring(c.posture or "")
            }
          end)
          if ok2 then out[#out + 1] = rec end
          end
        end
      end
    end
    if truncated then break end
  end
  __cmo.meta = { truncated = truncated, count = #out, elapsed_ms = (os.clock() - t0) * 1000 }
  return out
end

function __cmo.missions(side)
  local out = {}
  local names = __cmo.sides()
  for _, n in ipairs(names) do
    if side == nil or side == "" or n == side then
      local ok, ms = pcall(ScenEdit_GetMissions, n)
      if ok and type(ms) == "table" then
        for _, m in pairs(ms) do
          local ok2, rec = pcall(function()
            return {
              side = n, guid = tostring(m.guid), name = tostring(m.name),
              type = tostring(m.type), active = tostring(m.isactive),
              unitcount = tonumber(m.unitcount)
            }
          end)
          if ok2 then out[#out + 1] = rec end
        end
      end
    end
  end
  return out
end

function __cmo.find_unit(ref)
  if not ref or ref == "" then return nil end
  local s = VP_GetSides()
  for _, sv in pairs(s) do
    for _, u in pairs(sv.units or {}) do
      if tostring(u.guid) == ref then return u end
    end
  end
  for _, sv in pairs(s) do
    for _, u in pairs(sv.units or {}) do
      if tostring(u.name) == ref then return u end
    end
  end
  return nil
end

function __cmo.find_unit_scoped(ref, allowed)
  if not ref or ref == "" then return nil end
  local s = VP_GetSides()
  for _, sv in pairs(s) do
    if allowed == nil or allowed[tostring(sv.name)] then
      for _, u in pairs(sv.units or {}) do
        if tostring(u.guid) == ref then return u end
      end
    end
  end
  for _, sv in pairs(s) do
    if allowed == nil or allowed[tostring(sv.name)] then
      for _, u in pairs(sv.units or {}) do
        if tostring(u.name) == ref then return u end
      end
    end
  end
  return nil
end
"""


def lua_quote(s):
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


# ---------------------------------------------------------------- bridge

class Live:
    """Owns the pipe connection + process discovery."""

    def __init__(self):
        self.bridge = None
        self.pid = None
        self.bootstrapped = False

    def ensure(self, inject=True):
        if self.bridge is not None:
            try:
                self.bridge.call('return "ok"')
                return self.bridge
            except Exception:
                self.bridge = None
        pids = cmo_inject.find_pids()
        if not pids:
            raise RuntimeError("Command.exe is not running")
        last = None
        for pid in pids:
            try:
                b = cmo_inject.Bridge(pid, timeout=2)
            except Exception as e:
                last = e
                continue
            self.pid = pid
            self.bridge = b
            self.bootstrapped = False
            return b
        if inject:
            cmo_inject.inject(pids[-1], DLL)
            time.sleep(2.5)
            self.pid = pids[-1]
            self.bridge = cmo_inject.Bridge(pids[-1], timeout=10)
            self.bootstrapped = False
            return self.bridge
        raise RuntimeError("cannot attach to Command.exe: %s" % last)

    def run(self, script, timeout=35):
        b = self.ensure()
        out = b.call(script, timeout=timeout)
        if out.startswith("__ERR__:no_lua_state"):
            time.sleep(0.5)
            out = b.call(script, timeout=timeout)
        return out

    def lua_json(self, body, timeout=35):
        """Run a Lua chunk that returns a value, return parsed JSON."""
        self.ensure()
        if not self.bootstrapped:
            self.run(LUA_BOOT + '\nreturn "boot"')
            self.bootstrapped = True
        src = LUA_BOOT + "\nreturn __cmo.enc((function()\n" + body + "\nend)())"
        out = self.run(src, timeout=timeout)
        if out.startswith("__ERR__"):
            raise RuntimeError(out)
        try:
            return json.loads(out)
        except Exception:
            return {"raw": out}


LIVE = Live()

# ---------------------------------------------------------------- visibility policy

MODE = os.environ.get("CMO_MODE", "god").lower()
ALLOW_LUA = os.environ.get("CMO_ALLOW_LUA", "1") == "1"

_side_cache = {"ts": 0.0, "v": None}
_LAST_COMPRESSION = None
_COMP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cmo_compression")
try:
    if os.path.exists(_COMP_FILE):
        _LAST_COMPRESSION = int(open(_COMP_FILE, "r").read().strip())
except Exception:
    _LAST_COMPRESSION = None


def _set_comp(v):
    global _LAST_COMPRESSION
    _LAST_COMPRESSION = v
    try:
        with open(_COMP_FILE, "w") as fh:
            fh.write(str(v))
    except Exception:
        pass


def fog_enabled():
    return MODE in ("fog", "player", "strict")


def lua_set(items):
    return "{" + ",".join("[" + lua_quote(i) + "]=true" for i in items) + "}"


def visible_sides():
    """Sides whose objects the model may see. None means unrestricted (god mode)."""
    if not fog_enabled():
        return None
    now = time.time()
    if _side_cache["v"] is not None and now - _side_cache["ts"] < 10:
        return _side_cache["v"]
    sides = LIVE.lua_json(r"""
      local out = {}
      local seen = {}
      local okp0, ps0 = pcall(ScenEdit_PlayerSide)
      local ps = okp0 and tostring(ps0) or ""
      if ps ~= "" and ps ~= "nil" then out[#out + 1] = ps; seen[ps] = true end
      local okv0, s = pcall(VP_GetSides)
      if not okv0 or type(s) ~= "table" then s = {} end
      for _, sv in pairs(s) do
        local n = tostring(sv.name)
        if not seen[n] then
          local okp, isplayer = pcall(ScenEdit_GetSideIsPlayer, n)
          if okp and isplayer then out[#out + 1] = n; seen[n] = true end
        end
      end
      if #out == 0 then
        for _, sv in pairs(s) do out[#out + 1] = tostring(sv.name) end
      end
      return out
    """)
    if not isinstance(sides, list):
        sides = []
    _side_cache.update(ts=now, v=sides)
    return sides


def player_side():
    vs = visible_sides()
    return vs[0] if vs else ""


# ---------------------------------------------------------------- tools

def t_status(args):
    data = LIVE.lua_json(r"""
      local t = {}
      t.sides = __cmo.sides()
      local ok1, title = pcall(function() return GetScenarioTitle() end)
      if ok1 and title ~= nil then t.title = tostring(title) end
      local ok2, tm = pcall(function() return ScenEdit_CurrentTime() end)
      t.time = ok2 and tonumber(tm) or nil
      local ok3, started = pcall(function() return ScenEdit_GetScenHasStarted() end)
      t.started = ok3 and started or nil
      local okv, s = pcall(VP_GetSides)
      if not okv or type(s) ~= "table" then s = {} end
      local counts = {}
      for _, sv in pairs(s) do
        local n = 0
        for _ in pairs(sv.units or {}) do n = n + 1 end
        local c = 0
        for _ in pairs(sv.contacts or {}) do c = c + 1 end
        counts[#counts + 1] = { side = tostring(sv.name), units = n, contacts = c }
      end
      table.sort(counts, function(a, b) return a.side < b.side end)
      t.sidecounts = counts
      return t
    """)
    data["pid"] = LIVE.pid
    if fog_enabled():
        vs = visible_sides()
        data["mode"] = "fog"
        data["player_side"] = player_side()
        data["visible_sides"] = vs
        data["sidecounts"] = [c for c in data.get("sidecounts", []) if c.get("side") in vs]
        data["sides"] = [s for s in data.get("sides", []) if s in vs]
    else:
        data["mode"] = "god"
    if args.get("probe"):
        data["time_advancing"] = _is_running()
    return data


def t_sides(args):
    vs = visible_sides()
    rows = LIVE.lua_json(r"""
      local out = {}
      local s = VP_GetSides()
      for _, sv in pairs(s) do
        local n = 0
        for _ in pairs(sv.units or {}) do n = n + 1 end
        local c = 0
        for _ in pairs(sv.contacts or {}) do c = c + 1 end
        local score = nil
        local ok, sc = pcall(ScenEdit_GetScore, tostring(sv.name))
        if ok then score = tonumber(sc) end
        out[#out + 1] = {
          side = tostring(sv.name), units = n, contacts = c, score = score,
          player = (function() local p = ScenEdit_PlayerSide(); return p == tostring(sv.name) end)()
        }
      end
      table.sort(out, function(a, b) return a.side < b.side end)
      return out
    """)
    if vs is not None:
        rows = [r for r in rows if r.get("side") in vs]
    return rows


_SCEN_CACHE = {"key": None, "data": None}


def _strip_html(raw):
    raw = re.sub(r"<script[\s\S]*?</script>", " ", raw, flags=re.I)
    raw = re.sub(r"<style[\s\S]*?</style>", " ", raw, flags=re.I)
    raw = re.sub(r"<br\s*/?>", "\n", raw, flags=re.I)
    raw = re.sub(r"</p>|</h\d>|</li>|</tr>|</div>", "\n", raw, flags=re.I)
    raw = re.sub(r"<[^>]+>", " ", raw)
    for a, b in (("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"')):
        raw = raw.replace(a, b)
    raw = re.sub(r"[ \t]+", " ", raw)
    raw = re.sub(r"\n\s*\n+", "\n\n", raw)
    return raw.strip()


def _read_html(path):
    try:
        return _strip_html(open(path, "rb").read().decode("utf-8-sig", "replace"))
    except Exception:
        return ""


def _scen_folder():
    try:
        data = LIVE.lua_json("return {folder=tostring(_scenariofolder_ or '')}")
        folder = (data or {}).get("folder") or ""
    except Exception:
        folder = ""
    if folder and os.path.isdir(folder):
        return folder
    pid = LIVE.pid or (cmo_inject.find_pids() or [None])[0]
    exe = cmo_inject.exe_path(pid) if pid else None
    if exe:
        root = os.path.join(os.path.dirname(exe), "Scenarios")
        if os.path.isdir(root):
            return root
    return ""


def _norm_scen_title(value):
    """Normalize a scenario title for case/whitespace-insensitive matching."""
    return " ".join((value or "").split()).casefold()


def _read_scen_title(path):
    """Return ScenTitle from a .scen file without loading the whole XML tree."""
    try:
        for _event, elem in ET.iterparse(path, events=("end",)):
            if elem.tag == "ScenTitle":
                return (elem.text or "").strip()
            elem.clear()
    except (OSError, ET.ParseError):
        return ""
    return ""


def _pick_scenario_file(cands, title):
    """Resolve the live scenario to a .scen by comparing its ScenTitle.

    Scenario file names are not reliable: the live title can include a year
    (e.g. "Delta Force, 2017") while the file is "1. Delta Force.scen".
    Never fall back to newest mtime: that silently returns another scenario's
    dossier (e.g. Snoopy, 1969).  Returns (path, match_kind).
    """
    want = _norm_scen_title(title)
    if not want:
        if len(cands) == 1:
            return cands[0], "only_candidate"
        raise RuntimeError("cannot determine current scenario title; refusing to guess from file mtime")
    matches = [c for c in cands if _norm_scen_title(_read_scen_title(c)) == want]
    if len(matches) == 1:
        return matches[0], "ScenTitle"
    if not matches:
        raise RuntimeError(
            "no .scen file has ScenTitle %r (checked %d candidates); refusing mtime fallback"
            % (title, len(cands)))
    raise RuntimeError(
        "ScenTitle %r is ambiguous: %s"
        % (title, "; ".join(os.path.basename(c) for c in matches)))


def t_scenario(args):
    folder = _scen_folder()
    if not folder:
        raise RuntimeError("cannot locate the scenario folder (_scenariofolder_ is empty)")
    title = ""
    try:
        title = (LIVE.lua_json("return tostring(GetScenarioTitle() or '')") or "").strip()
    except Exception:
        pass
    cands = []
    for root, _dirs, files in os.walk(folder):
        for f in files:
            if f.lower().endswith(".scen"):
                cands.append(os.path.join(root, f))
    if not cands:
        raise RuntimeError("no .scen file under %s" % folder)
    chosen, match_kind = _pick_scenario_file(cands, title)
    key = (chosen, os.path.getmtime(chosen), match_kind, _norm_scen_title(title))
    if _SCEN_CACHE["key"] == key:
        return _SCEN_CACHE["data"]

    root = ET.parse(chosen).getroot()

    def g(tag):
        e = root.find(tag)
        return (e.text or "").strip() if e is not None else ""

    scen_dir = os.path.dirname(chosen)
    desc_raw = g("ScenDescription")
    m = re.search(r"\[LOADDOC\](.*?)\[/LOADDOC\]", desc_raw, re.S)
    desc = ""
    if m:
        p = os.path.join(scen_dir, m.group(1).replace("\\", os.sep).strip())
        desc = _read_html(p)
    else:
        desc = _strip_html(desc_raw)
    brief = ""
    stem = os.path.splitext(os.path.basename(chosen))[0]
    assets_dir = os.path.join(scen_dir, "Assets")
    if os.path.isdir(assets_dir):
        files = os.listdir(assets_dir)
        cand = [f for f in files if f.lower().endswith((".html", ".htm"))
                and "brief" in f.lower() and stem.lower() in f.lower()]
        if not cand:
            cand = [f for f in files if f.lower().endswith((".html", ".htm"))
                    and stem.lower() in f.lower() and "desc" not in f.lower()]
        if cand:
            brief = _read_html(os.path.join(assets_dir, sorted(cand)[0]))

    date_time = ""
    dm = re.search(r"Date/Time:\s*([^\n]+)", desc)
    if dm:
        date_time = dm.group(1).strip()
    duration = ""
    tt = re.search(r"Timeline:\s*\n?\s*([^\n]+)", brief)
    if tt:
        duration = tt.group(1).strip()
    elif "lasting 24 hours" in desc.lower():
        duration = "24 hours"
    objectives = [ln.strip() for ln in brief.splitlines() if ln.strip().startswith("[TARGET]")]
    objectives = [o.replace("[TARGET]", "").strip() for o in objectives]
    requirements = []
    crit = re.search(r"Critical Targets\s*\n([\s\S]*?)(?=\n\s*(?:Timeline|ROE):)", brief)
    if crit:
        requirements = [ln.strip() for ln in crit.group(1).splitlines()
                        if ln.strip() and not ln.strip().startswith("[TARGET]")]

    def section(name, nxt):
        mm = re.search(r"%s\s*\n([\s\S]*?)(?=\n(?:%s)\s*\n|\Z)" % (name, nxt), brief)
        return mm.group(1).strip() if mm else ""

    game_build = ""
    pid = LIVE.pid or (cmo_inject.find_pids() or [None])[0]
    if pid:
        main = cmo_inject.main_window(pid)
        if main:
            game_build = cmo_inject.win_text(main)
    data = {
        "title": g("ScenTitle") or title,
        "player_side": (LIVE.lua_json("return tostring(ScenEdit_PlayerSide() or '')") or "").strip(),
        "game_build": game_build,
        "scenario_folder": folder,
        "scenario_file": chosen,
        "scenario_file_match": match_kind,
        "scenario_date": g("ScenDate"),
        "date_time": date_time,
        "duration": duration,
        "db_version": g("DBVersion"),
        "build": g("BuildNumber"),
        "complexity": g("Complexity"),
        "difficulty": g("Difficulty"),
        "objectives": objectives,
        "requirements": requirements,
        "roe": section("ROE:", "Threat:|Assets:|Timeline:"),
        "threat": section("Threat:", "Assets:|ROE:"),
        "assets": section("Assets:", "Execution:|ROE:|Threat:"),
        "description": desc[:8000],
        "briefing": brief[:8000],
    }
    _SCEN_CACHE.update(key=key, data=data)
    return data


def _loadout_map(items):
    """One Lua round-trip for N units: name -> {dbid, name}. Accepts unit dicts (guid lookup) or names."""
    if not items:
        return {}
    parts = []
    for it in items:
        if isinstance(it, dict):
            parts.append("{ guid = %s, name = %s }" % (
                lua_quote(it["guid"]) if it.get("guid") else "nil",
                lua_quote(it.get("name") or "")))
        else:
            parts.append("{ guid = nil, name = %s }" % lua_quote(str(it)))
    body = "local items = {%s}\n" % ",".join(parts) + r"""
local out = {}
for i = 1, #items do
  local arg = items[i].guid and { guid = items[i].guid } or { name = items[i].name }
  local ok, u = pcall(ScenEdit_GetUnit, arg)
  if ok and u and u.loadout then
    local key = items[i].name
    if key == nil or key == "" then key = tostring(u.name) end
    out[key] = { dbid = tonumber(u.loadoutdbid), name = tostring(u.loadout.name) }
  end
end
return out
"""
    res = LIVE.lua_json(body)
    return res if isinstance(res, dict) else {}


def t_arsenal(args):
    res = t_units({"types": args.get("types", "Aircraft"),
                   "limit": int(args.get("limit", 400))})
    units = res.get("units", [])
    lm = _loadout_map(units)
    agg = {}
    for u in units:
        lo = lm.get(u["name"]) or {}
        key = (u.get("class") or u.get("type"), lo.get("name") or "(no loadout)")
        agg[key] = agg.get(key, 0) + 1
    rows = [{"class": c, "loadout": l, "count": n}
            for (c, l), n in sorted(agg.items(), key=lambda kv: -kv[1])]
    return {"rows": rows[:int(args.get("max", 40))], "total": len(units),
            "truncated": res.get("truncated")}


def t_units(args):
    side = args.get("side", "")
    vs = visible_sides()
    if vs is not None:
        if side and side not in vs:
            raise ValueError("side '%s' is not visible to the player" % side)
        side = side or player_side()
    rng = args.get("near")
    limit = int(args.get("limit", 40))
    detail = bool(args.get("detail"))
    # fetch a generous page (fast now that the slow 'class' lookup is out of the bulk path),
    # then filter in python so radius queries are correct
    raw = LIVE.lua_json("local items = __cmo.units(%s, 5000) return {items=items, meta=__cmo.meta}"
                        % lua_quote(side))
    units = raw.get("items") or []
    meta = raw.get("meta") or {}
    if vs is not None:
        units = [u for u in units if u.get("side") in vs]
    for u in units:
        plat = _platform_of(u)
        if plat:
            u["class"] = plat
    types = args.get("types")
    if types:
        wanted = {t.strip() for t in str(types).split(",") if t.strip()}
        units = [u for u in units if u.get("type") in wanted]
    if rng:
        lat, lon, rad = rng.get("lat"), rng.get("lon"), float(rng.get("radius_nm", 100))
        import math
        def dist(u):
            if u.get("lat") is None or u.get("lon") is None:
                return 1e9
            dy = (u["lat"] - lat) * 60.0
            dx = (u["lon"] - lon) * 60.0 * math.cos(math.radians(lat))
            return math.hypot(dx, dy)
        for u in units:
            u["dist_nm"] = round(dist(u), 1)
        units.sort(key=lambda u: u["dist_nm"])
        units = [u for u in units if u["dist_nm"] <= rad]
    cut = len(units) > limit
    total = len(units)
    units = units[:limit]
    if not detail:
        keep = ("name", "class", "type", "lat", "lon", "alt", "speed", "heading",
                "side", "dist_nm")
        units = [{k: u.get(k) for k in keep if k in u} for u in units]
    else:
        lm = _loadout_map(units)
        for u in units:
            lo = lm.get(u["name"]) or {}
            u["loadoutdbid"] = lo.get("dbid")
            u["loadout"] = lo.get("name")
    trunc = bool(meta.get("truncated")) or cut
    return {"units": units,
            "count": len(units),
            "total_matching": total,
            "truncated": trunc,
            "elapsed_ms": round(meta.get("elapsed_ms") or 0, 1),
            "hint": ("narrow with near/side or raise limit" if trunc else None)}


_SITREP = {"ts": None, "contacts": {}}


def _sig(c):
    return (c.get("name"), round(c.get("lat") or 0, 2), round(c.get("lon") or 0, 2))


def t_situation(args):
    """Global picture. Reads everything internally, but returns only the delta since the
    previous call unless full=true, so a complete view costs little context."""
    from collections import Counter
    st = t_status({})
    ures = t_units({"limit": 5000})
    units = ures["units"]
    con = t_contacts({"limit": int(args.get("contact_limit", 5000)),
                      "types": args.get("contact_types", "Air,Surface,Sub")})
    contacts = con["contacts"]
    combat = [u for u in units if u["type"] in ("Aircraft", "Ship")]
    airborne = sum(1 for u in units if u["type"] == "Aircraft" and (u.get("alt") or 0) > 1000)
    by_type = dict(Counter(u["type"] for u in units))
    by_class = dict(Counter(u.get("class") or u["type"] for u in combat).most_common(15))

    import math
    def dist(a, b):
        if None in (a.get("lat"), a.get("lon"), b.get("lat"), b.get("lon")):
            return 1e9
        dy = (b["lat"] - a["lat"]) * 60.0
        dx = (b["lon"] - a["lon"]) * 60.0 * math.cos(math.radians((a["lat"] + b["lat"]) / 2))
        return math.hypot(dx, dy)

    nearest = []
    for c in contacts:
        best = None
        for u in combat:
            d = dist(u, c)
            if best is None or d < best[1]:
                best = (u, d)
        if best:
            brg = (math.degrees(math.atan2(
                (c["lon"] - best[0]["lon"]) * 60.0 * math.cos(math.radians(c["lat"])),
                (c["lat"] - best[0]["lat"]) * 60.0)) + 360) % 360
            nearest.append({"name": c["name"], "type": c["type"], "lat": c["lat"], "lon": c["lon"],
                            "nearest_unit": best[0]["name"], "range_nm": round(best[1], 1),
                            "bearing": round(brg)})
    nearest.sort(key=lambda x: x["range_nm"])

    prev = _SITREP["contacts"]
    cur = {}
    for c in contacts:
        cur[c.get("guid") or str(_sig(c))] = c
    new = [c for k, c in cur.items() if k not in prev]
    changed = [c for k, c in cur.items() if k in prev and _sig(prev[k]) != _sig(c)]
    gone = [c for k, c in prev.items() if k not in cur]
    baseline = _SITREP["ts"] is None or bool(args.get("reset"))
    _SITREP.update(ts=st.get("time"), contacts=cur)

    def brief(c):
        return {"name": c.get("name"), "type": c.get("type"), "lat": c.get("lat"), "lon": c.get("lon")}

    out = {
        "time": st.get("time"),
        "title": st.get("title"),
        "mode": st.get("mode"),
        "player_side": st.get("player_side"),
        "own": {
            "count": len(units),
            "by_type": by_type,
            "airborne_aircraft": airborne,
            "combat_by_class": by_class,
            "truncated": ures["truncated"],
        },
        "contacts": {
            "count": con["count"],
            "truncated": con["truncated"],
            "by_type": dict(Counter(c["type"] for c in contacts)),
            "new": len(new), "changed": len(changed), "gone": len(gone),
        },
        "nearest": nearest[:int(args.get("nearest", 5))],
        "elapsed_ms": {"units": ures["elapsed_ms"], "contacts": con["elapsed_ms"]},
    }
    if baseline:
        out["baseline"] = True
    if args.get("full"):
        out["contacts_list"] = [brief(c) for c in contacts]
    else:
        out["delta"] = {"new": [brief(c) for c in new[:20]],
                        "changed": [brief(c) for c in changed[:20]],
                        "gone": [{"name": c.get("name"), "type": c.get("type")} for c in gone[:20]]}
    return out


def t_unit(args):
    ref = args.get("ref")
    if not ref:
        raise ValueError("ref is required (guid or exact name)")
    vs = visible_sides()
    if vs is None:
        return LIVE.lua_json(r"""
          local u = __cmo.find_unit(%s)
          if not u then return { found = false } end
          local rec = __cmo.sum_unit(tostring(u.guid), true)
          if not rec then return { found = false } end
          rec.found = true
          return rec
        """ % lua_quote(ref))
    rec = LIVE.lua_json(r"""
      local u = __cmo.find_unit_scoped(%s, %s)
      if not u then return { found = false } end
      local rec = __cmo.sum_unit(tostring(u.guid), true)
      if not rec then return { found = false } end
      rec.found = true
      return rec
    """ % (lua_quote(ref), lua_set(vs)))
    if rec.get("found"):
        return rec
    # fall back to the fog-of-war contact view (that is what a player would see)
    hit = LIVE.lua_json(r"""
      local out = nil
      local cs = __cmo.contacts(%s)
      for _, c in ipairs(cs) do
        if c.guid == %s or c.name == %s then out = c break end
      end
      return out
    """ % (lua_quote(player_side()), lua_quote(ref), lua_quote(ref)))
    if hit:
        return {"found": False, "contact": hit,
                "note": "no friendly unit with that reference; matching contact shown instead"}
    return {"found": False}


def t_contacts(args):
    side = args.get("side", "")
    limit = int(args.get("limit", 30))
    vs = visible_sides()
    if vs is not None:
        if side and side not in vs:
            raise ValueError("side '%s' is not visible to the player" % side)
        side = side or player_side()
    raw = LIVE.lua_json("local items = __cmo.contacts(%s, %d, %s) return {items=items, meta=__cmo.meta}"
                        % (lua_quote(side), limit, lua_quote(args.get("types", ""))))
    rows = raw.get("items") or []
    meta = raw.get("meta") or {}
    if vs is not None:
        rows = [r for r in rows if r.get("side") in vs]
    for c in rows:
        c["assessment"] = _assess(c)
        c["platform"] = c.get("class") or c.get("name")
    if not args.get("detail"):
        keep = ("name", "type", "lat", "lon", "assessment", "platform")
        rows = [{k: c.get(k) for k in keep if k in c} for c in rows]
    return {"contacts": rows, "count": len(rows),
            "truncated": bool(meta.get("truncated")),
            "elapsed_ms": round(meta.get("elapsed_ms") or 0, 1)}


def t_missions(args):
    side = args.get("side", "")
    vs = visible_sides()
    if vs is not None:
        if side and side not in vs:
            raise ValueError("side '%s' is not visible to the player" % side)
        side = side or player_side()
    rows = LIVE.lua_json("return __cmo.missions(%s)" % lua_quote(side))
    if vs is not None:
        rows = [r for r in rows if r.get("side") in vs]
    return rows


# ---------------------------------------------------------------- mission editor

_MISSION_VIEW_LUA = r"""
function __cmo.mission_view(m)
  if m == nil then return nil end
  local out = {}
  local function get(k)
    local ok, v = pcall(function() return m[k] end)
    if ok then return v end
    return nil
  end
  out.guid = tostring(get("guid") or "")
  out.name = tostring(get("name") or "")
  out.type = tostring(get("type") or "")
  out.subtype = tostring(get("subtype") or "")
  out.isactive = tostring(get("isactive") or "")
  out.unitcount = tonumber(get("unitcount")) or 0
  local ul = get("unitlist")
  if type(ul) == "table" then
    out.units = {}
    for _, v in pairs(ul) do
      if type(v) == "table" then out.units[#out.units + 1] = tostring(v.guid or v.name or "?")
      else out.units[#out.units + 1] = tostring(v) end
    end
  end
  if type(ul) == "table" then out.unitcount = #out.units end
  local tl = get("targetlist")
  if type(tl) == "table" then out.targetcount = #tl end
  local keys, scalars = {}, {}
  pcall(function()
    for k, v in pairs(m) do
      local ks = tostring(k); keys[#keys + 1] = ks
      local tv = type(v)
      if tv == "string" or tv == "number" or tv == "boolean" then scalars[ks] = v end
    end
  end)
  table.sort(keys)
  out.keys = keys
  out.scalars = scalars
  local extras = {}
  for _, k in ipairs({"onethirdrule", "OneThirdRule", "onstation", "OnStation", "patrolzone", "PatrolZone", "prosecutionzone", "ProsecutionZone", "starttime", "endtime", "strikeMinimumTrigger", "isactive"}) do
    local ok, v = pcall(function() return m[k] end)
    if ok and v ~= nil then extras[k] = v end
  end
  out.extras = extras
  return out
end
"""


def _lua_lit(v):
    """Python JSON value -> Lua table literal."""
    if v is None:
        return "nil"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return repr(v)
    if isinstance(v, str):
        return lua_quote(v)
    if isinstance(v, (list, tuple)):
        return "{" + ",".join(_lua_lit(x) for x in v) + "}"
    if isinstance(v, dict):
        return "{" + ",".join("[" + lua_quote(str(k)) + "]=" + _lua_lit(x)
                              for k, x in v.items()) + "}"
    raise TypeError("cannot encode %r as Lua" % (v,))


def _zone_lua(zone):
    """[[lat,lon],...] or [{lat,lon},...] -> (Lua area literal, [rp names])."""
    tag = "mp" + os.urandom(2).hex()
    names, items = [], []
    for i, p in enumerate(zone):
        if isinstance(p, dict):
            lat, lon = p["lat"], p["lon"]
        else:
            lat, lon = p[0], p[1]
        n = "%s_%d" % (tag, i + 1)
        names.append(n)
        items.append("{name=%s, latitude=%r, longitude=%r}" % (lua_quote(n), float(lat), float(lon)))
    return "{" + ",".join(items) + "}", names


def t_mission(args):
    """Mission-editor operations: list/get/create/set/activate/deactivate/assign/unassign/targets/delete."""
    action = (args.get("action") or "list").strip().lower()
    vs = visible_sides()
    side = args.get("side") or player_side()
    if vs is not None and side not in vs:
        raise ValueError("side '%s' is not visible to the player" % side)
    if action in ("list", "ls"):
        return LIVE.lua_json(_MISSION_VIEW_LUA + r"""
          local out = {}
          local ok, ms = pcall(ScenEdit_GetMissions, %s)
          if ok and type(ms) == "table" then
            for _, m in pairs(ms) do
              local v = __cmo.mission_view(m)
              if v then out[#out + 1] = v end
            end
          end
          table.sort(out, function(a, b) return a.name < b.name end)
          return out
        """ % lua_quote(side))
    name = args.get("name") or args.get("mission")
    if not name:
        raise ValueError("name is required for action '%s'" % action)
    if action == "get":
        return LIVE.lua_json(_MISSION_VIEW_LUA + r"""
          local m = ScenEdit_GetMission(%s, %s)
          if not m then return {found=false} end
          local out = __cmo.mission_view(m)
          out.found = true
          return out
        """ % (lua_quote(side), lua_quote(name)))
    if action == "create":
        mtype = (args.get("type") or "").strip().lower()
        if not mtype:
            raise ValueError("type is required for create (strike/patrol/support/ferry/...)")
        opts = dict(args.get("options") or {})
        if args.get("subtype"):
            opts["type"] = str(args["subtype"]).lower()
        zone = args.get("zone")
        area_lua, names = "{}", []
        if zone:
            area_lua, names = _zone_lua(zone)
            opts["zone"] = names
        script = _MISSION_VIEW_LUA + r"""
          local side, name = %s, %s
          local zone_names = {%s}
          if #zone_names > 0 then
            local ok, r = pcall(ScenEdit_AddReferencePoint, {side=side, area=%s})
            if not ok then return {ok=false, error=tostring(r)} end
          end
          local m = ScenEdit_AddMission(side, name, %s, %s)
          if m == nil then return {ok=false, error="ScenEdit_AddMission returned nil"} end
          ScenEdit_SetMission(side, name, {isactive=%s})
          local m2 = ScenEdit_GetMission(side, name)
          return {ok=true, mission=__cmo.mission_view(m2) or __cmo.mission_view(m), zone_names=zone_names}
        """ % (lua_quote(side), lua_quote(name),
               ",".join(lua_quote(n) for n in names), area_lua,
               lua_quote(mtype), _lua_lit(opts),
               "true" if args.get("active") else "false")
        return LIVE.lua_json(script)
    if action in ("set", "update"):
        opts = dict(args.get("options") or {})
        return LIVE.lua_json(_MISSION_VIEW_LUA + r"""
          local m = ScenEdit_SetMission(%s, %s, %s)
          local m2 = ScenEdit_GetMission(%s, %s)
          return {ok=(m ~= nil), mission=__cmo.mission_view(m2)}
        """ % (lua_quote(side), lua_quote(name), _lua_lit(opts),
               lua_quote(side), lua_quote(name)))
    if action in ("activate", "deactivate", "inactivate"):
        want = action == "activate"
        return LIVE.lua_json(_MISSION_VIEW_LUA + r"""
          local m = ScenEdit_SetMission(%s, %s, {isactive=%s})
          local m2 = ScenEdit_GetMission(%s, %s)
          return {ok=(m ~= nil), requested=%s, mission=__cmo.mission_view(m2)}
        """ % (lua_quote(side), lua_quote(name),
               "true" if want else "false",
               lua_quote(side), lua_quote(name),
               "true" if want else "false"))
    if action == "delete":
        return LIVE.lua_json(r"""
          local ok, r = pcall(ScenEdit_DeleteMission, %s, %s)
          return {ok=ok, result=tostring(r)}
        """ % (lua_quote(side), lua_quote(name)))
    if action in ("assign", "unassign"):
        units = args.get("units") or []
        if isinstance(units, str):
            units = [units]
        if action == "assign":
            return LIVE.lua_json(r"""
              local side, name = %s, %s
              local units = %s
              local okn, failed = 0, {}
              for i = 1, #units do
                local ok, r = pcall(ScenEdit_AssignUnitToMission, units[i], name, %s)
                if ok and r then okn = okn + 1 else failed[#failed + 1] = units[i] end
              end
              local m = ScenEdit_GetMission(side, name)
              return {ok=(#failed == 0), assigned=okn, failed=failed,
                      unitcount=(m and tonumber(m.unitcount)) or 0}
            """ % (lua_quote(side), lua_quote(name), _lua_lit(units),
                   "true" if args.get("escort") else "false"))
        return LIVE.lua_json(r"""
          local units = %s
          local okn, failed = 0, {}
          for i = 1, #units do
            local ok, r = pcall(ScenEdit_SetUnit, {guid=units[i], unassign=true})
            if ok then okn = okn + 1 else failed[#failed + 1] = units[i] end
          end
          return {ok=(#failed == 0), unassigned=okn, failed=failed}
        """ % _lua_lit(units))
    if action in ("add_targets", "remove_targets"):
        targets = args.get("targets") or []
        if isinstance(targets, str):
            targets = [targets]
        fn = "ScenEdit_AssignUnitAsTarget" if action == "add_targets" else "ScenEdit_RemoveUnitAsTarget"
        return LIVE.lua_json(r"""
          local targets = %s
          local ok, r = pcall(%s, targets, %s)
          local n = (type(r) == "table") and #r or 0
          return {ok=ok, count=n, result=(type(r) == "table") and r or tostring(r)}
        """ % (_lua_lit(targets), fn, lua_quote(name)))
    raise ValueError("unknown mission action: %s" % action)


# ---------------------------------------------------------------- EMCON doctrine

def t_emcon(args):
    """ScenEdit_SetEMCON for a Side, Mission, Group or Unit (single call, no per-unit loop)."""
    scope = (args.get("scope") or "Unit").strip().title()
    if scope not in ("Side", "Mission", "Group", "Unit"):
        raise ValueError("scope must be Side, Mission, Group or Unit")
    name = args.get("name")
    emcon = args.get("emcon")
    if not name or not emcon:
        raise ValueError("name and emcon are required")
    vs = visible_sides()
    if vs is not None and scope == "Side" and name not in vs:
        raise ValueError("side '%s' is not visible to the player" % name)
    return LIVE.lua_json(r"""
      local ok, r = pcall(ScenEdit_SetEMCON, %s, %s, %s)
      return {ok=ok, result=tostring(r)}
    """ % (lua_quote(scope), lua_quote(name), lua_quote(emcon)))


# ---------------------------------------------------------------- special actions

def t_special_action(args):
    """List or execute a player-triggerable CMO special action."""
    action = (args.get("action") or "list").lower()
    if action in ("list", "ls"):
        return LIVE.lua_json(r"""
          local r = ScenEdit_GetSpecialAction({side=%s, mode='list'}) or {}
          local out = {}
          for k, a in pairs(r) do
            if type(a) == 'table' then
              local act = a.isActive; if act == nil then act = a.IsActive end
              local rep = a.isRepeatable; if rep == nil then rep = a.IsRepeatable end
              out[#out + 1] = {guid=tostring(a.guid or k), name=tostring(a.name or ''), isactive=act, isrepeatable=rep, description=tostring(a.description or ''):sub(1, 200)}
            end
          end
          table.sort(out, function(a, b) return a.name < b.name end)
          return {actions=out, count=#out}
        """ % lua_quote(player_side()))
    if action in ("execute", "run", "do"):
        name = args.get("name") or args.get("id")
        if not name:
            raise ValueError("name or id is required")
        return LIVE.lua_json(r"""
          local ok, r = pcall(ScenEdit_ExecuteSpecialAction, %s)
          return {ok=ok, result=tostring(r)}
        """ % lua_quote(name))
    raise ValueError("unknown special action: %s" % action)


# ---------------------------------------------------------------- contact posture

def t_mark_hostile(args):
    """Mark every player-side contact as hostile (Contact.posture='H'); friendly (F) left alone."""
    side = player_side()
    posture = (args.get("posture") or "H").upper()
    if posture not in ("H", "N", "F", "U"):
        raise ValueError("posture must be one of H, N, F, U")
    return LIVE.lua_json(r"""
      local side, target = %s, %s
      local cs = ScenEdit_GetContacts(side) or {}
      local changed, total = 0, 0
      for _, c in pairs(cs) do
        total = total + 1
        local p = tostring(c.posture or '')
        if p ~= target and p ~= 'F' then
          local ok = pcall(function() c.posture = target end)
          if ok then changed = changed + 1 end
        end
      end
      local h, u, n, f, other = 0, 0, 0, 0, 0
      local cs2 = ScenEdit_GetContacts(side) or {}
      for _, c in pairs(cs2) do
        local p = tostring(c.posture or '')
        if p == 'H' then h = h + 1 elseif p == 'U' then u = u + 1 elseif p == 'N' then n = n + 1 elseif p == 'F' then f = f + 1 else other = other + 1 end
      end
      return {total=total, changed=changed, hostile=h, unknown=u, neutral=n, friendly=f, other=other}
    """ % (lua_quote(side), lua_quote(posture)))

def t_order(args):
    ref = args.get("unit")
    if not ref:
        raise ValueError("unit is required")
    sets = []
    for k in ("altitude", "heading", "speed", "throttle", "name", "proficiency",
              "manualthrottle", "manualspeed", "manualaltitude", "forceSpeed"):
        if k in args and args[k] is not None:
            v = args[k]
            sets.append("%s=%s" % (k, lua_quote(v) if isinstance(v, str) else v))
    if args.get("launch"):
        sets.append("launch=true")
    # movement is always a plotted course (what a player does), never a teleport
    course = args.get("course")
    if not course and args.get("latitude") is not None and args.get("longitude") is not None:
        course = [{"lat": args["latitude"], "lon": args["longitude"],
                   "alt": args.get("altitude"), "speed": args.get("speed")}]
    if course:
        pts = []
        for p in course:
            parts = ["latitude=%s" % p["lat"], "longitude=%s" % p["lon"]]
            if p.get("alt") is not None:
                parts.append("altitude=%s" % p["alt"])
            if p.get("speed") is not None:
                parts.append("speed=%s" % p["speed"])
            pts.append("{" + ", ".join(parts) + "}")
        sets.append("course={%s}" % ", ".join(pts))
    if args.get("rtb"):
        sets.append('rtb="Yes"')
    if args.get("mission"):
        sets.append("mission=%s" % lua_quote(args["mission"]))
    vs = visible_sides()
    if vs is not None:
        finder = "__cmo.find_unit_scoped(%s, %s)" % (lua_quote(ref), lua_set(vs))
        notfound = "unit not visible/allowed for the player side"
    else:
        finder = "__cmo.find_unit(%s)" % lua_quote(ref)
        notfound = "unit not found"
    script = ["local u = %s" % finder,
              "if not u then return {ok=false, error=%s} end" % lua_quote(notfound),
              "local g = tostring(u.guid)",
              "local nm = tostring(u.name)",
              "local out = {ok=true, unit=nm, guid=g}"]
    if sets:
        script.append("local ok, err = pcall(function() return ScenEdit_SetUnit({guid=g, %s}) end)" % ", ".join(sets))
        script.append("out.set = {ok=ok, err=tostring(err)}")
        script.append("local d = ScenEdit_GetUnit({guid=g})")
        script.append("if d then out.after = {lat=tonumber(d.latitude), lon=tonumber(d.longitude), "
                      "speed=tonumber(d.speed), heading=tonumber(d.heading), alt=tonumber(d.altitude)} end")
    if args.get("attack"):
        atk = args["attack"]
        if vs is not None:
            contact = atk.get("contact", "")
            _looks_guid = bool(re.match(r"^[A-Za-z0-9_\-]{10,}$", str(contact))) and " " not in str(contact)
            known = True if _looks_guid else LIVE.lua_json(r"""
              local hit = false
              local cs = __cmo.contacts(%s)
              for _, c in ipairs(cs) do
                if c.guid == %s or c.name == %s then hit = true break end
              end
              return hit
            """ % (lua_quote(player_side()), lua_quote(contact), lua_quote(contact)))
            if not known:
                raise ValueError("contact '%s' is not in the player side's contact list" % contact)
        script.append("local ok2, err2 = pcall(function() return ScenEdit_AttackContact(g, %s, {mode=%d, qty=%d}) end)"
                      % (lua_quote(atk.get("contact", "")), int(atk.get("mode", 0)), int(atk.get("qty", 0))))
        script.append("out.attack = {ok=ok2, err=tostring(err2)}")
    if args.get("emcon"):
        script.append("local ok3, err3 = pcall(function() return ScenEdit_SetEMCON('Unit', nm, %s) end)" % lua_quote(args["emcon"]))
        script.append("out.emcon = {ok=ok3, err=tostring(err3)}")
    script.append("return out")
    return LIVE.lua_json("\n".join(script))


def _current_time():
    out = LIVE.run('return tostring(ScenEdit_CurrentTime())')
    try:
        return int(float(out))
    except Exception:
        return None


def _is_running(wait=2.2):
    """Return True as soon as the sim clock advances (poll), False if it stays still."""
    t1 = _current_time()
    if t1 is None:
        return None
    deadline = time.time() + wait
    while time.time() < deadline:
        time.sleep(0.05)
        t2 = _current_time()
        if t2 is None:
            return None
        if t2 > t1:
            return True
    return False


def t_pause(args):
    # A short probe catches a hot clock without sleeping through 2.2 s of extra sim time.
    running = _is_running(wait=0.25)
    if running is not True:
        running = _is_running()
    if running is False:
        return {"changed": False, "reason": "already paused", "running": False}
    res = key_press(0x20)
    res["changed"] = True
    res["running_before"] = running
    return res


def t_resume(args):
    running = _is_running()
    if running is True:
        return {"changed": False, "reason": "already running", "running": True}
    res = key_press(0x20)
    res["changed"] = True
    res["running_before"] = running
    return res


def key_press(vk):
    pid = LIVE.pid or (cmo_inject.find_pids() or [None])[0]
    if not pid:
        raise RuntimeError("Command.exe is not running")
    u = ctypes.windll.user32
    main = cmo_inject.main_window(pid)
    if not main:
        raise RuntimeError("main window not found")
    u.PostMessageW(main, 0x0100, vk, 0x003D0001)  # WM_KEYDOWN
    time.sleep(0.03)
    u.PostMessageW(main, 0x0101, vk, 0xC03D0001)  # WM_KEYUP
    return {"posted": True, "vk": vk, "hwnd": main}


def _live_compression(value):
    """Apply a CMO time-compression level and remember it."""
    out = LIVE.run("local ok = pcall(function() return VP_SetTimeCompression(%d) end) return tostring(ok)" % int(value))
    if out == "true":
        _set_comp(int(value))
        return True
    return False


def _quick_pause():
    """Press Space and confirm the sim clock stops by polling it in 50 ms steps.

    This avoids any fixed sleeping probe while the simulation is live. At high
    compression a fixed wait is enough for a large uncontrolled overshoot; this
    returns as soon as the clock is stable.
    """
    key_press(0x20)
    last = _current_time()
    same = 0
    for _ in range(40):
        time.sleep(0.05)
        cur = _current_time()
        if cur is not None and cur == last:
            same += 1
            if same >= 3:
                return {"paused": True, "time": cur}
        else:
            same = 0
        if cur is not None:
            last = cur
    return {"paused": False, "time": last}


def _enum_windows():
    out = []
    CB = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(h, lp):
        out.append(h)
        return True

    ctypes.windll.user32.EnumWindows(CB(cb), 0)
    return out


# ---------------------------------------------------------------- platform intel (python side)

_PLATFORM = {"path": None, "maps": None}
_TABLE_FOR = {"Aircraft": "DataAircraft", "Ship": "DataShip", "Submarine": "DataSubmarine",
              "Facility": "DataFacility", "Group": "DataFacility", "Weapon": "DataFacility"}


def _platform_maps():
    """dbid -> platform name, resolved from the scenario's SQLite DB (never in-game)."""
    if _PLATFORM["maps"] is not None:
        return _PLATFORM["maps"]
    pid = LIVE.pid or (cmo_inject.find_pids() or [None])[0]
    exe = cmo_inject.exe_path(pid) if pid else None
    dbdir = os.path.join(os.path.dirname(exe), "DB") if exe else None
    path = None
    if dbdir and os.path.isdir(dbdir):
        dbname = None
        try:
            dbname = (t_scenario({}) or {}).get("db_version")
        except Exception:
            dbname = None
        if dbname:
            cand = os.path.join(dbdir, dbname)
            if os.path.exists(cand):
                path = cand
        if path is None:
            import glob as _g
            cands = sorted(_g.glob(os.path.join(dbdir, "DB3K_*.db3")))
            path = cands[-1] if cands else None
    maps = {}
    if path:
        import sqlite3
        try:
            con = sqlite3.connect(path)
            for table in ("DataAircraft", "DataShip", "DataSubmarine", "DataFacility"):
                try:
                    maps[table] = {str(r[0]): r[1] for r in con.execute("select ID, Name from " + table)}
                except Exception:
                    maps[table] = {}
        except Exception:
            maps = {}
    _PLATFORM.update(path=path, maps=maps)
    return maps


def _platform_of(item):
    maps = _platform_maps()
    table = _TABLE_FOR.get(item.get("type"))
    if not maps or not table:
        return None
    return maps.get(table, {}).get(str(item.get("dbid") or ""))


_HOSTILE_HINTS = ("mirage", "f-ck", "ching kuo", "f-16", "f-5", "idf", "e-2k", "e-2t",
                  "hawkeye", "aew", "perry", "lafayette", "kidd", "knox", "shenyang", "agosta")
_NEUTRAL_HINTS = ("civil", "airliner", "cargo", "tanker", "fishing", "ferry", "b737",
                  "a320", "a330", "md-11", "cessna", "helicopter")


def _assess(contact):
    name = (contact.get("name") or "").lower()
    if any(h in name for h in _NEUTRAL_HINTS):
        return "neutral"
    if any(h in name for h in _HOSTILE_HINTS):
        return "hostile"
    if any(name.startswith(p) for p in ("fighter", "aircraft", "ship", "sub", "boat", "aew")):
        return "unknown"
    return "unknown"


_WATCH = {"ts": None, "contacts": {}, "units": set(), "scores": {}}

EVENTS_PATH = os.path.join(HERE, "patrol_events.jsonl")
CURSOR_PATH = os.path.join(HERE, "patrol_cursor.json")
_OUT_LOCK = __import__("threading").Lock()


def _read_cursor():
    try:
        with open(CURSOR_PATH, encoding="utf-8") as f:
            return json.load(f).get("offset", 0)
    except Exception:
        return 0


def _write_cursor(offset):
    with open(CURSOR_PATH, "w", encoding="utf-8") as f:
        json.dump({"offset": offset}, f)


def _read_events(offset=0, since_minutes=None, kinds=None, limit=100):
    if not os.path.exists(EVENTS_PATH):
        return [], 0, 0
    with open(EVENTS_PATH, "rb") as f:
        data = f.read()
    start = 0 if since_minutes else min(offset, len(data))
    chunk = data[start:]
    events = []
    cutoff = (time.time() - since_minutes * 60) if since_minutes else None
    for ln in chunk.decode("utf-8", "replace").splitlines():
        if not ln.strip():
            continue
        try:
            e = json.loads(ln)
        except Exception:
            continue
        if cutoff is not None and float(e.get("ts") or 0) < cutoff:
            continue
        if kinds and e.get("kind") not in kinds:
            continue
        events.append(e)
    return events[-limit:], start, len(data)


_TARGET_RULES = [
    (("aew", "e-2k", "e-2t", "hawkeye"), 95, "空中预警机：力量倍增器，优先压制"),
    (("kidd", "perry", "lafayette", "knox"), 85, "水面战斗舰：反舰威胁"),
    (("mirage",), 82, "幻影 2000：BVR 拦截主力"),
    (("f-16",), 78, "F-16：多用途战斗机"),
    (("f-ck", "ching kuo"), 74, "F-CK-1C：本土防空主力"),
    (("f-5",), 55, "F-5E：二代机，威胁较低"),
]


def t_targets(args):
    """Classify contacts (hostile/neutral/unknown) and rank strike priority in python."""
    import math
    rows = t_contacts({"limit": int(args.get("limit", 400)), "detail": True,
                       "types": args.get("types", "Air,Surface,Sub")})["contacts"]
    own = t_units({"limit": 5000})["units"]
    combat = [u for u in own if u["type"] in ("Aircraft", "Ship")]
    out = []
    for c in rows:
        name = (c.get("name") or "").lower()
        assessment = _assess(c)
        score, reason = 25, "未识别目标"
        for keys, s, r in _TARGET_RULES:
            if any(k in name for k in keys):
                score, reason = s, r
                break
        best = None
        for u in combat:
            if None in (u.get("lat"), u.get("lon"), c.get("lat"), c.get("lon")):
                continue
            dy = (c["lat"] - u["lat"]) * 60.0
            dx = (c["lon"] - u["lon"]) * 60.0 * math.cos(math.radians((c["lat"] + u["lat"]) / 2))
            d = math.hypot(dx, dy)
            if best is None or d < best[1]:
                best = (u, d)
        closing = False
        if best and c.get("heading") is not None and best[1] > 0.5:
            brg_to_unit = (math.degrees(math.atan2(
                (best[0]["lon"] - c["lon"]) * 60.0 * math.cos(math.radians(c["lat"])),
                (best[0]["lat"] - c["lat"]) * 60.0)) + 360) % 360
            diff = abs((c["heading"] - brg_to_unit + 180) % 360 - 180)
            closing = diff < 45 and best[1] < 150
        if best and best[1] < 60:
            score += 12
        elif best and best[1] < 120:
            score += 5
        if closing:
            score += 15
            reason = reason + "，正逼近"
        if assessment == "neutral":
            score, reason = 5, "中立/民用目标，禁止攻击"
        out.append({"name": c.get("name"), "type": c.get("type"), "assessment": assessment,
                    "lat": c.get("lat"), "lon": c.get("lon"),
                    "range_nm": round(best[1], 1) if best else None,
                    "nearest_unit": best[0]["name"] if best else None,
                    "priority": score, "reason": reason})
    out.sort(key=lambda x: -x["priority"])
    from collections import Counter
    return {"targets": out[:int(args.get("max", 10))], "count": len(out),
            "assessment": dict(Counter(t["assessment"] for t in out))}


def t_events(args):
    """Event log: unread events, or a time window of contact/threat/loss events."""
    since = args.get("since_minutes")
    kinds = args.get("kinds")
    limit = int(args.get("limit", 100))
    drain = bool(args.get("drain"))
    off = _read_cursor()
    events, start, end = _read_events(off, since_minutes=since, kinds=kinds, limit=limit)
    if drain and not since:
        _write_cursor(end)
    status = None
    try:
        with open(os.path.join(HERE, "patrol_status.json"), encoding="utf-8") as f:
            status = json.load(f)
    except Exception:
        pass
    return {"events": events, "count": len(events),
            "window_minutes": since, "kinds": kinds,
            "patrol": status}

ALERT_EVENTS = ("own_loss", "own_new", "threat", "new_contact", "lost_contact", "score")
_ALERT_CFG = {
    "events": list(ALERT_EVENTS),
    "threat_nm": 60.0,
    "types": "Air,Surface,Sub",
    "max_items": 20,
}


def t_alerts(args):
    """Subscription-based delta feed: the model chooses which event classes it receives."""
    import math
    if args.get("configure"):
        for k, v in args["configure"].items():
            if v is not None and k in _ALERT_CFG:
                _ALERT_CFG[k] = v
    if args.get("events") is not None:
        _ALERT_CFG["events"] = [e for e in args["events"] if e in ALERT_EVENTS]
    if args.get("threat_nm") is not None:
        _ALERT_CFG["threat_nm"] = float(args["threat_nm"])
    if args.get("types") is not None:
        _ALERT_CFG["types"] = args["types"]
    if args.get("max_items") is not None:
        _ALERT_CFG["max_items"] = int(args["max_items"])

    want = set(_ALERT_CFG["events"])
    cap = int(_ALERT_CFG["max_items"])
    need_contacts = bool(want & {"new_contact", "lost_contact", "threat"})

    st = t_status({})
    now = st.get("time")
    units = t_units({"limit": 5000})["units"]
    cur_c = {}
    if need_contacts:
        con = t_contacts({"limit": int(args.get("contact_limit", 400)), "types": _ALERT_CFG["types"]})
        cur_c = {c["guid"]: c for c in con["contacts"] if c.get("guid")}
    cur_u = {u["guid"]: u for u in units if u.get("guid")}
    cur_s = {s["side"]: s.get("score") for s in t_sides({}) if s.get("score") is not None}

    if args.get("reset") or _WATCH["ts"] is None or (need_contacts and not _WATCH["contacts"] and cur_c):
        _WATCH.update(ts=now, contacts=cur_c, units=set(cur_u), scores=cur_s)
        return {"baseline": True, "time": now, "config": dict(_ALERT_CFG),
                "contacts": len(cur_c), "own_units": len(cur_u), "scores": cur_s}

    prev_c, prev_u, prev_s = _WATCH["contacts"], _WATCH["units"], _WATCH["scores"]
    out = {"time": now, "since": _WATCH["ts"], "config": dict(_ALERT_CFG)}

    if "new_contact" in want or "threat" in want:
        new_c = [c for g, c in cur_c.items() if g not in prev_c]
    else:
        new_c = []
    if "new_contact" in want:
        out["new_contacts"] = new_c[:cap]
        out["new_contact_count"] = len(new_c)
    if "lost_contact" in want:
        lost_c = [c for g, c in prev_c.items() if g not in cur_c]
        out["lost_contacts"] = lost_c[:cap]
        out["lost_contact_count"] = len(lost_c)
    if "own_loss" in want:
        out["own_lost_units"] = [g for g in prev_u if g not in cur_u][:cap]
    if "own_new" in want:
        out["own_new_units"] = [cur_u[g]["name"] for g in cur_u if g not in prev_u][:cap]
    if "score" in want:
        out["score_delta"] = {s: {"from": prev_s.get(s), "to": cur_s[s]}
                              for s in cur_s if prev_s.get(s) != cur_s[s]}
    if "threat" in want:
        combat = [u for u in units if u["type"] in ("Aircraft", "Ship")]
        warnings = []
        for c in new_c:
            best = None
            for u in combat:
                if None in (u.get("lat"), u.get("lon"), c.get("lat"), c.get("lon")):
                    continue
                dy = (c["lat"] - u["lat"]) * 60.0
                dx = (c["lon"] - u["lon"]) * 60.0 * math.cos(math.radians((c["lat"] + u["lat"]) / 2))
                d = math.hypot(dx, dy)
                if best is None or d < best[1]:
                    best = (u, d)
            if best and best[1] <= float(_ALERT_CFG["threat_nm"]):
                warnings.append({"contact": c.get("name"), "type": c.get("type"),
                                 "range_nm": round(best[1], 1), "nearest_unit": best[0]["name"]})
        out["threat_warnings"] = warnings[:cap]

    _WATCH.update(ts=now, contacts=cur_c, units=set(cur_u), scores=cur_s)
    return out


def t_time(args):
    """Player-level time control: read, set compression, fast-forward to +N sim minutes, resume/pause."""
    action = (args.get("action") or "status").lower()
    if action in ("status", "get"):
        st = t_status({"probe": True})
        import datetime as _dt
        return {"time": st.get("time"),
                "iso": _dt.datetime.fromtimestamp(st["time"], _dt.UTC).isoformat() if st.get("time") else None,
                "running": st.get("time_advancing"),
                "compression": _LAST_COMPRESSION}
    if action == "set":
        v = int(args.get("value", 3))
        out = LIVE.run("local ok = pcall(function() return VP_SetTimeCompression(%d) end) return tostring(ok)" % v)
        if out == "true":
            _set_comp(v)
        return {"value": v, "ok": out == "true", "note": "0=1s 1=2s 2=5s 3=15s 4=coarse1s 5=coarse5s"}
    if action in ("resume", "run"):
        return t_resume(args)
    if action in ("pause", "halt"):
        return t_pause(args)
    if action in ("probe", "rate"):
        secs = float(args.get("seconds", 8))
        was_running = _is_running()
        if was_running is False:
            key_press(0x20)
            time.sleep(0.15)
        t0 = time.time()
        s0 = _current_time()
        time.sleep(secs)
        s1 = _current_time()
        t1 = time.time()
        stop = None
        if was_running is False:
            # Pause as soon as the measurement ends; never add a fixed running wait
            # here, which was the old source of extra simulation time.
            stop = _quick_pause()
        sim = (s1 - s0) if (s0 is not None and s1 is not None) else 0
        real = t1 - t0
        return {"compression": _LAST_COMPRESSION, "sim_seconds": sim,
                "real_seconds": round(real, 1),
                "rate": round(sim / real, 2) if real > 0 else None,
                "paused_before": was_running is False,
                "paused_confirmed": bool(stop and stop.get("paused")),
                "end_time": stop.get("time") if stop else s1}
    if action in ("fast_forward", "ff", "warp"):
        minutes = float(args.get("minutes", 10))
        max_real = float(args.get("max_real_seconds", 60))
        requested = max(0, min(5, int(args.get("compression", 5))))
        # Coarse 1s/5s modes can advance hundreds of sim-seconds between polls on
        # a small scenario. Cap the bulk at 4 and drop to 3 near the target.
        comp = min(requested, 4)
        if minutes * 60 <= 180:
            comp = min(comp, 3)
        _live_compression(comp)
        running_before = _is_running()
        if running_before is None:
            raise RuntimeError("cannot read sim time")
        if running_before is False:
            key_press(0x20)
            time.sleep(0.15)
        # From here on the clock is live. Guarantee a pause even if a time read
        # returns nothing (this happened once after a special-action message box).
        stop = None
        try:
            start = _current_time()
            if start is None:
                raise RuntimeError("cannot read sim time after resuming; simulation will be paused")
            target = start + int(minutes * 60)
            t0 = time.time()
            cur = start
            used_comp = comp
            while time.time() - t0 < max_real:
                cur = _current_time() or cur
                if cur >= target:
                    break
                if used_comp > 3 and target - cur <= 180:
                    if _live_compression(3):
                        used_comp = 3
                    continue
                time.sleep(0.05)
            # Stop immediately with Space and poll for a stable clock. Never sleep
            # a fixed interval while the clock is still running.
            stop = _quick_pause()
            if stop.get("time") is not None:
                cur = stop["time"]
            if stop.get("paused"):
                _live_compression(requested)
            return {"start": start, "end": cur, "target": target,
                    "advanced_sim_seconds": cur - start,
                    "real_seconds": round(time.time() - t0, 1),
                    "reached_target": cur >= target,
                    "compression": requested, "bulk_compression": used_comp,
                    "overshoot_seconds": max(0, cur - target),
                    "paused_confirmed": bool(stop.get("paused"))}
        finally:
            if stop is None or not stop.get("paused"):
                try:
                    _quick_pause()
                except Exception:
                    pass
    raise ValueError("unknown action: %s" % action)


def t_time_compression(args):
    n = int(args.get("value", 1))
    out = LIVE.run("return tostring((function() local ok, e = pcall(function() return VP_SetTimeCompression(%d) end) "
                   "return tostring(ok) .. '|' .. tostring(e) end)())" % n)
    return {"requested": n, "result": out}


def t_lua(args):
    if fog_enabled() and not ALLOW_LUA:
        raise RuntimeError("cmo_lua is disabled in fog mode (it would bypass the visibility policy); "
                           "start the server with --allow-lua or set CMO_ALLOW_LUA=1 to override")
    src = args.get("script", "")
    out = LIVE.run(src)
    return {"result": out}


TOOLS = [
    ("cmo_status", "Scenario summary: title, sides, unit/contact counts, current scenario time, pid. probe=true also samples twice (1.1s) to tell whether the sim is running.",
     {"type": "object", "properties": {"probe": {"type": "boolean"}}}),
    ("cmo_scenario", "Scenario dossier: title, date/time, duration, DB/build, complexity, objectives, ROE, threat and asset lists, plus the full description/briefing text.",
     {"type": "object", "properties": {}}),
    ("cmo_situation", "GLOBAL picture read in full internally, returned as a delta since the previous call (new/changed/gone contacts + nearest threats) to save context. full=true returns the complete contact list; reset=true rebaselines.",
     {"type": "object", "properties": {"contact_limit": {"type": "integer"}, "nearest": {"type": "integer"},
                                        "full": {"type": "boolean"}, "reset": {"type": "boolean"}}}),
    ("cmo_sides", "Per-side summary: units, contacts, score, whether it is the player side.",
     {"type": "object", "properties": {}}),
    ("cmo_units", "Compact unit list (default 40 rows, name/class/type/position/speed only). detail=true adds fuel/weapons/mission; raise limit only when needed.",
     {"type": "object", "properties": {
         "side": {"type": "string"},
         "detail": {"type": "boolean"},
         "types": {"type": "string", "description": "comma list, e.g. 'Aircraft,Ship'"},
         "near": {"type": "object", "properties": {
             "lat": {"type": "number"}, "lon": {"type": "number"}, "radius_nm": {"type": "number"}},
             "required": ["lat", "lon"]},
         "limit": {"type": "integer"}}}),
    ("cmo_arsenal", "Aggregate aircraft by class + current loadout (counts). Shows what is actually armed; server-side, cheap.",
     {"type": "object", "properties": {"types": {"type": "string"}, "limit": {"type": "integer"}, "max": {"type": "integer"}}}),
    ("cmo_unit", "Detailed unit record by guid or exact name.",
     {"type": "object", "required": ["ref"], "properties": {"ref": {"type": "string"}}}),
    ("cmo_contacts", "Compact contact list (default 30 rows, name/type/position/assessment). detail=true adds kinematics; types filters e.g. 'Air,Surface,Sub'.",
     {"type": "object", "properties": {"side": {"type": "string"}, "limit": {"type": "integer"},
         "detail": {"type": "boolean"},
         "types": {"type": "string", "description": "comma list, e.g. 'Air,Surface,Sub'"}}}),
    ("cmo_missions", "Missions per side.",
     {"type": "object", "properties": {"side": {"type": "string"}}}),
    ("cmo_order", "Issue orders to one unit: move (lat/lon/heading/speed/altitude), RTB, EMCON, mission assignment, attack a contact.",
     {"type": "object", "required": ["unit"], "properties": {
         "unit": {"type": "string"},
         "latitude": {"type": "number"}, "longitude": {"type": "number"},
         "altitude": {"type": "number"}, "heading": {"type": "number"}, "speed": {"type": "number"},
         "throttle": {"type": "string"}, "mission": {"type": "string"}, "rtb": {"type": "boolean"},
         "manualthrottle": {"description": "manual throttle preset (FullStop|Loiter|Cruise|Full|Flank); persists unlike throttle/speed alone"},
         "manualspeed": {"description": "manual speed value or current (persists)"},
         "manualaltitude": {"description": "manual desired altitude/depth in metres (persists)"},
         "forceSpeed": {"type": "boolean"},
         "launch": {"type": "boolean", "description": "launch from base (player action)"},
         "emcon": {"type": "string"},
         "course": {"type": "array", "items": {"type": "object", "properties": {
             "lat": {"type": "number"}, "lon": {"type": "number"},
             "alt": {"type": "number"}, "speed": {"type": "number"}},
             "required": ["lat", "lon"]}},
         "attack": {"type": "object", "properties": {
             "contact": {"type": "string"}, "mode": {"type": "integer"}, "qty": {"type": "integer"}}}}}),
    ("cmo_targets", "Classify every contact (hostile/neutral/unknown) and rank strike priority; all assessment runs in the MCP server.",
     {"type": "object", "properties": {"types": {"type": "string"}, "limit": {"type": "integer"},
                                        "max": {"type": "integer"}}}),
    ("cmo_events", "Event log. No args = unread events since the last drain; since_minutes=N = events in the last N minutes (contact log window); kinds filters own_loss/threat/new_contact/lost_contact; drain=true advances the cursor.",
     {"type": "object", "properties": {
         "since_minutes": {"type": "number"},
         "kinds": {"type": "array", "items": {"type": "string"}},
         "limit": {"type": "integer"}, "drain": {"type": "boolean"}}}),
    ("cmo_alerts", "SUBSCRIBABLE delta feed. The model picks which event classes it receives via 'events' (own_loss, own_new, threat, new_contact, lost_contact, score) and persists them with 'configure'. Only subscribed fields are returned; first call is the baseline.",
     {"type": "object", "properties": {
         "reset": {"type": "boolean"},
         "events": {"type": "array", "items": {"type": "string", "enum": ["own_loss", "own_new", "threat", "new_contact", "lost_contact", "score"]}},
         "configure": {"type": "object"},
         "threat_nm": {"type": "number"}, "types": {"type": "string"},
         "max_items": {"type": "integer"}, "contact_limit": {"type": "integer"}}}),
    ("cmo_time", "PLAYER time control. action=status; action=set {value} sets compression (0..5); action=probe {seconds?} measures effective speed and pauses back; action=fast_forward {minutes, compression?, max_real_seconds?} runs until +N sim-minutes then pauses with adaptive compression (bulk capped at 4, drops to 3 near target, immediate Space + clock-stability check to avoid overshoot); action=resume|pause.",
     {"type": "object", "properties": {
         "action": {"type": "string", "enum": ["status", "set", "probe", "fast_forward", "resume", "pause"]},
         "value": {"type": "integer"}, "minutes": {"type": "number"},
         "compression": {"type": "integer"}, "max_real_seconds": {"type": "number"},
         "seconds": {"type": "number"}}}),
    ("cmo_pause", "Pause the simulation (posts the game's Space hotkey).",
     {"type": "object", "properties": {}}),
    ("cmo_resume", "Resume the simulation (posts the game's Space hotkey).",
     {"type": "object", "properties": {}}),
    ("cmo_time_compression", "Set time compression via VP_SetTimeCompression.",
     {"type": "object", "required": ["value"], "properties": {"value": {"type": "integer"}}}),
    ("cmo_mission", "Mission editor: list/get/create/set/activate/deactivate/delete/assign/unassign/add_targets/remove_targets. create defaults to INACTIVE (isactive=false); activate at the designated time. Fields follow ScenEdit mission options (patrolzone=/prosecutionZone=/onethirdrule=... via options).",
     {"type": "object", "required": ["action"], "properties": {
         "action": {"type": "string", "enum": ["list", "get", "create", "set", "activate", "deactivate", "delete", "assign", "unassign", "add_targets", "remove_targets"]},
         "name": {"type": "string", "description": "mission name (or guid)"},
         "type": {"type": "string", "description": "MissionType for create: strike, patrol, support, ferry, mining, mineclearing, cargo"},
         "subtype": {"type": "string", "description": "mission subtype, e.g. air/AAW, land, naval, sub, SEAD"},
         "zone": {"type": "array", "description": "for create: [[lat,lon],...] zone; reference points are created automatically", "items": {"type": "array", "items": {"type": "number"}}},
         "options": {"type": "object", "description": "ScenEdit mission option fields (onethirdrule, onstation, ...)"},
         "units": {"type": "array", "items": {"type": "string"}, "description": "unit guids for assign/unassign"},
         "targets": {"type": "array", "items": {"type": "string"}, "description": "contact guids for add_targets/remove_targets"},
         "escort": {"type": "boolean", "description": "assign as escort for a strike mission"},
         "active": {"type": "boolean", "description": "create only: true to leave active; default false (inactive)"},
         "side": {"type": "string"}}}),

    ("cmo_lua", "Escape hatch: run a Lua chunk inside the game and return its string result.",
     {"type": "object", "required": ["script"], "properties": {"script": {"type": "string"}}}),
    ("cmo_emcon", "Set EMCON doctrine for Side / Mission / Group / Unit via ScenEdit_SetEMCON (e.g. scope=Side name=China emcon=Radar=Passive). Use for theater-wide radar silence before EMP, instead of unit-by-unit calls.",
     {"type": "object", "required": ["scope", "name", "emcon"], "properties": {"scope": {"type": "string", "enum": ["Side", "Mission", "Group", "Unit"]}, "name": {"type": "string"}, "emcon": {"type": "string", "description": "e.g. Radar=Passive or Radar=Active;OECM=Active"}}}),
    ("cmo_special_action", "List player-triggerable CMO special actions (ScenEdit_GetSpecialAction) or execute one by name/guid (ScenEdit_ExecuteSpecialAction) — the same player action as the Special Actions menu. Use list first; execute only when its in-game conditions are met.",
     {"type": "object", "required": ["action"], "properties": {"action": {"type": "string", "enum": ["list", "execute"]}, "name": {"type": "string"}}}),
    ("cmo_mark_hostile", "Mark all player-side contacts as hostile by setting Contact.posture=H (unknown targets stay unengaged otherwise). Friendly contacts are left alone. Call again after new contacts appear.",
     {"type": "object", "properties": {"posture": {"type": "string", "enum": ["H", "N", "F", "U"], "description": "default H (hostile)"}}}),
]

IMPL = {
    "cmo_status": t_status,
    "cmo_scenario": t_scenario,
    "cmo_situation": t_situation,
    "cmo_sides": t_sides,
    "cmo_units": t_units,
    "cmo_arsenal": t_arsenal,
    "cmo_unit": t_unit,
    "cmo_contacts": t_contacts,
    "cmo_missions": t_missions,
    "cmo_mission": t_mission,
    "cmo_emcon": t_emcon,
    "cmo_special_action": t_special_action,
    "cmo_mark_hostile": t_mark_hostile,
    "cmo_order": t_order,
    "cmo_time": t_time,
    "cmo_alerts": t_alerts,
    "cmo_events": t_events,
    "cmo_targets": t_targets,
    "cmo_pause": t_pause,
    "cmo_resume": t_resume,
    "cmo_time_compression": t_time_compression,
    "cmo_lua": t_lua,
}


def _send(obj):
    with _OUT_LOCK:
        sys.stdout.write(json.dumps(obj) + "\n")
        sys.stdout.flush()


def _watch_config():
    try:
        with open(os.path.join(HERE, "watch_config.json"), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _notifier_loop():
    off = _read_cursor()
    while True:
        time.sleep(10)
        try:
            events, _start, end = _read_events(off, limit=20)
            if events:
                _send({"jsonrpc": "2.0", "method": "notifications/message",
                       "params": {"level": "info", "logger": "cmo",
                                  "data": {"events": events}}})
                off = end
        except Exception:
            pass


def main():
    global MODE, ALLOW_LUA
    argv = sys.argv[1:]
    for i, a in enumerate(argv):
        if a == "--mode" and i + 1 < len(argv):
            MODE = argv[i + 1].lower()
        elif a.startswith("--mode="):
            MODE = a.split("=", 1)[1].lower()
        elif a == "--allow-lua":
            ALLOW_LUA = True
        elif a == "--no-lua":
            ALLOW_LUA = False
    if fog_enabled() and os.environ.get("CMO_ALLOW_LUA") is None:
        ALLOW_LUA = False
    cfg = _watch_config()
    report_mode = (cfg.get("report_mode") or "interval").lower()
    sys.stderr.write("cmo-adjutant mode=%s lua=%s report=%s\n" % (MODE, ALLOW_LUA, report_mode))
    sys.stderr.flush()
    if report_mode == "push":
        import threading
        threading.Thread(target=_notifier_loop, daemon=True).start()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        mid = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}
        if method == "initialize":
            resp = {"protocolVersion": params.get("protocolVersion", "2024-11-05"),
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "cmo-adjutant", "version": "1.0.0"}}
        elif method == "tools/list":
            resp = {"tools": [{"name": n, "description": d, "inputSchema": s} for n, d, s in TOOLS]}
        elif method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            try:
                out = IMPL[name](args)
                resp = {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}],
                        "isError": False}
            except Exception as e:
                resp = {"content": [{"type": "text", "text": "ERROR: %s" % e}], "isError": True}
        elif method.startswith("notifications/"):
            continue
        else:
            resp = {"error": {"code": -32601, "message": "unknown method " + method}}
        _send({"jsonrpc": "2.0", "id": mid, "result": resp})


def selftest():
    print("pid:", cmo_inject.find_pids())
    print("status:", json.dumps(t_status({}), ensure_ascii=False))
    print("units:", json.dumps(t_units({"limit": 10}), ensure_ascii=False)[:1200])
    print("time:", t_lua({"script": "return tostring(ScenEdit_CurrentTime())"}))


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        main()
