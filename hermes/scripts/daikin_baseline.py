#!/usr/bin/env python3
"""Daikin-baseline: één regel per afgeronde dag (warmte, kosten, wie er stookte).

Doel (Robert 04-12-2026): een nulpunt om "gas-modus-dagen" tegen "pomp-dagen" te
kunnen zetten. De ruwe busdata staat al in VictoriaMetrics (10 s); dit script
vat per dag samen wat er werkelijk gebeurde en wat het kostte.

Per dag:
  warmte      pomp-kWh en ketel-kWh (uit de dagtellers van de collector)
  kosten      pomp = elektra-counter × het echte uurprijs-profiel; gas = m³ ×
              de gasprijs van die dag (nextenergy_gas_price_eur, €/m³)
  €/kWh       per bron, zodat je de twee direct kunt vergelijken
  uren        pomp-uren (compressor) en ketel-uren
  splitsing   ketelwarmte bij vraag > CAPACITY_W (capaciteit: de pomp van 8 kW
              kan dat niet) versus daaronder (prijs-gestuurd) — anders meet je
              de natuurwet in plaats van het beleid
  context     gem./max. uurprijs, COP-mediaan, en de uren die volgens de
              gas-modus-regel (uurprijs > 0,225 × PUMP_COP_BREAK) op gas horen

Opslag: JSON-lines /var/lib/daikin-price/baseline.csv (upsert per dag, altijd
herberekend voor de laatste RERUN_DAYS dagen) + dag-geankerde gauges in VM
(daikin_baseline_*, ts = dagmiddernacht + 30 min, zelfde patroon als
battery_score_*). Stdlib only, alleen-lezen op de bus-historie.
"""
import datetime
import json
import os
import statistics
import sys
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Amsterdam")
VM = "http://127.0.0.1:8428"
CSV = "/var/lib/daikin-price/baseline.csv"
START = "2026-11-24"          # eerste dag met Daikin-signalen in VM
RERUN_DAYS = 3                # herbereken de laatste N dagen (late correcties)

CAPACITY_KW = 7.0             # boven dit vermogen kan de pomp (8 kW) het niet alleen
PUMP_COP_BREAK = 3.4          # gemeten pomp-COP; boven (uurprijs > 0,225 × deze) hoort gas
GAS_EUR_PER_KWH = 0.225
GAS_EUR_PER_M3 = 2.02         # terugval als de gasprijsmetriek (nog) geen waarde heeft
PUMP_IDLE_W = 300.0           # onder dit vermogen draait de unit op bedrijf (carter), geen warmte
SAMPLE_S = 300


def q_range(expr, start_s, end_s, step=SAMPLE_S):
    url = (f"{VM}/api/v1/query_range?" + urllib.parse.urlencode(
        {"query": expr, "start": str(int(start_s)), "end": str(int(end_s)),
         "step": str(int(step))}))
    with urllib.request.urlopen(url, timeout=40) as r:
        d = json.loads(r.read().decode())
    return d.get("data", {}).get("result", [])


def series(expr, start_s, end_s, step=SAMPLE_S):
    """[(ts, value)] van de eerste reeks."""
    out = []
    for s in q_range(expr, start_s, end_s, step):
        out.extend((float(t), float(v)) for t, v in s["values"])
    return sorted(out)


def instant(expr, ts):
    url = (f"{VM}/api/v1/query?" + urllib.parse.urlencode(
        {"query": expr, "time": str(int(ts))}))
    with urllib.request.urlopen(url, timeout=25) as r:
        d = json.loads(r.read().decode())
    res = d.get("data", {}).get("result", [])
    return float(res[0]["value"][1]) if res else None


def midnight(day):
    return datetime.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=TZ).timestamp()


def day_prices(t_base):
    """{uur: all-in €} van de dag-geankerde prijsserie (zoals battery_score)."""
    res = q_range("max(last_over_time(nextenergy_price_eur[1h]))",
                  t_base + 1800, t_base + 86400 + 1800, 3600)
    hours = {}
    for s in res:
        for ts, val in s["values"]:
            h = int((ts - t_base) // 3600)
            if h == 24:
                hours[0] = float(val)
            elif 0 <= h <= 23:
                hours[h] = float(val)
    return hours


def counter_delta(expr, t0, t1):
    a, b = instant(expr, t0), instant(expr, t1)
    if a is None or b is None or b < a:
        return 0.0
    return b - a


def pump_energy(prices, t_base, t_end):
    """Elektra van de warmtepomp: 5-min vermogen (W) × dt × het uurprijs-profiel.

    `daikin_consumption_heatpump` is het gemeten elektrische vermogen van de
    unit (0-1700 W). Alleen de stukken boven `PUMP_IDLE_W` tellen mee: daaronder
    staat de unit op bedrijf (carterverwarming ~115 W) en dat verbruik is er ook
    als er niet gestookt wordt — het hoort niet in de kosten van de warmte.
    De lifetime-teller `daikin_elec_counter_heating` is bursty (staat dagen
    stil) en wordt niet gebruikt.
    """
    pts = series("daikin_consumption_heatpump", t_base + 150, t_end, SAMPLE_S)
    kwh = 0.0
    eur = 0.0
    for ts, w in pts:
        if w <= PUMP_IDLE_W:
            continue
        k = w / 1000.0 * (SAMPLE_S / 3600.0)
        kwh += k
        h = int((ts - t_base) // 3600)
        p = prices.get(h)
        if p:
            eur += k * p
    return eur, kwh


def day_metrics(day):
    t_base = midnight(day)
    t_end = min(t_base + 86400 - 60, datetime.datetime.now(TZ).timestamp())
    prices = day_prices(t_base)
    if len(prices) < 20:
        return None

    heat_pump = instant("daikin_heat_pump_kwh_today", t_end) or 0.0
    heat_boiler = instant("daikin_heat_boiler_kwh_today", t_end) or 0.0

    gas_m3 = counter_delta("p1_gas_m3", t_base, t_end)
    gas_eur_m3 = instant("nextenergy_gas_price_eur", t_end)
    if not gas_eur_m3:
        gas_eur_m3 = GAS_EUR_PER_M3
    gas_eur = gas_m3 * gas_eur_m3
    # Prijs per kWh *warmte* uit gas: €2,02/m³ ÷ 9,77 kWh/m³ ÷ 0,92 ketelrendement.
    # Bewust modelmatig en niet uit de meter: die m³ bevat ook tapwater, en dat
    # zou de vergelijking met de pomp (die geen tapwater doet) vertekenen.
    gas_heat_eur_kwh = gas_eur_m3 / 9.77 / 0.92

    pump_eur, pump_kwh_el = pump_energy(prices, t_base, t_end)

    # wie stookte wanneer, en was dat capaciteit of prijs?
    gb = dict(series("daikin_gasboiler_active", t_base, t_end, 300))
    hk = dict(series("daikin_heat_kw", t_base, t_end, 300))
    cp = dict(series("daikin_cop_realtime", t_base, t_end, 300))
    boiler_min = capac_min = price_min = 0
    capac_w = price_w = 0.0
    pump_min = 0
    for ts, v in gb.items():
        if v > 0.5:
            boiler_min += 1
            h = hk.get(ts, 0.0)
            if h > CAPACITY_KW:
                capac_min += 1
                capac_w += h
            else:
                price_min += 1
                price_w += h
        if cp.get(ts, 0.0) > 0.5:
            pump_min += 1
    boiler_min *= SAMPLE_S / 60.0
    capac_min *= SAMPLE_S / 60.0
    price_min *= SAMPLE_S / 60.0
    pump_min *= SAMPLE_S / 60.0
    tot_w = capac_w + price_w
    cap_share = (capac_w / tot_w) if tot_w > 0 else 0.0

    cops = [v for v in cp.values() if v > 1.0]
    cop_med = statistics.median(cops) if cops else None

    p_vals = list(prices.values())
    gas_mode_hours = sum(1 for p in p_vals if p > GAS_EUR_PER_KWH * PUMP_COP_BREAK)

    return {
        "day": day,
        "heat_pump_kwh": round(heat_pump, 2),
        "heat_boiler_kwh": round(heat_boiler, 2),
        "heat_total_kwh": round(heat_pump + heat_boiler, 2),
        "boiler_share_pct": round(100.0 * heat_boiler / (heat_pump + heat_boiler), 1)
        if (heat_pump + heat_boiler) > 0 else 0.0,
        "pump_eur": round(pump_eur, 2),
        "pump_kwh_el": round(pump_kwh_el, 2),
        "pump_eur_per_kwh_heat": round(pump_eur / heat_pump, 3) if heat_pump > 0.1 else None,
        "gas_m3": round(gas_m3, 2),
        "gas_eur": round(gas_eur, 2),
        "gas_eur_m3": round(gas_eur_m3, 2),
        "gas_eur_per_kwh_heat": round(gas_heat_eur_kwh, 3),
        "dhw_min": round(instant("daikin_dhw_boiler_minutes_today", t_end) or 0.0),
        "pump_min": round(pump_min),
        "boiler_min": round(boiler_min),
        "boiler_capacity_kwh": round(heat_boiler * cap_share, 2),
        "boiler_price_kwh": round(heat_boiler * (1 - cap_share), 2),
        "boiler_price_pct": round(100.0 * (1 - cap_share), 1),
        "price_avg": round(sum(p_vals) / len(p_vals), 3),
        "price_max": round(max(p_vals), 3),
        "cop_median": round(cop_med, 2) if cop_med else None,
        "gas_mode_hours": gas_mode_hours,
    }


def load_csv():
    rows = {}
    if os.path.exists(CSV):
        for line in open(CSV):
            try:
                r = json.loads(line)
                rows[r["day"]] = r
            except Exception:  # noqa: BLE001
                pass
    return rows


def save_csv(rows):
    os.makedirs(os.path.dirname(CSV), exist_ok=True)
    with open(CSV, "w") as f:
        for day in sorted(rows):
            f.write(json.dumps(rows[day], sort_keys=True) + "\n")


def push_vm(rows):
    lines = []
    fields = ["heat_pump_kwh", "heat_boiler_kwh", "gas_m3", "gas_eur", "pump_eur",
              "pump_eur_per_kwh_heat", "gas_eur_per_kwh_heat",
              "boiler_capacity_kwh", "boiler_price_kwh", "pump_min", "boiler_min"]
    for day, r in sorted(rows.items()):
        ts_ms = int((midnight(day) + 1800) * 1000)
        for f in fields:
            if r.get(f) is not None:
                lines.append(f"daikin_baseline_{f} {r[f]} {ts_ms}")
    body = ("\n".join(lines) + "\n").encode()
    urllib.request.urlopen(urllib.request.Request(
        f"{VM}/api/v1/import/prometheus", data=body, method="POST",
        headers={"Content-Type": "text/plain"}), timeout=15).read()


def main(argv):
    now = datetime.datetime.now(TZ)
    days = []
    if "--day" in argv:
        days = [argv[argv.index("--day") + 1]]
    else:
        d0 = datetime.date.fromisoformat(START)
        last = (now - datetime.timedelta(days=1)).date()
        cursor = d0
        while cursor <= last:
            days.append(cursor.isoformat())
            cursor += datetime.timedelta(days=1)
        days = days[-RERUN_DAYS:] if os.path.exists(CSV) else days

    rows = load_csv()
    fresh = 0
    for day in days:
        m = day_metrics(day)
        if not m:
            continue
        rows[day] = m
        fresh += 1
    save_csv(rows)
    try:
        push_vm(rows)
    except Exception as e:  # noqa: BLE001
        print(f"[vm push: {e}]", file=sys.stderr)

    print("Daikin-baseline — warmte, kosten en wie er stookte")
    print("dag          warmte  pomp/ketel kWh   € pomp  € gas*  ct/kWh pomp-gas   uren pomp/ketel   ketel: cap/prijs   prijs gem/max  COP")
    for day in sorted(rows)[-14:]:
        r = rows[day]
        pp = f"{r['pump_eur_per_kwh_heat'] * 100:.1f}" if r.get("pump_eur_per_kwh_heat") else " -"
        gp = f"{r['gas_eur_per_kwh_heat'] * 100:.1f}" if r.get("gas_eur_per_kwh_heat") else " -"
        print(f"{r['day']}  {r['heat_total_kwh']:6.1f}  {r['heat_pump_kwh']:5.1f}/{r['heat_boiler_kwh']:5.1f}"
              f"  {r['pump_eur']:6.2f} {r['gas_eur']:6.2f}   {pp:>5}-{gp:<5}"
              f"  {r['pump_min'] / 60:4.1f}/{r['boiler_min'] / 60:<4.1f}"
              f"  {r['boiler_capacity_kwh']:5.1f}/{r['boiler_price_kwh']:<5.1f}"
              f"  {r['price_avg']:.2f}/{r['price_max']:.2f}"
              f"  {r['cop_median'] if r['cop_median'] else '-':>4}")
    print("\n* € gas = de meter (m³ × de gasprijs van die dag), inclusief tapwater;"
          "\n  ct/kWh gas = modelprijs per kWh warmte (€/m³ ÷ 9,77 ÷ 0,92), zodat de"
          "\n  vergelijking met de pomp zuiver blijft. ketel cap/prijs = kWh warmte"
          "\n  bij vraag > 7 kW (kan de pomp niet) vs daaronder (prijsgestuurd).")
    print(f"\n{fresh} dag(en) bijgewerkt · CSV {CSV} · VM daikin_baseline_*")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
