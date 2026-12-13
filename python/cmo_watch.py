"""CMO watch tick: one-shot delta scan for scheduled polling."""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import cmo_mcp as m

CFG_PATH = os.path.join(HERE, "watch_config.json")
SNAP_PATH = os.path.join(HERE, "watch_snapshot.json")
DEFAULT_CFG = {
    "events": ["own_loss", "threat", "new_contact"],
    "threat_nm": 60,
    "types": "Air,Surface,Sub",
    "max_items": 8,
}


def load_cfg():
    try:
        with open(CFG_PATH, encoding="utf-8") as f:
            cfg = json.load(f)
    except Exception:
        cfg = {}
    out = dict(DEFAULT_CFG)
    out.update({k: v for k, v in cfg.items() if v is not None})
    return out


def load_snap():
    try:
        with open(SNAP_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save_snap(snap):
    with open(SNAP_PATH, "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False)


def main():
    cfg = load_cfg()
    prev = load_snap()
    m.MODE = "fog"
    m.ALLOW_LUA = False
    st = m.t_status({})
    units = m.t_units({"limit": 5000})["units"]
    want = set(cfg["events"])
    contacts = []
    if want & {"new_contact", "lost_contact", "threat"}:
        contacts = m.t_contacts({"limit": 400, "types": cfg["types"]})["contacts"]
    sides = m.t_sides({})
    cur_c = {c["guid"]: c for c in contacts if c.get("guid")}
    cur_u = {u["guid"]: u for u in units if u.get("guid")}
    cur_s = {s["side"]: s.get("score") for s in sides if s.get("score") is not None}
    now = st.get("time")
    snap = {"ts": now,
            "contacts": {g: {"name": c.get("name"), "type": c.get("type"),
                             "lat": c.get("lat"), "lon": c.get("lon")}
                         for g, c in cur_c.items()},
            "units": sorted(cur_u.keys()), "scores": cur_s}
    if prev is None:
        save_snap(snap)
        print(json.dumps({"baseline": True, "contacts": len(cur_c),
                          "own_units": len(cur_u), "config": cfg}, ensure_ascii=False))
        return
    prev_c = prev.get("contacts", {})
    prev_u = set(prev.get("units", []))
    prev_s = prev.get("scores", {})
    out = {"time": now, "since": prev.get("ts")}
    new_c = [c for g, c in cur_c.items() if g not in prev_c]
    if "own_loss" in want:
        lost = [g for g in prev_u if g not in cur_u]
        if lost:
            out["own_lost"] = [cur_u.get(g, {}).get("name", g) for g in lost][:cfg["max_items"]]
    if "new_contact" in want and new_c:
        out["new_contacts"] = [{"name": c.get("name"), "type": c.get("type"),
                                "lat": c.get("lat"), "lon": c.get("lon")}
                               for c in new_c[:cfg["max_items"]]]
        out["new_contact_count"] = len(new_c)
    if "lost_contact" in want:
        lost_c = [prev_c[g] for g in prev_c if g not in cur_c]
        if lost_c:
            out["lost_contacts"] = lost_c[:cfg["max_items"]]
    if "threat" in want:
        combat = [u for u in units if u["type"] in ("Aircraft", "Ship")]
        warns = []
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
            if best and best[1] <= float(cfg["threat_nm"]):
                warns.append({"contact": c.get("name"), "type": c.get("type"),
                              "range_nm": round(best[1], 1), "nearest_unit": best[0]["name"]})
        if warns:
            out["threat_warnings"] = warns[:cfg["max_items"]]
    if "score" in want:
        delta = {s: {"from": prev_s.get(s), "to": cur_s[s]}
                 for s in cur_s if prev_s.get(s) != cur_s[s]}
        if delta:
            out["score_delta"] = delta
    save_snap(snap)
    out["changed"] = any(k in out for k in ("own_lost", "new_contacts", "lost_contacts",
                                            "threat_warnings", "score_delta"))
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
