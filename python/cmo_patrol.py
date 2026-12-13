"""Standalone CMO patrol daemon: polls the bridge on its own, writes events to a queue.

Usage:
  python cmo_patrol.py            # run the patrol loop (detached)
  python cmo_patrol.py --drain    # print events queued since the last drain
  python cmo_patrol.py --status   # print patrol status
"""
import json
import math
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cmo_mcp as m

CFG_PATH = os.path.join(HERE, "watch_config.json")
EVENTS_PATH = os.path.join(HERE, "patrol_events.jsonl")
STATUS_PATH = os.path.join(HERE, "patrol_status.json")
CURSOR_PATH = os.path.join(HERE, "patrol_cursor.json")
DEFAULT_CFG = {"events": ["own_loss", "threat", "new_contact"], "threat_nm": 60,
               "types": "Air,Surface,Sub", "max_items": 8, "interval_s": 60}


def load_cfg():
    try:
        with open(CFG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}
    out = dict(DEFAULT_CFG)
    out.update({k: v for k, v in cfg.items() if v is not None})
    return out


def write_status(**kw):
    kw["updated"] = time.time()
    try:
        with open(STATUS_PATH, "w", encoding="utf-8") as f:
            json.dump(kw, f, ensure_ascii=False)
    except Exception:
        pass


def append_events(events):
    if not events:
        return
    with open(EVENTS_PATH, "a", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")


def drain():
    try:
        with open(CURSOR_PATH, encoding="utf-8") as f:
            cur = json.load(f).get("offset", 0)
    except Exception:
        cur = 0
    if not os.path.exists(EVENTS_PATH):
        print("[]")
        return
    with open(EVENTS_PATH, "rb") as f:
        f.seek(cur)
        data = f.read()
    new_offset = cur + len(data)
    with open(CURSOR_PATH, "w", encoding="utf-8") as f:
        json.dump({"offset": new_offset}, f)
    lines = [ln for ln in data.decode("utf-8", "replace").splitlines() if ln.strip()]
    print(json.dumps([json.loads(x) for x in lines], ensure_ascii=False))


def status():
    try:
        with open(STATUS_PATH, encoding="utf-8") as f:
            print(f.read())
    except Exception:
        print("{}")


def run():
    m.MODE = "fog"
    m.ALLOW_LUA = False
    snap = None
    ticks = 0
    while True:
        cfg = load_cfg()
        try:
            st = m.t_status({})
            units = m.t_units({"limit": 5000})["units"]
            want = set(cfg["events"])
            contacts = []
            if want & {"new_contact", "lost_contact", "threat"}:
                contacts = m.t_contacts({"limit": 400, "types": cfg["types"]})["contacts"]
            cur_c = {c["guid"]: c for c in contacts if c.get("guid")}
            cur_u = {u["guid"]: u for u in units if u.get("guid")}
            events = []
            if snap is not None:
                prev_c, prev_u = snap["contacts"], set(snap["units"])
                new_c = [c for g, c in cur_c.items() if g not in prev_c]
                if "own_loss" in want:
                    for g in prev_u:
                        if g not in cur_u:
                            events.append({"kind": "own_loss", "ts": time.time(),
                                           "name": cur_u.get(g, {}).get("name", g)})
                if "new_contact" in want:
                    for c in new_c[:cfg["max_items"]]:
                        events.append({"kind": "new_contact", "ts": time.time(),
                                       "name": c.get("name"), "type": c.get("type"),
                                       "lat": c.get("lat"), "lon": c.get("lon")})
                if "threat" in want:
                    combat = [u for u in units if u["type"] in ("Aircraft", "Ship")]
                    for c in new_c:
                        best = None
                        for u in combat:
                            if None in (u.get("lat"), u.get("lon"), c.get("lat"), c.get("lon")):
                                continue
                            dy = (c["lat"] - u["lat"]) * 60.0
                            dx = (c["lon"] - u["lon"]) * 60.0 * math.cos(
                                math.radians((c["lat"] + u["lat"]) / 2))
                            d = math.hypot(dx, dy)
                            if best is None or d < best[1]:
                                best = (u, d)
                        if best and best[1] <= float(cfg["threat_nm"]):
                            events.append({"kind": "threat", "ts": time.time(),
                                           "name": c.get("name"), "range_nm": round(best[1], 1),
                                           "nearest_unit": best[0]["name"]})
            append_events(events)
            snap = {"contacts": {g: {"name": c.get("name")} for g, c in cur_c.items()},
                    "units": list(cur_u.keys())}
            ticks += 1
            write_status(state="ok", ticks=ticks, sim=st.get("time"),
                         contacts=len(cur_c), units=len(cur_u),
                         interval_s=cfg["interval_s"], events_file=EVENTS_PATH)
        except Exception as e:
            import traceback
            write_status(state="error", error=str(e)[:300],
                         tb=traceback.format_exc()[-600:], ticks=ticks,
                         interval_s=cfg["interval_s"])
        time.sleep(max(10, int(cfg.get("interval_s", 60))))


if __name__ == "__main__":
    if "--drain" in sys.argv:
        drain()
    elif "--status" in sys.argv:
        status()
    else:
        run()
