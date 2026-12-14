---
name: cmo-tactics
description: Use with the cmo-adjutant bridge skill when planning or running a Command: Modern Operations strike campaign — reconnaissance, radar/EMCON discipline, synchronized salvos, role-based SEAD/CAP/escort/strike packages, an optional EMP/nuclear branch (only when ROE explicitly authorises it), loss control and after-action checks. Generic tactical playbook only; no scenario-specific data.
---

# CMO strike tactics (generic playbook)

Companion to `cmo-adjutant` (tool and API reference). This file is about **choices and sequencing**,
not tool syntax. Keep it scenario-neutral: no unit names, coordinates, target lists or timetables.

## 1. The shape of a large strike campaign

1. **ISR first.** Put AEW and ELINT up while the clock is paused or immediately after the user authorises time.
   - ELINT aircraft = passive ESM, on a **Support** mission (see §2).
   - AEW = active radar, orbit behind your own SAM cover; it builds the air picture.
   - Give shooters that must wait (cruise-missile carriers, long-range bombers) an inland holding mission.
2. **Read the picture, then decide.** Wait until the ISR is on station and has produced contacts.
   - Re-fetch contacts with GUIDs; classifications and GUIDs can change.
   - If the ROE says all unknown contacts are enemy, mark every contact hostile (`cmo_mark_hostile`).
3. **Set the electronic environment for what you are about to do.** If an EMP/nuclear release is authorised (optional branch, §5), all friendly radars must go silent before the burst. Otherwise tune EMCON for detection/stealth as the plan requires — do not reflexively switch everything off, since radar silence also blinds your own SAMs and AEW.
4. **Prepare role missions under a common T0.** Create SEAD, CAP, cruise-missile strike, missile/rocket fire, anti-ship and visual-strike missions — all inactive — during the paused planning time. The optional EMP branch (only if ROE permits) is described in §5.
5. **T0 — activate the whole salvo at once.** If there is an authorised EMP, its burst is the first step; after that restore radar and activate the conventional missions. Without EMP, T0 is directly the conventional salvo. Activating the role missions in one burst is the closest thing to a synchronised attack; impacts will still be staggered.
6. **Watch the wave, then stop it.** BDA every few minutes (score, remaining [TARGET], own losses, airborne count).
   When `targetcount` is flat for several minutes and the airborne count has fallen with most aircraft RTB/landed,
   **deactivate every active mission** and write the settlement. Do not leave a depleted AI force feeding itself
   into the enemy.

## 2. Put each loadout on the right mission

| role | loadout signal | mission type | notes |
|---|---|---|---|
| AEW | AEW radar loadout | patrol AAW / support | active radar, stay behind own SAM cover |
| ELINT / ESM | ECM / ESM pod, no AAM | **support** with a zone | **never AAW patrol**: even an unarmed ECW jet goes Full/Flank chasing an air contact 200 km away |
| SEAD | anti-radiation missile (ARM) | strike (land) on radar/SAM contacts, or SEAD patrol | ARM needs the emitter; the strike list should be the radars + SAM sites |
| stand-off strike | long-range cruise missile / stand-off missile (Kh-59 etc.) | strike (land) | targets: command posts, SAM/radar sites, high-value fixed targets |
| escort / CAP | air-to-air missiles (PL-15 / PL-12 / etc.) | patrol AAW zones across the line | set `onstation` to the number you want committed; do NOT leave it at 1 |
| visual / penetration | guided bombs, LGB, glide bombs, ARM leftovers | strike (land) | costly without air superiority; protect them with CAP/SEAD |
| area-bombing / runways | dumb bombs on bombers | strike (land) on runway access points / hangars | high-attrition; deactivate after their run |
| anti-ship | anti-ship missiles (YJ-83 etc.) | strike sea | fast missile boats fire everything at once, then are very fragile |
| missile/rocket | SSM battalions, MLRS, artillery | strike (land) | choose fixed [TARGET]s or mobile SAM contacts; they fire almost immediately after activation |
| tanker | tanker loadout | support | launch before a long CAP/loiter; otherwise aircraft go `HeadingToRefuelPoint` / RTB |

Rule: verify what is actually armed with `cmo_arsenal` / loadout fields before assigning. Reserve and Maintenance
loadouts are not combat power.

## 3. EMCON and contact posture (the two silent gates)

- **The game shoots at contact posture, not the MCP heuristic `assessment`.** Unknown contacts will not be engaged.
  When ROE allows, call `cmo_mark_hostile` for all player-side contacts. Repeat it after new contacts appear.
- **EMP radar silence (only for an authorised EMP):** before the burst use `cmo_emcon` at **Side** scope `Radar=Passive`; also set the AD/EW mission passive and individually re-set any unit whose unit-level EMCON was explicitly set to Active (unit level overrides the side). After the burst reverse all three in the same way (`Radar=Active`). Without an EMP this sequence is not needed.
- Active radar brings many new contacts. Give the engine a minute, then call `cmo_mark_hostile` again.
- AEW radar is valuable; do not leave every aircraft emitting before you need it. Passive shooters stay hard to see.
- Guard the order: mark contacts hostile **before** you expect SAM/CAP to fire, not after.

## 4. Timing: what “synchronised” really means

- One T0 with all missions activated together is not time-on-target. Ballistic missiles and MLRS launch nearly
  at once; aircraft launches are serial (runways) and stretch over 10+ minutes; CAP arrives even later.
  Accept staggering, or pre-activate CAP/SEAD a little earlier and let the strike missions follow.
- **Activate, then read state repeatedly.** At +1 min only a fraction of a strike mission's aircraft are airborne;
  counts keep rising for 10+ minutes. Assignment ≠ airborne ≠ engaged.
- `onstation` is what keeps a large CAP on the ground: set it to the number of fighters you want committed
  **before** activating. Changing options mid-flight does not immediately launch the remainder.
- Long holding loiters burn fuel: aircraft airborne for a long time go `HeadingToRefuelPoint`, `Refuelling`,
  `IsBingo`, then `RTB`. Stage just in time, or provide tanker support.
- `fast_forward` overshoots by a couple of sim minutes (status probe); always re-read the actual time.

## 5. Target selection and the optional EMP branch

### Target selection (conventional)

- Prioritise by effect: air-defence radars / SAM sites first (SEAD), then C2 / underground command centres and
  political sites, then airfields and aircraft, then ships. [TARGET] contacts are a good starting list but the
  rest of the contacts (mobile SAM, etc.) can be just as important.
- Mobile SAM contacts (type Mobile Unit) appear once your radar is active: include them in SEAD target lists.
- **Underground command centres need many hits** and can be ‘fully repaired’. Do not claim a kill until its
  contact disappears from the list. They may be the last targets left standing.
- Target lists shared by several missions are fine. When a contact dies the game prunes it from every
  mission's list; a falling `targetcount` is not proof that a specific mission killed it.
- Re-fetch contacts before assigning; GUIDs can change as classifications change.

### Optional branch: EMP / nuclear release — only if the scenario ROE authorises it

**Most scenarios do not involve EMP or nuclear weapons. Read the briefing and ROE first; check the inventory.**
If nuclear use is not explicitly allowed (or tasked), skip this branch completely and go to the conventional T0 salvo.

- EMP/airburst is an **air-defence decapitation** tool: put it in proximity to a radar/SAM cluster.
  With two weapons, choose two separated clusters rather than both in one place.
- EMP also kills parked aircraft near the burst; re-read the contact list rather than guessing damage.
- Fire it from an inactive strike mission assigned to the launcher(s) + target contact(s); activate it at the chosen
  moment. `EngagedOffensive` persists through the whole flight — do not assume the flight time; wait with time
  control and read state/contacts.
- While waiting: keep all friendly radars silent (§3). After the burst restore radar and fire at what remains:
  [TARGET] SAM/radar first, then C2, political sites and airfields, following with conventional SEAD and strikes.
- The best target is a critical air-defence node (radar/SAM cluster), not the most conspicuous building.

## 6. Loss control — what cost us aircraft

- SEAD and CAP must be in place to protect strike aircraft; unscreened visual-bomber waves lost a large fraction
  of their aircraft. Losing the fighter screen turns a strike into a one-way trip.
- Large-area bombing missions keep consuming aircraft if they remain active after their useful run. Deactivate.
- Missile boats are one-shot weapons: fire the whole battery the first time, then expect to lose them (or pull
  them back if a withdraw order is available).
- Long-held aircraft are fuel-limited more often than the enemy kills them. Think about tankers or delay launch.
- `score` is net of losses; it can go down even when you are winning. Report score together with remaining
  targets, own losses and aircraft count.
- Do not chase unknown air contacts with ELINT/ECM aircraft. Put them on a Support mission.

## 7. Settlement checklist (end of a wave)

1. Confirm clock paused; deactivate every remaining active mission (`cmo_mission action=deactivate`).
2. Record `cmo_sides().score`; list remaining `[TARGET]` contacts by name; count own aircraft alive / airborne
   (use `cmo_units({types:"Aircraft"})`, not `cmo_sides().units`), ships, and remaining enemy contacts by type.
3. List own losses from the log/units diff; list enemy losses from the log (aircraft, radars/SAM, ships).
4. Flag unmet requirements (e.g. aircraft-kill quota, ships at sea, remaining underground targets).
5. Report the next options, not just the score: what remains, what is left to finish it, what would resume the clock.

## 8. Anti-patterns (learned the hard way)

- Unknown contacts + live units → **nothing fires**. Mark posture first (when ROE says all enemy).
- ELINT jet on AAW patrol → it abandons the orbit and chases an air contact at full throttle.
- Single-aircraft AAW patrol not launching → set `useflightsize:false` via `action=set` after create.
- `onstation:1` on a 26–42 fighter CAP → most of them stay on the ground.
- Assign 30 aircraft to a new strike mission and assume they are airborne next minute → they are not.
- Leaving missions active after the wave → the AI keeps sending the survivors to be attrited.
- Treating `weapons:None` on an SSM facility as “no ammo” → these units stay `EngagedOffensive` even after firing.
- Forgetting the unit-level EMCON override → your own radar stays active when you intended a radar-silent EMP (unit level overrides Side/Mission for any deliberate EMCON change).
- Flying into the enemy SAM umbrella with unescorted bombers; CAP/SEAD first.

See `../cmo-adjutant/SKILL.md` for exact tool signatures, mission-option fields, crash recovery and statistics definitions.
