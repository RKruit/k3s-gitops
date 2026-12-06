#!/usr/bin/env python3
"""Zendure-follow: price-driven home-battery controller (SolarFlow 2400 AC+, sv01).

Strategy (Robert, 31-10-2026): NO dependence on solar; arbitrage on NextEnergy
all-in hourly prices; salderingsregeling still applies. Charge from the grid in
the cheapest hours, discharge to the house (zero export) in the most expensive
hours, idle in between so energy is preserved for the peaks. PV-surplus charging is ON again since 09-11-2026 (Robert: "laad wel op bij zon
overschot" — off 06→09-11 per "stop met opladen van overschot"); SURPLUS_TARGET
100% stands ("zon mag tot 100%"), price-based grid charging unchanged.

Price source: NextEnergy app-API (personal contract; today, yesterday and —
once published, ±16:00 — tomorrow in one login; recipe from
zendure_schedule_report.py). Tomorrow's all-in prices are cached to
prices-tomorrow.json for the Grafana "morgen" bars panel. DP labels lead the clock by one
hour -- DP[label] holds the price of CLOCK hour label+1 -- confirmed against
Robert's billing page 03-11-2026 (mon 06-07 = DP[5] 0,42, 14-15 = DP[13] 0,37).
So clock hour 0 = yesterday's DP[23] and clock hour h = DP[h-1]. Fallback: the
public widget (same DP shift applied; its clock hour 0 stays unknown -> idle).
Thresholds (gated on a minimum spread; flat days idle):
  discharge >= DISCHARGE_PCT quantile of the day prices. CHARGE = RANK
  selection (Robert 15-11-2026 "2400 W en pak de laagste prijs bij het
  laden"): charge in the k CHEAPEST remaining clock hours that still reach
  CHARGE_TARGET from the live SoC (k from PACK_KWH/CHARGE_EFF; ties
  chronological); the displayed charge threshold is that k-th cheapest
  price (tomorrow 16-11: 0.26), not the P30 band.

Control laws (verified 31-10-2026):
  price=charge  (SOC < CHARGE_TARGET)  -> 0 / IN_CAP (grid charge, full speed)
  price=discharge (SOC > device floor) -> zero-export following: outputLimit =
      measured feed + GAIN*(import - MARGIN), hold band 0..HOLD_HI, export past
      -EXPORT_NUDGE shaves 15 W; charge-on-surplus ON again sinds 09-11-2026
  price=idle / flat / no prices        -> 0/0 (+ surplus gate may charge)
Failsafe: P1 unreadable > FAIL_GRACE s -> 0/0; SIGTERM -> 0/0; caps at the
device max 2400 W (Robert 15-11-2026, chargeMaxLimit/inverseMaxPower in het
rapport; was 800 W conservative); SOC limits stay device-managed. With
saldering, exporting never beats avoided import, so the controller never
pushes power outward.
Status on http://192.168.1.10:8891/status.json
"""
import datetime
import http.cookiejar
import json
import math
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# --- tuning -----------------------------------------------------------------
P1_URL = "http://192.168.68.221/api/v1/data"  # .221 sinds 08-11-2026 (P1 verhuisd na Deco-uitval; .173 was het oude adres)
BAT_URL = "http://192.168.68.229"  # .229 sinds 08-11-2026 (DHCP-na-Deco-uitval; .227 was de boot-IP; reserveer addresses in de Deco!)
SN = "HEC4NLNBP107471"
WIDGET_URL = "https://mijn.nextenergy.nl/Website_CW/MarketPrices"
APP_AUTH_FILE = "/srv/sv01-secrets/nextenergy.env"
APP_CFG_FILE = os.path.expanduser("~/.hermes/zendure/nextenergy_app.json")
MARGIN = 20        # W: keep this much always importing while discharging
HOLD_HI = 40       # W: import band 0..HOLD_HI -> hold (no writes) in discharge regime
CHARGE_AT = -40    # W: legacy threshold (kept for reference)
# Surplus-charge gate (anti-chatter): steer on the ~3-min ROLLING MEAN, so a
# duty-cycling load (flapping surplus ~+40/-1200 W every ~30-60 s, measured
# 13:50) never touches the relays: one engage, one steady limit, smooth P1.
SURPLUS_ENTER = -150     # W rolling-mean required to start charging
SURPLUS_RELEASE = -10    # W rolling-mean where charging stops again
SURPLUS_WINDOW = 180     # s rolling window (mean over it drives enter/release/target)
SURPLUS_TARGET = 100     # %: surplus charging may fill up to this SoC (Robert 02-11-2026: zon mag tot 100% laden)
SURPLUS_CHARGE_ENABLED = True  # her-aan 09-11-2026 (Robert: 'Laad wel op bij zon overschot'); uit 06→09-11-2026 (bevel 06-11)
EXPORT_NUDGE = 10  # W: export beyond this inside the hold band -> shave 15 W off
OUT_CAP = 2400     # W: max discharge — device-max (`inverseMaxPower` in het rapport is 2400; Robert 15-11-2026: '2400 W per uur op én af, in 2 uur weer vol'); was 800 (bewust conservatief tot Robert anders vroeg)
IN_CAP = 2400      # W: max charge — device-max (`chargeMaxLimit` = 2400 in het rapport; Robert 15-11-2026); 10→90% SoC ≈ 4,2 kWh ≈ 1,9-2,2 h bij 2,4 kW
AC_MODE = {"charge": 1, "discharge": 2}   # zenSDK direction flag; verified vs reference
REST_AFTER = 120   # s of both-zero before handing smartMode back (device low-power)
GAIN = 0.5         # fraction of grid error applied per step (stable: 0<GAIN<1)
WRITE_MIN = 5      # W: skip writes while |target - last_written| <= this
WRITE_GAP = 1.5    # s: minimum time between writes
LOOP = 1.0         # s: P1 poll interval
FAIL_GRACE = 10.0  # s without a valid P1 read -> steer to 0/0
DRIFT_REASSERT_GAP = 20    # s minimum between drift-reassert writes
DRIFT_STICK_CLEAR = 300    # s the reasserted limit must hold to clear the burst counter
DRIFT_BURST_LIMIT = 3      # consecutive quick re-drifts -> pause + alarm (foreign writer)
DRIFT_TOL = 25             # W: report-vs-written deviation that counts as real drift (v1 false positives were a 10-50 W report lag behind write churn)
DRIFT_WRITE_AGE = 15       # s: trust a deviation only this long after the last law write (device applies a limit within ~1-2 s)
FOREIGN_ERR = "foreign writer: limit keeps being reverted"  # -> Kuma #20 DOWN
STATUS_PORT = 8891
CHARGE_PCT = 0.30  # charge while today's price is below this quantile
DISCHARGE_PCT = 0.70
MIN_SPREAD = 0.03  # EUR/kWh: below this spread the whole day idles (not worth cycling)
CHARGE_TARGET = 90  # %: stop grid-charging at this SOC (Robert 11-11-2026 'Laad max 90%' — terugroepen van de tijdelijke 100%; het terugkerende patroon: bij grote spreiding tijdelijk 100, daarna terug naar 90)
# Rang-keuze voor het laden (Robert 15-11-2026: '2400 W op én af — pak de
# laagste prijs bij het laden'): in plaats van álle ≤P30-uren chronologisch
# vol te vullen, laden in de k GOEDKOOPSTE resterende uren die het doel nog
# halen; k = benodigde groothanden uit de LIVE SoC. De cut in status/Grafana
# is de prijs van het k-ste goedkoopste resterende uur (morgen 16-11: 0,26).
PACK_KWH = 5.46     # kWh pack-intern; gebootstrapd uit de AC-boeken+SoC (battery_score.py, 15-11-2026)
CHARGE_EFF = 0.92   # AC-in -> pack (klassewaarde, mee gemeten in de boeken)
FLOOR_ASSUMED = 10  # %: de device-vloer waarmee de rang-plan rekent (app-minSoc = 10)
# One-day doel/vloer-overrides (Robert 02-12-2026, do 3-12 extreem dure dag:
# 'laad morgen 100% en ontlaadt morgen tot 0%'). Datum-gestuurd -> vervalt
# vanzelf na die dag (patroon CHARGE_THR_STEPS). 'Ontladen tot 0%' kan niet:
# de zenSDK-minSoc-vloer is 50-1000 tienden en 0 wordt stil geweigerd -> 5%
# is de echte bodem ('leeg'). De controller houdt minSoc zolang de datum
# matcht zelf op die waarde, want app/HEMS zette hem 2x (09-11, 11-11) stil
# terug naar 10% (ensure_floor in main_loop).
CHARGE_TARGET_STEPS = (("2026-12-03", 100), ("2026-12-04", 100))
FLOOR_STEPS = (("2026-12-03", 5), ("2026-12-04", 5))
FLOOR_REASSERT_GAP = 300  # s tussen vloer-herbevestigingen


def _dated_pct(now_dt, steps, default):
    """Laatste match op datum wint (zelfde semantiek als CHARGE_THR_STEPS)."""
    val = default
    day = now_dt.strftime("%Y-%m-%d")
    for ds, v in steps:
        if ds == day:
            val = v
    return val


def charge_target_pct(now_dt=None):
    return _dated_pct(now_dt or datetime.datetime.now().astimezone(),
                      CHARGE_TARGET_STEPS, CHARGE_TARGET)


def floor_pct_plan(now_dt=None):
    """Vloer waarmee de rang-plan rekent (device-minSoc kan lager staan)."""
    return _dated_pct(now_dt or datetime.datetime.now().astimezone(),
                      FLOOR_STEPS, FLOOR_ASSUMED)
# Rang-keuze ONTLADEN (Robert 01-12-2026: 'volgens mij is die te vroeg begonnen'
# — 01-12 stookte de accu 1,63 kWh weg in 08-09u op 0,39/0,40 en stond om 16:14
# leeg terwijl 17:00 (0,44, de piek) nog moest komen). Spiegel van de laad-rang:
# van de uren die de ontlaaddrempel (P70) halen vuren alleen de k DUURSTE, met
# k = het aantal uren dat nodig is om van de LIVE SoC tot de vloer te komen.
# De drempel blijft de harde vloer (nooit ontladen onder P70); de rang verdeelt
# alleen de beschikbare energie binnen dat venster, duurste uur eerst.
# DISC_HOURLY_KWH = gemeten AC-levering per ontlaaduur bij normale huislast
# (26/27/29/30-11: 3,8-4,3 kWh over 4 uren ≈ 1,0-1,1 kWh/u; de volger is
# huislast-volgend, dus dit is een schatting — k herrekent elke loop met de
# live SoC, dus een verkeerde schatting corrigeert zichzelf binnen de dag).
DISCHARGE_EFF = 0.92      # pack -> AC-uit (klassewaarde, zelfde als laden)
DISC_HOURLY_KWH = 1.1     # kWh AC per ontlaaduur bij ~1,1 kW huislast
# One-day override pattern (DISCHARGE_FULL_* / DISCHARGE_NOT_BEFORE_*): zie
# skill zendure-solarflow. De 09-11-2026 full-cap override ('ontlaad naar 0%')
# werd diezelfde avond opgeheven op Roberts instructie 'accu niet maximaal
# ontladen, alleen wat nodig is' — constants + compute_target-gate verwijderd;
# de normale zero-export-volger is weer de baas.
# One-day tweak (Robert 31-10): today only discharge from 16:00 on — the 15h
# hour is 1 ct/kWh cheaper than 16h+, so holding the energy one more hour pays.
# Reverts automatically tomorrow (remove these two lines to make it permanent).
DISCHARGE_NOT_BEFORE_DATE = "2026-10-31"
DISCHARGE_NOT_BEFORE_HOUR = 16
# One-day threshold overrides (Robert 11-11-2026): (datum, van_uur, drempel),
# laatste match wint; vervallen automatisch met de datum. Fases vandaag:
# tot 19:00 drempel 0,59 (uur 20 valt dan uit), vanaf 19:00 0,48 — Robert:
# 'accu leegmaken' → venstert door in de goedkopere avonduren (20: 0,56,
# 21: 0,49) tot de device-vloer; uur 22 (0,44) valt buiten, 23 laadt.
DISCHARGE_THR_STEPS = (
    ("2026-11-11", 0, 0.59),
    ("2026-11-11", 19, 0.48),
    # Robert 18-11-2026 (correctie 15:40): ONTLAADDREMPEL ALLEEN VANDAAG naar
    # 0,37 (was P70 0,34) — avond 16-20 (0,37-0,40) vuren, de 0,34-0,36-tail
    # (15/21/22/23) idlem. Donderdag 19-11 gewoon P70 0,41 ('morgen zoals het
    # was'). Voor de flat-gate: 0,37 - P30(0,27) = 0,10 — geen opener nodig.
    ("2026-11-18", 0, 0.37),
    # Robert 25-11-2026 (14:50): ONTLAADDREMPEL NU naar 0,47 — de accu (SoC 69%)
    # spaart zich voor de avondpiek: vandaag 15:00 (0,47), 16:00 (0,50),
    # 17:00/18:00 (0,49) vuren; het 0,42-uur van nu en 19:00-21:00
    # (0,39-0,42) blijven idle. Alleen vandaag; morgen weer P70.
    # Flat-gate: 0,47 - P30(0,35) = 0,12 → geen opener nodig.
    ("2026-11-25", 0, 0.47),
    # Robert 25-11-2026 (16:48): morgen (do 26-11) ontlaadrempel 0,58 i.p.v.
    # P70 0,53 — alleen 16:00 (0,58), 17:00 en 18:00 (0,59) vuren; 08-10
    # (0,53), 13:00 (0,53) en 15:00 (0,57) blijven idle. Vervalt na 26-11.
    # Flat-gate: 0,58 - c_thr 0,36 = 0,22 -> geen opener nodig.
    ("2026-11-26", 0, 0.58),
    # Robert 28-11-2026 (19:30): morgen (zo 29-11) ontlaadrempel 0,42 — alleen
    # 17:00/20:00 (0,42) en 18:00/19:00 (0,43) vuren; 15:00 (0,38), 16:00 en
    # 21:00 (0,40), 22:00 (0,39) blijven idle. Vervalt na 29-11.
    # Flat-gate: 0,42 - c_thr 0,32 = 0,10 -> geen opener nodig.
    ("2026-11-29", 0, 0.42),
    # Robert 04-12-2026 (17:15): 'maak de accu maar op. verlaag de ontlaaddrempel'
    # — extreem dure avond (15u 0,96 · 16u 0,99 · 17u 0,94 · 18u 0,92 · 19u 0,84 ·
    # 20u 0,66 · 21u 0,54 · 22u 0,50). Drempel naar 0,50 zodat de ontlaad-rang de
    # hele avond doorloopt tot de vloer in plaats van te stoppen na 18:00 (P70
    # 0,87). Elk uur >= 0,50 dekt de herlaadprijs van morgennacht (0,40-0,43;
    # break-even 0,84 × P_verkoop = P_inkoop -> 0,48-0,51). Vervalt na 04-12.
    ("2026-12-04", 0, 0.50),
)
# One-day CHARGE-threshold override (Robert 11-11-2026 ~22:00 'de laadrempel
# staat wat hoog voor de rest van de dag; kijk ook naar morgen'): vanavond
# niet bijladen om 23:00 (0,39) — morgen 12-11 is goedkoper (nacht 0,35-0,39,
# midag 13-15u 0,33-0,34), de normale P30-wet pakt die vensters zelf vanaf
# 00:00. Spiegel van DISCHARGE_THR_STEPS; vervalt automatisch met de datum.
CHARGE_THR_STEPS = (
    ("2026-11-11", 22, 0.38),
    # Robert 04-12-2026: gate-opener (4-tupel, cap't niet) bij de 0,50-
    # ontlaaddrempel van vandaag — zonder opener is d_thr 0,50 - c_thr 0,48 =
    # 0,02 < MIN_SPREAD en zet de flat-day-gate de HELE dag op idle.
    ("2026-12-04", 0, 0.46, "gate"),
)
# Eenmalige laadvensters (Robert 29-11-2026): (datum, ((van_uur, tot_uur, watt), ...)).
# Binnen zo'n venster laadt de wet geforceerd met dat vermogen (trap-laden in
# plaats van één vol uur), ongeacht de rang-keuze; buiten de vensters geldt de
# normale wet. 30-11: 02-06 op 1200 W (uitsmeren over de vier goedkope uren,
# 4 x ~20 ppt = 80 ppt van 10 naar 90%) en 23-24 weer vol 2400 W.
CHARGE_WINDOWS = (
    ("2026-11-30", ((2, 6, 1200.0), (23, 24, 2400.0))),
    # Robert 06-12-2026 ('wordt de accu niet geladen voor morgenochtend?'):
    # de rang-keuze koos voor ma 7-12 de twee goedkoopste RESTERENDE uren van
    # de dag (22:00 0,37 / 23:00 0,34) en dus geen ochtendlading — maar die
    # uren komen ná de dure ochtendpiek (08:00 0,92 / 09:00 0,83). Met een
    # bijna lege accu zou de piek onbediend blijven. Daarom 03-06 geforceerd
    # laden op 0,40-0,41; de controller stopt zelf op het 90%-doel.
    ("2026-12-07", ((3, 6, 2400.0),)),
)
PRICE_STALE = 5400 # s: prices older than this -> treat as unknown (idle, safe)
STATUS_DIR = "/var/lib/zendure-follow"

BAR_RE = re.compile(r'aria-label="(\d+), (\d+(?:\.\d+)?)(?:,\d+)?\. (?:Stroom|Electricity)\.')

state = {
    "mode": "observe" if "--observe" in sys.argv else "control",
    "started": time.time(),
    "last_p1": None,
    "p1_age_s": None,
    "soc": None,
    "floor_since": None,
    "regime": None,
    "target": {"outputLimit": None, "inputLimit": None},
    "last_written": {"outputLimit": None, "inputLimit": None},
    "writes": 0,
    "last_write_at": None,
    "last_error": "",
    "direction": None,
    "price_source": "-",
    "rested": False,
    "rest_since": None,
    "pending_write": None,
    "retries": 0,
    "p1_hist": [],
    "surplus_gate": False,
    "price_regime": "no_prices",
    "price_now": None,
    "price_charge_thr": None,
    "price_k": None,
    "price_discharge_thr": None,
    "price_k_discharge": None,
    "price_discharge_cut": None,
    "prices_today": {},
    "prices_fetched_at": None,
}


def _get(url, timeout=4):
    req = urllib.request.Request(url, headers={"User-Agent": "sv01-zendure-follow"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def read_p1():
    d = _get(P1_URL)
    v = d.get("active_power_w")
    if not isinstance(v, (int, float)):
        raise ValueError(f"active_power_w missing: {d!r}")
    return float(v)


def read_bat():
    return _get(f"{BAT_URL}/properties/report")["properties"]


def write(out, in_):
    """Write limits following the reference-integration pattern.

    Direction change  -> ONE post: {smartMode:1, other_limit:0, acMode:X, limit:W}
    Same-direction    -> just the limit key (smartMode already holds 1)
    Idle both-zero    -> after REST_AFTER s of stillness hand smartMode back
                         (0) once, so the device can drop to low-power standby.
    """
    now = time.time()
    if out > 0:
        want = "discharge"
    elif in_ > 0:
        want = "charge"
    else:
        want = None

    idle_still = out == 0 and in_ == 0
    if not idle_still and want not in AC_MODE:
        return {}
    if idle_still and state["rested"]:
        state["last_written"] = {"outputLimit": 0, "inputLimit": 0}
        return {}  # already handed back; nothing to send
    if idle_still:
        if state["rest_since"] is None:
            state["rest_since"] = now
        if now - state["rest_since"] < REST_AFTER:
            props = {"outputLimit": 0, "inputLimit": 0}
        else:
            props = {"outputLimit": 0, "inputLimit": 0, "smartMode": 0}
            state["rested"] = True
            state["direction"] = None
    elif state["rested"] or want != state["direction"]:
        other = {"charge": "outputLimit", "discharge": "inputLimit"}[want]
        target = {"charge": "inputLimit", "discharge": "outputLimit"}[want]
        props = {"smartMode": 1, other: 0, "acMode": AC_MODE[want], target: (in_ if want == "charge" else out)}
        state["rested"] = False
        state["rest_since"] = None
        state["direction"] = want
    else:
        target = "inputLimit" if want == "charge" else "outputLimit"
        props = {target: (in_ if want == "charge" else out)}

    body = json.dumps({"sn": SN, "properties": props}).encode()
    req = urllib.request.Request(
        f"{BAT_URL}/properties/write", data=body,
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=4) as r:
        resp = r.read(200).decode("utf-8", "replace")
    state["writes"] += 1
    state["last_write_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    state["last_written"] = {"outputLimit": out, "inputLimit": in_}
    state["pending_write"] = {"props": props, "at": now, "tries": 0}
    print(f"WRITE {props} -> {resp}", flush=True)
    return resp


def verify_or_retry(props_report):
    """Re-send the last write when the device did not take/engage it.

    The 2400 AC+ sometimes needs the direction write repeated before the
    power actually flows (measured 31-10-2026). Verified = properties match
    AND, for an engaged direction, the power flow shows up in the report.
    """
    p = state.get("pending_write")
    if not p:
        return
    age = time.time() - p["at"]
    if age < 4 or p["tries"] >= 3:
        if age > 12:
            state["pending_write"] = None  # give up quietly; next law change rewrites
        return
    props = p["props"]
    r = props_report
    landed = True
    if props.get("acMode") is not None and r.get("acMode") != props["acMode"]:
        landed = False
    for key in ("inputLimit", "outputLimit"):
        if key in props and r.get(key) != props[key]:
            landed = False
    flow_ok = True
    if props.get("acMode") == AC_MODE["charge"] and props.get("inputLimit"):
        # 2400 AC+ quirk: the direction write sometimes needs a repeat before
        # the charge actually draws power. Verified by seeing the flow.
        flow_ok = (r.get("gridInputPower") or 0) > 0.5 * props["inputLimit"]
    if landed and flow_ok:
        state["pending_write"] = None
        state["retries"] = 0
        if str(state["last_error"]).startswith("retry write:"):
            state["last_error"] = ""  # write verified again
        return
    try:
        body = json.dumps({"sn": SN, "properties": props}).encode()
        req = urllib.request.Request(
            f"{BAT_URL}/properties/write", data=body,
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=4) as r:
            resp = r.read(200).decode("utf-8", "replace")
        p["tries"] += 1
        state["retries"] = p["tries"]
        p["at"] = time.time()
        state["writes"] += 1
        print(f"RETRY({p['tries']}) {props} -> {resp}", flush=True)
    except Exception as e:
        state["last_error"] = f"retry write: {e}"


# --- drift self-heal --------------------------------------------------------
# Silent device-/cloud-side rewrites of the engaged limit (seen 12-11-2026:
# charge @800 written 12:00:01, flow verified bevestigd ~12:00:15, later
# inputLimit=0 in the report while the write counter never moved — same
# family as the 2x minSoc auto-revert). The law only rewrites on a target
# CHANGE, so a drifted limit would stay broken all day; drift_check re-sends
# our own intended limit when the report deviates. A reverter that keeps it
# up ~every 15-20 s (plan mode) trips the burst counter: pause + alarm.
def drift_check(observe, props):
    """Re-assert the engaged limit when the device report silently disagrees.

    v2 (16-11-2026): v1 compared the report with the last write within 2
    samples and fired on the follower's own write churn — during active
    zero-export steering the report trails the written limit by 10-50 W, so
    one evening of control produced 188 FOREIGN lines and Kuma #20 DOWN-
    cycles. A deviation now only counts when it exceeds DRIFT_TOL, the law
    has written NOTHING since the first flagged sample (the original
    foreign-writer distinction) and the last write is older than
    DRIFT_WRITE_AGE. The charge case that worked stays intact (12-11:
    charge@800 silently reverted to 0 while the write counter never moved).
    """
    if observe:
        return
    st = state.setdefault("drift", {"seen": 0, "last_at": 0.0, "bursts": 0,
                                    "reasserts": 0, "writes0": None})
    lw = state["last_written"]
    if lw["outputLimit"] is None:
        return
    in_w = lw["inputLimit"] or 0
    out_w = lw["outputLimit"] or 0
    if in_w == 0 and out_w == 0:
        return  # resting: 0/0 is intended, hands off in rest
    want = "charge" if in_w > 0 else "discharge"
    key = "inputLimit" if want == "charge" else "outputLimit"
    want_val = int(lw[key] or 0)
    report_val = props.get(key)
    if report_val is None:
        return
    now = time.time()
    if abs(int(report_val or 0) - want_val) <= DRIFT_TOL:
        st["seen"] = 0
        st["writes0"] = None
        if st["bursts"] and now - st["last_at"] >= DRIFT_STICK_CLEAR:
            st["bursts"] = 0  # reassert held long enough
        if state.get("last_error") == FOREIGN_ERR:
            state["last_error"] = ""  # limit holds again, alarm off
        return
    writes_now = state.get("writes", 0)
    if st["seen"] == 0:
        st["writes0"] = writes_now  # first flagged sample: note the counter
    elif st["writes0"] != writes_now:
        st["seen"] = 0  # our own write landed meanwhile: state is fresh
        return
    st["seen"] += 1
    if st["seen"] < 2:
        return  # require 2 consecutive flagged samples (report refresh noise)
    lw_at = state.get("last_write_at")
    if lw_at:
        try:
            lw_ts = time.mktime(datetime.datetime.strptime(
                lw_at, "%Y-%m-%dT%H:%M:%S").timetuple())
            if now - lw_ts < DRIFT_WRITE_AGE:
                return  # too soon after our own write: report may still lag
        except ValueError:
            pass
    if now - st["last_at"] < DRIFT_REASSERT_GAP:
        return
    if st["bursts"] >= DRIFT_BURST_LIMIT:
        if state.get("last_error") != FOREIGN_ERR:
            print(f"FOREIGN WRITER: {key} keeps reverting to {report_val} "
                  f"(intended {want_val}); reassert paused", flush=True)
            state["last_error"] = FOREIGN_ERR  # Kuma #20 goes DOWN on this
        return
    if props.get("acMode") != AC_MODE[want] or props.get("smartMode") == 0:
        state["direction"] = None  # force the full direction post on reassert
    try:
        st["reasserts"] += 1
        st["last_at"] = now
        st["bursts"] += 1
        st["seen"] = 0
        print(f"DRIFT {key}={report_val} (intended {want_val}, "
              f"#{st['reasserts']}, burst {st['bursts']}) -> reassert", flush=True)
        write(lw["outputLimit"], lw["inputLimit"])
    except Exception as e:
        state["last_error"] = f"reassert write: {e}"


def quantile(sorted_vals, frac):
    q = min(max(int(round(frac * len(sorted_vals))), 1), len(sorted_vals)) - 1
    return sorted_vals[q]


def fetch_widget():
    """Scrape the widget's 24 DP-labelled bars; returns {label: euro/kWh} or {}.
    NOTE: labels lead the clock by one hour (see module docstring)."""
    for budget in (15000, 25000):
        with tempfile.TemporaryDirectory() as tmp:
            cmd = ["chromium-browser", "--headless=new", "--disable-gpu", "--no-sandbox",
                   "--no-first-run", "--disable-crash-reporter",
                   "--user-data-dir=" + os.path.join(tmp, "profile"),
                   "--virtual-time-budget=" + str(budget),
                   "--window-size=1280,900", "--dump-dom", WIDGET_URL]
            try:
                dom = subprocess.run(cmd, capture_output=True, text=True, timeout=90).stdout
            except (subprocess.TimeoutExpired, Exception):
                continue
        bars = {(int(m.group(1)), float(m.group(2).replace(",", ".")))
                for m in BAR_RE.finditer(dom)}
        if len(bars) >= 20:
            return dict(bars)
    return {}


def _app_session():
    """OutSystems login-sessie (opener, crf, modver) — één login per cyclus,
    daarna meerdere dag-queries in dezelfde sessie (vandaag, gisteren voor de
    midnight-wrap en morgen voor het dashboard). Recipe: nextenergy_app.json +
    secrets file. Returns None on any failure."""
    if not (os.path.exists(APP_AUTH_FILE) and os.path.exists(APP_CFG_FILE)):
        return None
    try:
        cfg = json.load(open(APP_CFG_FILE))
        creds = {}
        with open(APP_AUTH_FILE) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    creds[k] = v
        base = cfg["base_url"]
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(jar))
        H = {"Content-Type": "application/json; charset=UTF-8",
             "Accept": "application/json", "OutSystems-locale": "en-US",
             "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/131",
             "Origin": base, "Referer": base + "/Mobile_EnergyNext/Login",
             "X-Requested-With": "XMLHttpRequest"}
        opener.open(base + "/Mobile_EnergyNext/Login", timeout=20).read()
        modver = cfg.get("module_version_fallback", "")
        try:
            ts = int(time.time() * 1000)
            mv = json.loads(opener.open(base + "/Mobile_EnergyNext/"
                                        "moduleservices/moduleversioninfo?%d" % ts,
                                        timeout=20).read())
            modver = mv.get("versionToken", modver)
        except Exception:
            pass
        crf = ""
        for c in jar:
            if c.name == "nr2Users_Customers":
                m = re.search(r"crf=([^;]+)", urllib.parse.unquote(c.value))
                crf = m.group(1) if m else ""
        login = {"versionInfo": {"moduleVersion": modver,
                                 "apiVersion": cfg["login_api_version"]},
                 "viewName": "CommonScreensFlow.Login",
                 "inputParameters": {"Username": creds["NEXTENERGY_EMAIL"],
                                     "Password": creds["NEXTENERGY_PASSWORD"],
                                     "DeviceId": ""}}
        h = dict(H)
        h["X-CSRFToken"] = crf
        resp = json.loads(opener.open(urllib.request.Request(
            base + cfg["login_path"], data=json.dumps(login).encode(),
            headers=h, method="POST"), timeout=25).read())
        if resp.get("exception"):
            return None
        # de CSRF-token verandert bij login: opnieuw ophalen uit de cookie
        crf = ""
        for c in jar:
            if c.name == "nr2Users_Customers":
                m = re.search(r"crf=([^;]+)", urllib.parse.unquote(c.value))
                crf = m.group(1) if m else ""
        return opener, crf, modver
    except Exception:
        return None


def _dp_query(opener, crf, modver, day):
    """DP-set {label: euro/kWh} + persoonlijk gastarief (€/m³) voor
    kalenderdag `day` (labels lopen één uur vóór op de klok — zie
    dp_to_clock). Returns (prices, gas) of None on any failure; gas is None
    when the app didn't publish a gas rate for that date (gas is dag-gebaseerd)."""
    try:
        cfg = json.load(open(APP_CFG_FILE))
        base = cfg["base_url"]
        body = json.loads(json.dumps(cfg["price_body"]))
        body["versionInfo"]["moduleVersion"] = modver
        body["clientVariables"]["PriceDate"] = day.isoformat()
        body["clientVariables"]["PriceCostLevel"] = cfg["cost_level"]
        h = {"Content-Type": "application/json; charset=UTF-8",
             "Accept": "application/json", "OutSystems-locale": "en-US",
             "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/131",
             "Origin": base, "Referer": base + "/Mobile_EnergyNext/MarketPrices",
             "X-Requested-With": "XMLHttpRequest", "X-CSRFToken": crf}
        resp = json.loads(opener.open(urllib.request.Request(
            base + cfg["price_path"], data=json.dumps(body).encode(),
            headers=h, method="POST"), timeout=25).read())
        if resp.get("exception"):
            return None
        lst = (resp.get("data", {}).get("DataPoints") or {}).get("List") or []
        prices = {int(it["Label"]): float(it["Value"]) for it in lst
                  if it.get("Value") is not None}
        if len(prices) < 20 or len(prices) > 24:
            return None
        try:
            gas = float(resp["data"]["CurrentGasPrice"])
        except (KeyError, TypeError, ValueError):
            gas = None  # geen gastarief gepubliceerd voor deze PriceDate
        return prices, gas
    except Exception:
        return None


def save_tomorrow(prices, gas, fetched):
    """Morgenprijs-cache (KLOK-uren 0..23) voor het Grafana-morgenpanel. De
    poller gebruikt 'm alleen wanneer date de échte kalenderdatum van morgen
    is — een cache van de vorige avond kan zo nooit op de verkeerde dag landen
    (de app publiceert morgenprijzen pas ±16:00)."""
    try:
        os.makedirs(STATUS_DIR, exist_ok=True)
        with open(os.path.join(STATUS_DIR, "prices-tomorrow.json"), "w") as f:
            json.dump({"date": (datetime.date.today()
                                + datetime.timedelta(days=1)).isoformat(),
                       "hourly": prices, "gas_eur": gas, "fetched": fetched,
                       "source": "app"}, f)
    except OSError:
        pass


def dp_to_clock(dp_today, dp_prev):
    """DP labels -> clock hours. De DP-set van dag D dekt de hele kalenderdag
    in een GEROTEERDE labeling: klok h (1..23) = DP[h-1], en klok 0 (de
    middernacht-h) = DP[23] van DIEZELFDE dag (niet van de vorige — de oude
    'klok-0 = DP[23] van D-1'-regel was een leesfout van de 03-11-eindcheck;
    15-11-2026 bewezen met de spot-toeslag-band: sd 0,006, oude regel +7 ct
    onmogelijk, wrap-regel +0,2 ct; bevestigd door Robert's app-lezing 16-11:
    00:00-01:00 = 0,30 = DP[23] van de 16-11-set)."""
    if not dp_today:
        return None
    prices = {}
    p0 = dp_today.get(23)
    if p0 is not None:
        prices[0] = p0
    for h in range(1, 24):
        v = dp_today.get(h - 1)
        if v is not None:
            prices[h] = v
    return prices or None


def widget_to_clock(bars):
    """Widget bars are DP-labelled too -> clock h+1 for labels 0..22; label 23
    is de geroteerde middernacht-h (klok 0 van dezelfde dag, zie dp_to_clock)."""
    prices = {h + 1: v for h, v in bars.items() if 0 <= h <= 22}
    if 23 in bars:
        prices[0] = bars[23]
    return prices or None


def fetch_prices():
    """Actuele prijzen in KLOK-uren {0..23: euro/kWh}, of {} bij falen.
    Returns (prices, gas): gas = persoonlijk all-in gastarief (€/m³) voor
    vandaag, of None. Primary: app-API (personal contract) — één login per
    cyclus, daarna DP-queries voor gisteren (midnight-wrap), vandaag en
    morgen. De morgenprijzen verschijnen pas ±16:00; geen DP-response = geen
    cache-update (de vorige cache kan sowieso niet op de verkeerde dag
    landen, zie save_tomorrow). Fallback: public widget with the same DP
    shift applied."""
    today = datetime.date.today()
    sess = _app_session()
    if sess:
        dp_t = _dp_query(*sess, today)
        if dp_t:
            dp_y = _dp_query(*sess, today - datetime.timedelta(days=1))
            dp_tom = _dp_query(*sess, today + datetime.timedelta(days=1))
            prices = dp_to_clock(dp_t[0], dp_y[0] if dp_y else None)
            gas = dp_t[1]
            if prices:
                state["price_source"] = "app"
                tom, gas_tom = None, None
                if dp_tom:
                    tom = dp_to_clock(dp_tom[0], dp_t[0])
                    gas_tom = dp_tom[1]
                if tom and len(tom) >= 20:
                    save_tomorrow(tom, gas_tom, time.time())
                return prices, gas
    bars = fetch_widget()
    if bars:
        prices = widget_to_clock(bars)
        if prices:
            state["price_source"] = "widget"
            return prices, None
    return {}, None


def save_prices(prices, gas, fetched):
    try:
        os.makedirs(STATUS_DIR, exist_ok=True)
        with open(os.path.join(STATUS_DIR, "prices.json"), "w") as f:
            json.dump({"date": datetime.date.today().isoformat(),
                       "hourly": prices, "gas_eur": gas, "fetched": fetched}, f)
    except OSError:
        pass


def price_thread():
    while not stop.is_set():
        try:
            prices, gas = fetch_prices()
            if prices:
                state["prices_today"] = prices
                state["prices_fetched_at"] = time.time()
                save_prices(prices, gas, state["prices_fetched_at"])
                if str(state["last_error"]).startswith("prices:"):
                    state["last_error"] = ""
        except Exception as e:
            state["last_error"] = f"prices: {e}"
        # fetch again 2 min past the next full hour (midnight rollover lands fast)
        now = time.time()
        nxt = (int(now // 3600) + 1) * 3600 + 121
        stop.wait(min(max(nxt - now, 60), 3900))


def price_regime(now_dt):
    """Set state from today's prices; return 'charge' / 'discharge' / 'idle'."""
    fetched = state["prices_fetched_at"]
    prices = state["prices_today"]
    if not fetched or time.time() - fetched > PRICE_STALE or now_dt.hour not in prices:
        state["price_regime"] = "no_prices"
        state["price_now"] = None
        return "idle"
    state["price_now"] = prices[now_dt.hour]
    vals = sorted(prices.values())
    c_thr = quantile(vals, CHARGE_PCT)
    for _td, _th, _cthr, *_rest in CHARGE_THR_STEPS:
        if str(now_dt.date()) == _td and now_dt.hour >= _th:
            c_thr = _cthr  # one-day charge-threshold override; 4-tupel "gate" = gate-opener zonder cap
    d_thr = quantile(vals, DISCHARGE_PCT)
    for _td, _th, _tthr in DISCHARGE_THR_STEPS:
        if str(now_dt.date()) == _td and now_dt.hour >= _th:
            d_thr = _tthr  # one-day override (Robert)
    state["price_charge_thr"] = c_thr
    state["price_discharge_thr"] = d_thr
    state["price_k_discharge"] = None
    state["price_discharge_cut"] = None
    if d_thr - c_thr < MIN_SPREAD:
        state["price_regime"] = "flat_day"
        return "idle"
    # Eenmalige laadvensters (CHARGE_WINDOWS): geforceerd laden met een eigen
    # vermogen, vóór de rang-keuze. Buiten een venster geldt weer IN_CAP.
    state["charge_cap_w"] = IN_CAP
    for _td, _wins in CHARGE_WINDOWS:
        if str(now_dt.date()) == _td:
            for _h0, _h1, _w in _wins:
                if _h0 <= now_dt.hour < _h1:
                    state["charge_cap_w"] = _w
                    state["price_charge_thr"] = prices.get(now_dt.hour, c_thr)
                    state["price_k"] = 0
                    state["price_regime"] = "charge"
                    return "charge"
    # Rang-keuze voor het laden (15-11-2026): de k goedkoopste resterende
    # uren die het doel nog halen; k uit de LIVE SoC. Urgentie-fallback: als
    # het doel in de resterende goedkope uren onbereikbaar dreigt, vullen de
    # resterende uren zelf aan (k loopt op tot het resterende aantal).
    soc = state.get("soc")
    remaining = [h for h in range(now_dt.hour, 24) if h in prices]
    ct_pct = charge_target_pct(now_dt)   # datum-gestuurd (CHARGE_TARGET_STEPS)
    fl_pct = floor_pct_plan(now_dt)      # datum-gestuurd (FLOOR_STEPS)
    need_pct = max(0.0, ct_pct - (soc if soc is not None else 0.0))
    pph = IN_CAP / 1000.0 * CHARGE_EFF / PACK_KWH * 100.0  # %-punten per vol uur laden (2,4 kW ≈ 40 ppt/u)
    k_full = int(math.ceil(need_pct / pph)) if need_pct > 0 else 0
    k = min(k_full, len(remaining)) if remaining else 0
    cut, fire = None, False
    if k > 0 and remaining:
        ordered = sorted(remaining, key=lambda h: (prices[h], h))[:k]
        cut = prices[ordered[-1]]
        fire = now_dt.hour in ordered
    if fire:
        # Grensoverschrijdend (15-11-2026): als de gepubliceerde morgendag een
        # betere cut aanbiedt, laden we liever straks — een uur van vandaag
        # mag alleen vuren op prijzen die de morgendag niet onderbiedt.
        tom_cut = None
        try:
            with open(os.path.join(STATUS_DIR, "prices-tomorrow.json")) as f:
                tom = json.load(f).get("hourly", {})
            th = sorted(float(v) for v in tom.values())
            kt = max(1, min(int(math.ceil(max(0.0, ct_pct - fl_pct)
                                          / 100.0 * PACK_KWH / CHARGE_EFF
                                          / (IN_CAP / 1000.0))), len(th)))
            tom_cut = th[kt - 1]
        except Exception:
            tom_cut = None
        if tom_cut is not None and prices.get(now_dt.hour, 1e9) > tom_cut:
            fire = False
        if tom_cut is not None:
            cut = min(cut if cut is not None else tom_cut, tom_cut)
    state["price_k"] = k
    state["price_charge_thr"] = cut if cut is not None else c_thr
    # one-day charge-price cap (CHARGE_THR_STEPS 3-tupel): hard plafond bovenop
    # de rang-keuze. Een 4-tupel ( datum, uur, waarde, "gate" ) is uitsluitend
    # een gate-opener: het voedt de flat-gate-cthr maar cap't NIET — de rang-keuze
    # bepaalt dan zelf welke uren laden (Robert 18-11, 37-ct-ontlaadstap).
    if fire:
        for _t in CHARGE_THR_STEPS:
            if str(now_dt.date()) == _t[0] and len(_t) == 3:
                fire = state["price_now"] <= _t[2]
    if fire:
        state["price_regime"] = "charge"
        return "charge"
    # --- Rang-keuze ONTLADEN (Robert 01-12-2026) ---------------------------
    # Vroeger: elk uur >= d_thr ontlaadt (chronologisch), dus de accu was op in
    # de eerste uren boven P70 terwijl de echte piek later kwam. Nu: van de
    # kwalificerende uren vuren alleen de k DUURSTE, k uit de LIVE SoC
    # (zie DISC_HOURLY_KWH). d_thr blijft de harde vloer — de rang verplaatst
    # alleen energie binnen het venster, hij verlaagt de drempel niet.
    d_qual = [h for h in range(now_dt.hour, 24) if h in prices and prices[h] >= d_thr]
    if str(now_dt.date()) == DISCHARGE_NOT_BEFORE_DATE:
        d_qual = [h for h in d_qual if h >= DISCHARGE_NOT_BEFORE_HOUR]
    soc_d = state.get("soc")
    d_cut, kd = None, None
    if soc_d is None or not d_qual:
        # geen SoC bekend: val terug op de oude drempelwet (nooit stilvallen)
        d_fire = bool(d_qual) and d_qual[0] == now_dt.hour
        d_cut = d_thr
    else:
        avail_kwh = max(0.0, (soc_d - fl_pct) / 100.0 * PACK_KWH * DISCHARGE_EFF)
        kd = min(len(d_qual), max(1, int(math.ceil(avail_kwh / DISC_HOURLY_KWH)))) if avail_kwh > 0 else 0
        d_ordered = sorted(d_qual, key=lambda h: (-prices[h], -h))[:kd]  # duurste eerst; bij gelijke prijs het latere uur
        d_cut = prices[d_ordered[-1]] if d_ordered else None
        d_fire = now_dt.hour in d_ordered
    state["price_k_discharge"] = kd
    state["price_discharge_cut"] = d_cut
    if d_fire:
        state["price_regime"] = "dispatch_window"
        return "discharge"
    if state["price_now"] >= d_thr:
        if str(now_dt.date()) == DISCHARGE_NOT_BEFORE_DATE and now_dt.hour < DISCHARGE_NOT_BEFORE_HOUR:
            state["price_regime"] = f"idle (wacht tot {DISCHARGE_NOT_BEFORE_HOUR}:00)"
        else:
            state["price_regime"] = f"idle (prijs ok, wacht op duurdere uren; k={kd})"
        return "idle"
    state["price_regime"] = "idle"
    return "idle"


def _dbg(msg):
    if os.environ.get("ZF_DEBUG"):
        print(f"GATE {msg}", flush=True)


def surplus_gate_eval(p1_avg, soc, feed_w=0):
    """Stateful gate for surplus charging; True while the battery may charge.

    Steers entirely on the long rolling mean: a duty-cycling flapping surplus
    averages out and never flickers the gate itself.
    feed_w = de eigen feed naar huis (outputHomePower): een negatieve P1 terwijl
    de accu zelf voert is GEEN echte zon-surplus maar de eigen overfeed van de
    volger — die mag niet weggeabsorbeerd worden met een tegenlading (18-11,
    Robert: om 07:00 was er geen zon). Engageert dus alleen bij feed ~0.
    """
    if not SURPLUS_CHARGE_ENABLED:
        state["surplus_gate"] = False
        return False
    gate = state["surplus_gate"]
    if not gate:
        # judge only on a sufficiently filled window (restart = fresh history):
        if (state.get("p1_cov") or 0) < 0.75 * SURPLUS_WINDOW:
            return False
        if p1_avg is not None and p1_avg < SURPLUS_ENTER and soc < SURPLUS_TARGET \
                and feed_w < 50:
            state["surplus_gate"] = True
            _dbg(f"engage (mean{SURPLUS_WINDOW}s={p1_avg}, feed={feed_w})")
            return True
        return False
    if soc >= SURPLUS_TARGET or p1_avg is None or p1_avg > SURPLUS_RELEASE:
        state["surplus_gate"] = False
        _dbg(f"release (avg={p1_avg}, soc={soc})")
        return False
    return True


def surplus_target(props, p1_avg):
    """Mean-steering charge target: absorb the average surplus, keep MARGIN.

    Uses the measured gridInputPower as the current charge level (so manual or
    device-side changes self-correct) and the long-window mean of P1.
    """
    measured = props.get("gridInputPower") or 0
    tgt_c = measured + (-p1_avg - MARGIN) if p1_avg is not None else 0.0
    tgt_c = min(max(tgt_c, 0.0), IN_CAP)
    return int(5 * round(tgt_c / 5))


def compute_target(p1, props, last_written, p_regime, p1_avg=None):
    """Return (out_target, in_target) or None to hold the current state.

    p1: net grid power in W (positive = import, negative = export).
    """
    soc = props.get("electricLevel")
    ceil_pct = (props.get("socSet") or 1000) / 10.0   # report stores tenths of a percent
    floor_pct = (props.get("minSoc") or 0) / 10.0
    if soc is None:
        raise ValueError("electricLevel missing in report")

    lw_out = last_written["outputLimit"] or 0
    lw_in = last_written["inputLimit"] or 0
    surplus_charge = surplus_gate_eval(p1_avg, soc, props.get("outputHomePower") or 0)

    if p_regime == "charge" and soc < charge_target_pct():
        cap_c = state.get("charge_cap_w") or IN_CAP   # eenmalig laadvenster
        if lw_in == cap_c:
            return None
        state["regime"] = "price-charge"
        return 0, cap_c

    if p_regime == "discharge" and soc > floor_pct:
        if surplus_charge:
            tgt_c = surplus_target(props, p1_avg)
            if lw_in == tgt_c and lw_out == 0:
                return None
            state["regime"] = "discharge: surplus-charge"
            return 0, tgt_c
        if p1 > HOLD_HI:
            feed = props.get("outputHomePower") or 0  # measured W into the home now
            # ALGEBRAÏSCHE feed-forward (18-11-2026, Robert: 'te grote vertraging
            # tussen P1 en accu'): het huis = p1 + feed op DÉZE meet-instant —
            # het doel is dan gewoon huis − MARGIN. De oude GAIN-0,5-fallback
            # (feed + GAIN×err) reageerde 1-2 s te laat op de eigen write
            # (applicatielag) en op ingestorte huislast (koken-einde): ±2 kW
            # zwaaiend rond nul + gate-charge-tegenovergestelde. Feed-forward
            # convergeert in één loop zonder eigen-versterkingscyclus.
            tgt = (p1 + feed) - MARGIN
            tgt = min(max(tgt, 0.0), OUT_CAP)
            tgt = int(5 * round(tgt / 5))
            if last_written["outputLimit"] is not None \
                    and abs(tgt - lw_out) <= WRITE_MIN and lw_in == 0:
                return None
            state["regime"] = "discharge"
            return tgt, 0
        if p1 < -EXPORT_NUDGE and lw_out > 0:
            # zelfde algebra als de import-tak, ook voor de export-zijde: de
            # oude 15 W-per-write-kreun kon een −1740-collapse pas na honderden
            # writes wegwerken (18-11, 'te grote vertraging').
            feed = props.get("outputHomePower") or 0
            tgt = (p1 + feed) - MARGIN
            tgt = min(max(tgt, 0.0), OUT_CAP)
            tgt = int(5 * round(tgt / 5))
            if tgt >= lw_out - WRITE_MIN:
                return None  # al op het goede niveau: houd
            state["regime"] = "nudge"
            return tgt, 0
        state["regime"] = "discharge-hold"
        if lw_in != 0:  # surplus window ended; stop charging
            return lw_out, 0
        return None

    # idle (or charge window with SOC target reached / no prices / flat day)
    if surplus_charge:
        tgt_c = surplus_target(props, p1_avg)
        if lw_in == tgt_c and lw_out == 0:
            return None
        state["regime"] = "surplus-charge"
        return 0, tgt_c
    state["regime"] = "idle" if p_regime == "idle" else f"idle ({p_regime})"
    if lw_out == 0 and lw_in == 0:
        return None
    return 0, 0


def ensure_floor(observe, props):
    """Datum-gestuurde vloer-override: houd minSoc op de FLOOR_STEPS-waarde.

    'Ontlaad tot 0%' kan op dit device niet (minSoc-vloer 50-1000 tienden; 0
    wordt stil geweigerd) — 5% is de bodem. Zolang de override-datum loopt
    schrijft de controller die vloer zelf terug als iets (app/HEMS) hem hoger
    zet; dat gebeurde 09-11 en 11-11 stil. Buiten de datum doet dit niets.
    """
    now_dt = datetime.datetime.now().astimezone()
    want = _dated_pct(now_dt, FLOOR_STEPS, None)
    state["floor_target"] = want
    if want is None or props.get("minSoc") is None:
        return
    try:
        cur = int(props.get("minSoc"))
        target = int(round(want * 10))
    except (TypeError, ValueError):
        return
    if cur <= target:
        return
    now = time.time()
    if now - (state.get("floor_write_at") or 0) < FLOOR_REASSERT_GAP:
        return
    if observe:
        print(f"OBSERVE minSoc {cur} -> {target} (vloer-override)", flush=True)
        return
    try:
        body = json.dumps({"sn": SN, "properties": {"minSoc": target}}).encode()
        req = urllib.request.Request(
            f"{BAT_URL}/properties/write", data=body,
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=4) as r:
            resp = r.read(200).decode("utf-8", "replace")
        state["floor_write_at"] = now
        state["floor_reasserts"] = (state.get("floor_reasserts") or 0) + 1
        print(f"WRITE minSoc={target} (was {cur}) -> {resp}", flush=True)
    except Exception as e:  # vloer is een hulpje, nooit de sturing laten kantelen
        print(f"FLOOR write failed: {e}", flush=True)


def main_loop(observe):
    last_ok = 0.0
    last_p1 = None
    next_write_ok = 0.0
    while not stop.is_set():
        try:
            p1 = read_p1()
            last_p1 = p1
            last_ok = time.time()
            state["last_p1"] = p1
            state["p1_age_s"] = 0
            state["p1_hist"] = [(t, v) for (t, v) in state["p1_hist"] if time.time() - t <= SURPLUS_WINDOW + 1]
            state["p1_hist"].append((last_ok, p1))
            if str(state["last_error"]).startswith("P1:"):
                state["last_error"] = ""  # P1 healthy again
        except Exception as e:
            state["p1_age_s"] = round(time.time() - last_ok, 1) if last_ok else None
            state["last_error"] = f"P1: {e}"

        try:
            props = read_bat()
            prev_soc = state["soc"]
            soc_val = props.get("electricLevel")
            state["soc"] = soc_val
            # vloer-gebeurtenis zichtbaar: bij de bodem is het drempelpaar al
            # herrekend (de rang-keuze rekent per cyclus met de live SoC) —
            # dit veld toont WANNNEER dat begon (triage/overzicht).
            floor_pct = (props.get("minSoc") or 0) / 10.0
            if soc_val is not None and floor_pct:
                if soc_val <= floor_pct and (prev_soc is None or prev_soc > floor_pct):
                    state["floor_since"] = datetime.datetime.now().astimezone().strftime("%H:%M:%S")
                elif soc_val > floor_pct:
                    state["floor_since"] = None
            if str(state["last_error"]).startswith("BAT:"):
                state["last_error"] = ""  # battery reachable again
            verify_or_retry(props)
            if state["last_written"]["outputLimit"] is None:
                state["last_written"] = {"outputLimit": int(props.get("outputLimit") or 0),
                                         "inputLimit": int(props.get("inputLimit") or 0)}
                ac = props.get("acMode")
                state["direction"] = "charge" if ac == 1 else ("discharge" if ac == 2 else None)
            if state["direction"] and props.get("smartMode") == 0:
                state["direction"] = None  # device rebooted/flipped the RAM flag; re-ensure next write
            drift_check(observe, props)
            ensure_floor(observe, props)
            fresh = last_p1 is not None and (time.time() - last_ok) <= FAIL_GRACE
            cutoff = time.time() - SURPLUS_WINDOW
            fresh_hist = [(t, v) for (t, v) in state["p1_hist"] if t >= cutoff]
            state["p1_cov"] = len(fresh_hist)
            p1_avg = round(sum(v for _, v in fresh_hist) / len(fresh_hist), 1) if fresh_hist else None
            state["p1_avg"] = p1_avg
            p_regime = price_regime(datetime.datetime.now().astimezone())
            tgt = compute_target(last_p1, props, state["last_written"], p_regime, p1_avg) if fresh else (0, 0)
            if os.environ.get("ZF_DEBUG"):
                sig = (state["regime"], state["surplus_gate"], None if tgt is None else tuple(tgt))
                if sig != state.get("_last_dbg"):
                    state["_last_dbg"] = sig
                    print(f"DBG p1={last_p1} avg8s={p1_avg} p_regime={p_regime} regime={state['regime']} "
                          f"gate={state['surplus_gate']} tgt={sig[2]}", flush=True)
            state["target"] = {"outputLimit": tgt[0], "inputLimit": tgt[1]} if tgt else state["target"]

            now = time.time()
            lw0 = state["last_written"]
            idle_pair = tgt == (0, 0) or (tgt is None and lw0["outputLimit"] == 0 and lw0["inputLimit"] == 0)
            if idle_pair and state["rest_since"] is None:
                state["rest_since"] = now
            need_rest = idle_pair and state["rest_since"] is not None \
                and not state["rested"] and now - state["rest_since"] >= REST_AFTER
            changed = tgt and not (tgt[0] == lw0["outputLimit"] and tgt[1] == lw0["inputLimit"])
            if ((tgt and changed) or need_rest) and now >= next_write_ok:
                if observe:
                    print(f"OBSERVE p1={last_p1:.0f}W soc={props.get('electricLevel')} "
                          f"regime={state['regime']} -> out={tgt[0] if tgt else 0}W in={tgt[1] if tgt else 0}W "
                          f"{'(rest)' if need_rest else ''}", flush=True)
                else:
                    write(tgt[0] if tgt else 0, tgt[1] if tgt else 0)
                next_write_ok = now + WRITE_GAP
        except Exception as e:
            state["last_error"] = f"BAT: {e}"
        stop.wait(LOOP)


stop = threading.Event()


def _shutdown(signum, _frame):
    stop.set()
    if state["mode"] == "control":
        try:
            write(0, 0)
            print("shutdown: battery stopped (0/0)", flush=True)
        except Exception as e:
            state["last_error"] = f"shutdown write failed: {e}"
    sys.exit(0)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/status.json":
            self.send_error(404)
            return
        snap = dict(state)
        snap["uptime_s"] = round(time.time() - state["started"])
        body = json.dumps(snap).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):  # noqa: A002 - stdlib signature
        pass


if __name__ == "__main__":
    observe = "--observe" in sys.argv
    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    threading.Thread(target=price_thread, daemon=True).start()
    threading.Thread(target=main_loop, args=(observe,), daemon=True).start()
    print(f"zendure-follow up ({'observe' if observe else 'control'}), status on :{STATUS_PORT}/status.json", flush=True)
    ThreadingHTTPServer(("0.0.0.0", STATUS_PORT), Handler).serve_forever()