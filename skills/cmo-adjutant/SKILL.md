---
name: cmo-adjutant
description: Use when the user wants to observe or command Command - Modern Operations (CMO) through the cmo-bridge plugin or its MCP server — reading battlefield state, issuing unit orders, pausing/resuming, time compression, contact alerts, or the scenario dossier. Covers fog vs god modes, player-command semantics, the patrol daemon, and known pitfalls.
---

# CMO adjutant (Command: Modern Operations bridge)

Drive a running CMO scenario from inside the game process: no screenshots, no image recognition, no UI automation for commands.

Installed as the DSH bundle `@local/cmo-adjutant`: the tools appear natively as `mcp__cmo__<tool>` (e.g. `mcp__cmo__cmo_situation`). Prefer those; the Python commands below are the fallback when the bundle is not loaded.

Location: `C:\Users\Administrator\Documents\deepseek-harness\default-workspace\cmo-bridge`.

## Before acting

1. `Command.exe` must be running with a scenario loaded.
2. The bridge DLL must be injected: `python python\cmo_inject.py inject` (the MCP server auto-injects on first call).
3. Health check: `cmo_status` — if it errors, the game is not running or the DLL is stale; re-inject.
4. Default to **fog mode** (`--mode fog`) when playing; use **god mode** only for adjudication or after-action review.

## Visibility modes

| mode | sees | use |
|---|---|---|
| `fog` | player side units + that side's contacts only | normal play, "I am the adjutant" |
| `god` | every side's units/contacts/scores | referee, scenario design, replay |

In fog mode `cmo_order` refuses enemy units and unknown contacts; `cmo_lua` is disabled unless `--allow-lua`.

## Player-command rule

Never teleport or edit memory. Every command must be something a player can do:

- movement = plotted `course` waypoints (never `latitude/longitude` alone)
- takeoff = `launch: true` (setting altitude alone does **not** launch)
- speed / altitude / throttle / RTB / EMCON / mission = player-settable fields
- attack = `AttackContact` against a contact that is in the player's contact list
- pause / resume = the game's Space hotkey via posted window message
- time compression = `VP_SetTimeCompression` (0=1s,1=2s,2=5s,3=15s,4/5=coarse)

**Measured speed** (this machine): compression 3 ≈ 5×, 4 ≈ 18×, 5 ≈ 60–75× real time. `cmo_time action=probe` measures the current rate and pauses back; `fast_forward` defaults to compression 5. The chosen compression is persisted and survives MCP restarts.

**The human owns the clock.** Do not fast-forward or resume on your own initiative; advance the simulation (`cmo_time fast_forward`, `resume`) only when the user explicitly asks for it. Reading state, by contrast, is always fine.

**Pause before you think.** Planning, analysis, target selection and order writing all happen on a paused clock: the picture you reason about must not move under you, and a running sim burns fuel and changes contacts while you draft. Pause first (`cmo_time action=pause`), plan, issue, verify, then resume only on the user's word.

## Issuing orders (the core workflow)

Everything is **plotted**, never teleported: `cmo_order` builds a course; `latitude/longitude` alone is converted to a one-point course (a legal move order).

### 1. Before ordering anything

1. `cmo_time action=status` — if the sim is running, **pause it** before planning or ordering. Reason on a frozen picture, then resume after verification.
2. `cmo_units` with `types` + `detail: true` — exact names, positions, loadouts.
3. `cmo_arsenal` — confirm the airframes actually carry the weapon you plan to use.
4. `cmo_contacts(detail: true)` — capture target **guids** (attack accepts a guid or an exact contact name).

### 2. `cmo_order` field reference

| field | meaning | notes |
|---|---|---|
| `unit` | exact unit name (or guid) | duplicates exist — verify with `cmo_unit` first |
| `launch` | `true` = take off from base | altitude/speed alone never launches |
| `course` | list of `{lat, lon, alt?, speed?}` | plotted waypoints; give 2-3 points for a sensible departure |
| `altitude` / `speed` / `throttle` | unit settings | altitude in metres |
| `emcon` | `"Radar=Passive"` / `"Radar=Active"` | also `Sonar=`, `OECM=` |
| `rtb` | `true` = return to base | |
| `mission` | mission name | list with `cmo_missions` |
| `attack` | `{contact, qty, mode}` | see §4 |

### 3. Launch template

```json
cmo_order({
  "unit": "22nd Reg #1",
  "launch": true,
  "course": [
    {"lat": 26.2, "lon": 116.4, "alt": 10500, "speed": 420},
    {"lat": 26.6, "lon": 116.8, "alt": 10500, "speed": 420}
  ],
  "altitude": 10500,
  "speed": 420,
  "emcon": "Radar=Passive"
})
```

The write-back includes `set` and `after` (lat/lon/alt/speed/heading) — read it to confirm the order stuck.

### 4. Attack template

```json
cmo_order({
  "unit": "28th Reg #1",
  "attack": { "contact": "<target-guid>", "qty": 2, "mode": 0 }
})
```

- **`mode: 0`** = automatic allocation. Works: the unit fires its own loadout and goes `IsWinchester`.
- **`mode: 1`** = manual allocation. Tested in this build: returns an error; do not use.
- The contact must be in the player side's contact list (fog). Pass the guid from `cmo_contacts(detail: true)`.
- **Range rule:** an attack order only takes effect if the target is reachable. A YJ-91 (110 km) shooter parked 300 nm away gets *no* effect and keeps orbiting. Move it to a launch box first, then attack, then verify.

### 5. Verify every order

| order | what to read back |
|---|---|
| launch | `cmo_unit` → `alt` rising, `state` not `Unassigned` after a few sim seconds |
| course | `cmo_unit` → lat/lon moving along the waypoints |
| attack | `cmo_unit` → `state: EngagedOffensive`, then `IsWinchester` after release |
| rtb | `state: RTB` / `RTB_Manual` |

`cmo_units` compact rows do **not** include `state`. To count states across the fleet, run one Lua loop (284 units ≈ 0.06 s):

```lua
local names = {...}
local out = {}
for i = 1, #names do
  local u = ScenEdit_GetUnit({name = names[i]})
  if u then out[#out+1] = tostring(u.unitstate) end
end
return table.concat(out, "\n")
```

### 6. Gotchas that cost hours

1. **Fuel overrides attack.** A unit with low fuel becomes `HeadingToRefuelPoint` / `RTB` and silently ignores new attack orders. Check `state` after ordering; if it is refuel/RTB, the order did not stick.
2. **Out-of-range = no-op.** Standoff weapons (KD-20, Kh-59MK) fire from 150-800 nm; short-range ones (YJ-91, LS-6, LT-2) must be moved into a launch box before attacking.
3. **Duplicate names.** e.g. `23rd Reg #6` exists as both an H-6M and an HY-6U. `cmo_unit` resolves the first match; verify class/loadout before ordering.
4. **Contact-list truncation.** Name-based attack validation only sees the first ~200 contacts in fog. Pass **guid-shaped** strings — they skip the list check (the guid came from `cmo_contacts` anyway).
5. **Batch loads.** When issuing 60+ orders the game may refuse a few transiently ("unit not visible"). Re-issue the failures once; that fixed 11/68.
6. **Same unit, two orders.** A retry loop can double-fire a unit. Filter with `state != "EngagedOffensive"` before retrying.

### 7. Wave recipes (working packages)

| wave | composition | hold point | notes |
|---|---|---|---|
| AEW | KJ-500 ×2 (of 3; keep 1 for rotation) | 25.9/119.1, 24.3/118.7 | 9000 m, 300 kt, `Radar=Active` |
| ELINT | J-16D ×2 | 25.6/119.3, 24.9/119.1 | 9500 m, 420 kt, `Radar=Passive` |
| Standoff | KD-20 carriers (H-6K + H-6M) | Fujian interior 26.0-27.4N / 116-117.5E | 10500 m, 420 kt, passive |
| SEAD | YJ-91 shooters | must close to launch box first | ARM needs emitting radars |
| Anti-ship | 022 boats + Kh-59MK Su-30 | 022 from 97 nm of target | YJ-83 range |
| Visual | LS-6 / AKD-88 / LT-2 | 5 min behind the cruise wave | needs SEAD first |

### 8. Strike sequencing template

```
pause → order launches → resume → wait for holding (fast_forward, pause at checkpoint)
→ radar silence (AEW + ships EMCON passive)
→ EMP / first salvo (T0) → T0+3 radars on → T0+5 cruise + ASM + ballistic
→ SEAD and Kh-59 follow the cruise wave → visual wave +5 min
```

Checkpoint rules: verify each wave's `state` before the next step; never assume "ordered" means "engaged".

## Tools

| tool | purpose |
|---|---|
| `cmo_scenario` | dossier: title, date/time, duration, objectives, ROE, threat, assets, full briefing |
| `cmo_status` | time, sides, counts, pid; `probe:true` samples twice to report running |
| `cmo_situation` | **global** picture read in full internally, returned as a **delta** (new/changed/gone) unless `full:true`; `reset:true` rebaselines |
| `cmo_units` / `cmo_contacts` | bounded lists (`side`, `near`, `types`, `limit`) — always pass `types` |
| `cmo_targets` | classify contacts (hostile/neutral/unknown) and rank strike priority |
| `cmo_unit` | **single** unit detail (class/loadout/state); use for one unit only |
| `cmo_order` | course, launch, speed, altitude, throttle, RTB, EMCON, mission, attack |
| `cmo_time` | status / set compression / fast_forward N sim minutes / resume / pause |
| `cmo_events` | event log: unread (`drain`) or window `since_minutes` + `kinds` |
| `cmo_alerts` | subscribable delta (own_loss, threat, new_contact, lost_contact, score) |
| `cmo_lua` | escape hatch — disabled in fog mode |

## Reading loadouts

Aircraft loadouts are readable and cheap (~0.2 ms per unit):

- `cmo_unit` returns `loadoutdbid` and `loadout` (e.g. `"KD-20 [CJ-10A], KG-600 DECM Pod"`).
- `cmo_units(detail: true)` adds both fields to every row.
- `cmo_arsenal` aggregates all aircraft by class + loadout with counts — use it to see what is actually armed before planning a strike.

`3` = Reserve (no weapons), `4` = Maintenance. Never assume a platform is armed because of its type.

## Full picture without paying for it twice

`cmo_situation` always reads the complete picture inside the server, then returns only what changed since the previous call: contact counts by type, `new` / `changed` / `gone`, and the nearest threats. The model keeps global awareness while its context stays small.

- First call (or after a scenario change) is a **baseline**; later calls are deltas.
- `full: true` returns the complete contact list when you genuinely need it.
- `reset: true` re-establishes the baseline after loading a new scenario.

## Output budget (context is the scarce resource)

Defaults are deliberately small: `cmo_units` 40 rows, `cmo_contacts` 30 rows, `cmo_targets` 10 rows, and list rows carry only essential fields. Add `detail: true` only when you actually need fuel/weapons/mission/kinematics, and raise `limit` only after a count says you need more. Use `cmo_situation` for the picture instead of dumping lists.

## Contact queries: size the query to the scenario

The cost driver is **expensive per-item fields**, not the item count. `class`/`classification` cost ~50 ms each inside the game UI thread; `name/type/lat/lon/speed/heading` cost ~0.01 ms. 1,700 contacts of cheap fields list in ~0.3 s; 1,700 `class` lookups freeze the game for minutes.

Rule of thumb:

| contacts | what is fine |
|---|---|
| ≤ ~300 | a full cheap-field list (`cmo_contacts(limit=…)`) is fine |
| > ~300 | filter with `types` and/or `near`; use a `since_minutes` window for "what changed" |
| any | **never** read `class`/`classification` in a loop — one item via `cmo_unit`, or let `cmo_targets` classify in Python |

Check the count first with `cmo_status`/`cmo_situation`. Small scenarios do not need any filtering.

When filtering helps:

| Situation | Query |
|---|---|
| air picture | `cmo_contacts(types="Air")` |
| naval picture | `cmo_contacts(types="Surface,Sub")` |
| what changed recently | `cmo_events(since_minutes=5..30, kinds=[...])` |
| near a unit/area | `cmo_units(near={lat,lon,radius_nm})` |
| broad picture first | `cmo_situation` (aggregates + nearest, no full scan) |
| strike ranking | `cmo_targets(types="Air,Surface")` |

Rules that always hold:
- Expensive per-item fields belong to **one** item (`cmo_unit`) or to the MCP-side classifier (`cmo_targets`), never to a bulk loop.
- Prefer a **time window** when the question is "what changed".
- Extraction stays in the game; grouping, classification, distance and ranking stay in the MCP server.

## Standard workflow

1. `cmo_scenario` → confirm objectives, timeline, ROE.
2. `cmo_situation` → force composition and nearest contacts.
3. Plan with `cmo_units` (filter by type/near), issue with `cmo_order` (launch + course), verify with `cmo_unit`.
4. `cmo_time fast_forward` to the next decision point, then re-read `cmo_situation`.
5. Poll `cmo_events`/`cmo_alerts` for changes; don't flood with full lists.

## Pitfalls (learned the hard way)

- **`d.class` / `c.classification` cost ~50 ms each** (DB lookup). An unfiltered scan of 1,736 contacts froze the game for minutes. Bulk paths now use cheap fields only and resolve platform names from the SQLite DB in the MCP server.
- **Don't put expensive fields in a loop**: `class`/`classification` per item is the freeze risk, not the contact count (see Contact queries).
- **Parked aircraft need `launch=true`**; altitude alone does nothing.
- **Don't assign player aircraft to a Strike mission before launch** — the AI may RTB and override your course.
- **Runways are serial**: many aircraft at one base queue as "Waiting for runway".
- **No message-log API**: missile/damage text is not accessible; approximate with `cmo_events` deltas.
- Contact GUIDs can change on re-detection; `lost_contact` ≠ destroyed.
- Keep every Lua loop bounded (time budget + limit) — the script runs on the game UI thread.

## Patrol & reporting

- Daemon: `python cmo_patrol.py` (60 s default), `--status`, `--drain`.
- Config: `python/watch_config.json` (`report_mode`, `interval_s`, `events`, `threat_nm`, `types`, `max_items`).
- Modes: `push` (MCP notification), `interval` (scheduled digest), `ondemand` (`cmo_events` window).

## Files

- `README.md` — architecture, build, tool reference
- `native/src/bridge.c` — injected DLL (Lua state discovery + pipe)
- `python/cmo_mcp.py` — MCP server
- `python/cmo_inject.py` — injector/client
- `python/cmo_patrol.py`, `python/cmo_watch.py` — patrol and one-shot scans
- `setup.ps1` — build + inject + selftest