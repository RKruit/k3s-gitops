---
title: Grafana
type: service
description: "Grafana + VictoriaMetrics on sv01: energy dashboards fed by a 10-second host poller (P1, Zendure, controller, Homey/SolarEdge, NextEnergy prices); provisioning in git, route behind Authelia, databases on NFS."
related: [services/homey.md, services/caddy.md, services/uptime-kuma.md, infra/nfs-storage.md, infra/secrets.md]
---

# Grafana + VictoriaMetrics — energy dashboards

Deployed 2026-11-04. History + dashboards for home energy: grid (P1), Zendure battery, SolarEdge PV (via Homey), the zendure-follow regime, and NextEnergy hourly prices.

## Architecture

```
energy-poller.service (host, every 10 s)
  ├─ P1 dongle ............ http://192.168.68.221/api/v1/data (was .173 tot 08-11-2026)
  ├─ Zendure 2400 AC+ ..... http://192.168.68.229/properties/report (.227 was de eerste boot-IP; verhuisd na de Deco-uitval van 08-11-2026)
  ├─ controller status .... http://192.168.1.10:8891/status.json
  ├─ Homey exporter ....... http://192.168.1.10:8890/energy.json
  ├─ weer-verwachting ..... Open-Meteo (uurtemps, ≤30 min cache), vaste locatie Lelystad Airport (52,4608/5,5297)
  └─ prices caches ........ /var/lib/zendure-follow/prices.json
                            + prices-tomorrow.json (published daily ±16:00)
        │ push (Prometheus text, /api/v1/import/prometheus)
        ▼
victoria-metrics (container, 127.0.0.1:8428, NFS vm-data)
        ▼
grafana (container, datasource uid `victoriametrics`, NFS grafana-data)
        ▲
Caddy route grafana.oostrandpark.com (Authelia forward_auth → anonymous Viewer)
```

- The poller is a host-native systemd service (`sv01/systemd/energy-poller.service`, script `sv01/scripts/energy_poller.py`, User=rkruit, stdlib only — same pattern as `homey-energy.service`). Sources fail independently: a stale source just stops updating its series.
- Grafana has **no published port**: it is reachable only through the Caddy route. Anonymous `Viewer` inside Grafana means any logged-in (Authelia) user sees dashboards without a second login; the Grafana login (admin `rkruit`, password `GRAFANA_ADMIN_PASSWORD` in `/srv/sv01-secrets/sv01.env`) is still there for admin work.
- Data on NFS volumes `grafana-data` (sqlite) and `vm-data` (TSDB), both created 777 upfront per the NFS gotcha.

## Dashboards (provisioned in git)

| Dashboard | uid | Contents |
|---|---|---|
| Energie — Live | `energy-live` | realtime stats (grid, house, PV, SoC, charge/discharge), power-flow chart, SoC 24 h, price curve + controller P30/P70 thresholds (dashboard DEFAULT range is the whole day `now/d → now/d` so this panel shows midnight→24:00 incl. upcoming hours; the "Hele dag ▸" panel-link stays as a reset after custom picker changes: `?from=now/d&to=now/d&viewPanel=11` — Grafana 13.3.0 still ignores ALL per-panel time config incl. `panel.time{from,to}` — re-proved 13-11-2026 — so a true per-panel pin does not exist; the only working knob is legacy `panel.timeFrom` which pins from + forces the end to "now", used to RESCUE the realtime panels from the full-day default: Vermogens `now-6h` and Stroomkosten-vandaag `now/d`), Gasverbruik (vandaag) and Stroomverbruik (vandaag) (P1 counters, `increase(p1_gas_m3[1h])` and `increase(p1_import_kwh[1h])` + `increase(p1_export_kwh[1h])` as stepped bottom-row lines, midnight-anchored panels like the cost panel; same metric base the Verloop dashboard uses), electricity cost today (midnight-anchored panel; four lines since 13-11-2026: hourly TEMPO lines `increase(purchase_eur[1h])` and its export-credited net, plus since-midnight CUMULATIVE lines `purchase_eur - purchase_eur @ start()` (day cost so far, end value = today's total) and the net equivalent — anchored via VM's `@ start()` modifier), NextEnergy hourly rates of TODAY as bar gauge below the price curve in the right column — panel titled "vandaag" since 13-11-2026 (was "morgen"): bars ride the dense today label-table `nextenergy_price_hour{aa_order!=""}` (hour-labeled "0…23", value-colored), with the blue "◄ nu" bar occupying the CURRENT hour's slot: the poller rotates its `aa_order` hourly and deletes the dead per-hour NU series on every tick (`vm_delete_series`, POST — a stale blue bar can remain visible ±1 min after an hour flip, async deletion processing, expected); `instant:false` + lastNotNull — `instant:true` evaluates at the RANGE END (24:00 in the future under the whole-day default) → 0 series → empty panel; proven 13-11-2026. History 13-11: the panel briefly starved to "No data" on the `nextenergy_price_tomorrow_hour` series (its pushes stop at midnight), then a stable-label `aa_order="24"` marker rendered at the 24:00 position instead of the current hour — the rotating row + per-tick cleanup is the final shape; the previous whole-day bars panel "hele dag" was removed 13-11-2026 as duplicate information of the now full-day price curve, and a re-added slim '◄ nu' bar (panel id 15) was removed same day — Robert does not want a separate strip. Since 15-11-2026 panel 11 also carries the MORGENdag drempel-lines: dashed targets `max(last_over_time(controller_{charge,discharge}_threshold_tomorrow_eur[1h]))`, recomputed with the live-law constants at every publication (±16:00), and the price target runs through the komende dag once its `nextenergy_price_eur{day=morgen}` anchors exist — visible in any range that includes the next day (the whole-day default `now/d → now/d` stays today-only by design) |
| Energie — Verloop | `energy-daily` | price curve + thresholds (since 15-11-2026 incl. the morgendag drempel-lines after publication, same targets as energy-live panel 11), rolling-24 h kWh (import/export/PV/battery), SoC, regime, gas m³ |
| Verwarming | `verwarming` | 24-uurs "Voorspelling" (dag-geankerd, now/d→now/d): verwarmingskosten €/u voor gas vs warmtepomp-stroom, suggestie-staven (1 = op stroom, 0 = op gas) en Open-Meteo-temperatuurverwachting; since 13-11-2026 also "Prijs (24u) + regelaar-drempels" below it (copy of energy-live panel 11 — hourly all-in price + P30/P70 threshold lines, follows the whole-day dashboard default; since 15-11-2026 also the morgendag drempel-lines + the extended price line, idem panel 11). "Gasverbruik (gisteren)" (panel 3, since 12-11-2026 final form): yesterday's hourly gas usage via `increase(p1_gas_m3[1h] offset 1d)` on the 00:00→24:00 clock axis — the completed previous day, always dense (per-panel windows don't work at all in this build, not even absolute; proven 13-11-2026); the DATE is carried in the panel title and rolled daily 00:05 by the cron job 'Gas gisteren dagverschuiving' (job 06946b297774, script `gas_gisteren_time.py`: idempotent title commit+push → gitops sync → file-provider scan). The standalone dashboard `gas-gisteren` was removed the same day (Robert: "dubbel is niet nodig") |
| Energie — Besparing | `energy-savings` | cumulative books: net battery saving, discharge value, charge cost, PV value (€ over the selected range), battery cycles + kWh |
| Warmtepomp | `warmtepomp` | Daikin Altherma hybride live vanuit de P1P2-bus (sinds 23-11-2026): stats (buiten, aanvoer, retour, ΔT, setpoint, ketel aan/uit), temperaturen, warmteafgifte (aanvoer/retour/ΔT/R1T), ketel-defrost-preferent 0/1-signalen, stroomverbruik per uur (`increase(daikin_elec_counter*)` — eenheid = de teller van de unit zelf, niet kWh), COP (levensduur uit de Daikin én realtime; correctie 04-12-2026: realtime is 0 bij stilstaande pomp en volgt bij bedrijf de gemeten flow — de eerdere opmerking "meet geen waterflow" was onjuist), sinds 04-12-2026 twee baseline-panelen onderaan (timeFrom `now-14d`, interval 24 h + `max_over_time(...[24h])`): warmte per dag gestapeld (pomp vs ketel) en ct/kWh warmte pomp vs gas met de gasprijs gestippeld, zodat gas-modus-dagen naast pomp-dagen te leggen zijn — de unit meet wél flow, ~15 l/min bij draaiende pomp, en rekent COP_realtime daaruit; de omslag van de prijsbrug staat er gestippeld naast), waterflow en warmteproductie van de ketel en de prijsbrug (`daikin_fuel_price_eur` vs `daikin_el_tariff_eur`/`daikin_hour_price_eur`, met `daikin_omslag_target` op de rechteras). Bron: `daikin-metrics.service` → VictoriaMetrics |

Files: `sv01/compose/grafana/provisioning/` (datasource + provider) and `sv01/compose/grafana/dashboards/*.json`, mounted read-only. `allowUiUpdates: true` — UI edits are possible but land in Grafana's own DB, **not** git; export an edit back to git if it must survive a re-provision.

## Metrics (pushed every 10 s)

| Metric | Meaning |
|---|---|
| `p1_power_w` | grid net power, +import / −export |
| `p1_import_kwh` / `p1_export_kwh` | cumulative meter readings → use `increase()` |
| `p1_gas_m3` | cumulative gas counter |
| `p1_tariff` | 1 = dale / 2 = piek |
| `battery_soc_pct` | Zendure SoC (`electricLevel`) |
| `battery_charge_w` | charging flow at the AC port (`gridInputPower`) |
| `battery_discharge_w` | delivery to the house (`outputHomePower`) |
| `battery_pack_discharge_w` / `battery_solar_input_w` | pack discharge / panel input on the Zendure itself |
| `battery_output_limit_w` / `battery_input_limit_w` | currently written limits |
| `battery_pack{1,2}_soc_pct` | per-pack SoC |
| `controller_regime` | 0 idle · 1 hold · 2 discharge · 3 charge |
| `controller_{price_now,charge_threshold,discharge_threshold}_eur` | live price + P30/P70 thresholds |
| `controller_error` | 1 = non-empty `last_error` (recent real failure) |
| `controller_writes` | cumulative write counter → `increase()` |
| `pv_power_w` | SolarEdge inverter via Homey (`generated_w`) |
| `house_load_w` | **derived**: `p1 + pv + discharge − charge` |
| `nextenergy_price_eur{day,hour}` | hourly all-in curve, hour-anchored timestamps (today; from publication ±16:00 also the next day's 24 anchors on its own slot space, so the price line runs through the coming day in ranges that include it) |
| `nextenergy_price_current_eur` | this hour's price — poller still pushes it, dashboard panel removed 10-11-2026 (price already visible via the bars panels) |
| `nextenergy_prices_age_s` | freshness of the prices cache |
| `energy_poller_last_push_ts` | poller heartbeat |
| `battery_charge_kwh` / `battery_discharge_kwh` | cumulative books: kWh into the AC port / delivered to the house (integrated from the 10 s samples, gaps skipped) |
| `pv_kwh` | cumulative books: SolarEdge generation (Homey `generated_w`) |
| `battery_charge_eur` / `battery_discharge_eur` | cumulative books: € booked at the hourly all-in price valid at the moment of charging/delivery |
| `pv_eur` | cumulative books: PV value at the hourly price (saldering assumption) |
| `purchase_eur` / `export_eur` | electricity-cost books: import/export kWh priced at the hourly all-in rate — exact P1-counter deltas, gap-immune |
| `nextenergy_price_hour{aa_order,hour}` | label-based full-day price table for the bars panel — bare `hour` = display label ("1" for 01:00), zero-padded `aa_order` = the sorting twin (VM sorts by label name then value; bare labels alone lexicographically jumble) |
| `nextenergy_price_tomorrow_hour{aa_order,hour}` | label-based *tomorrow* price table for the morgen bars panel — same scheme as the today bars, no "NU" bar (tomorrow has no current hour); pushed only while the cache's date is really tomorrow, so before the app publishes (±16:00) the series is empty, not stale |
| `nextenergy_prices_tomorrow_age_s` | freshness of the tomorrow price cache (grows until the app publishes the next day, ±16:00) |
| `nextenergy_gas_price_eur` | persoonlijk all-in gastarief (€/m³) — de controller neemt `CurrentGasPrice` uit de app-price-response mee in `prices.json` (ook in `prices-tomorrow.json`); receive-time sample + 24 uur-geankerde ankers zodat `last_over_time(...[1h])` de hele dag dicht zit (receive-time alleen laat gaten in vergane slots) |
| `controller_{charge,discharge}_threshold_tomorrow_eur` | drempels voor de morgendag: P30/P70 over de gepubliceerde morgenprijzen, herberekend bij élke publicatie (±16:00) — de pct-constanten worden live uit `zendure_follow.py` gelezen zodat de wet één bron blijft (zelfde principe als het avondplanchscript; date-scoped one-day overrides wegen niet mee). Alleen uurs-geankerde ankers (24× de dag door), géén receive-time-sample — de serie mag niet via een `last_over_time`-brug over de historie lekken; de lopende dag blijft op `controller_{charge,discharge}_threshold_eur`. Generatie-wissel (nieuwe publicatie, prijsrevisie of constanten-wijziging) = `delete_series` + re-anchor in dezelfde cyclus (duplicate-tie-regel). Panel-expr: `max(last_over_time(...[1h]))` — dicht op élke grafana-step |
| `battery_score_{actual,reference}_net_eur` | dag-geankerd: netto € van de DÉZE dag (boeken) vs. het zero-export prijsdrempel-plan (gesimuleerd door `battery_score.py`, cron 'Zendure scorecard' 00:15) — dag-anchor = middernacht + 30 min; de gesimuleerde wet leest de quantile-constanten live uit zendure_follow.py; fase-geschiedenis (eigen wet / ZENKI / TOU) in `/var/lib/energy-poller/score.csv` |
| `forecast_temp_c` | Open-Meteo uurverwachting voor vandaag (uur-geankerde ts, zelfde patroon als de prijscurve); poller v4, refresh ≤ 30 min, vaste locatie **Lelystad Airport / KNMI-obs EHLE** (52,4608 / 5,5297 — Robert 10-11-2026, i.p.v. ipinfo-FTTH); cache in `/var/lib/energy-poller/weather.json` |
| `daikin_outside_c`, `daikin_outside_unit_c` | buitentemperatuur volgens de warmtepomp (P1P2-bus) — bron `daikin-metrics.service` (MQTT → VM, elke 10 s, cache `/var/lib/daikin-price/metrics-cache.json`) |
| `daikin_lwt_c`, `daikin_return_c`, `daikin_hp2gas_c`, `daikin_delta_t` | aanvoer (R2T), retour (R4T), water naar de ketel (R1T) en het verschil aanvoer−retour |
| `daikin_lwt_setpoint_c`, `daikin_lwt_setpoint_add_c` | doel-aanvoertemperatuur hoofd- en extra zone |
| `daikin_gasboiler_active`, `daikin_defrost_active`, `daikin_preferential_mode`, `daikin_altherma_on`, `daikin_quiet_active`, `daikin_quiet_level` | 0/1-signalen: ketel actief, defrost, preferent-laagtariefstand, unit aan, quiet mode + niveau |
| `daikin_room_c`, `daikin_room_wall_c`, `daikin_dhw_setpoint_c` | kamer/display-meting, wandthermostaat, tapwater-setpoint |
| `daikin_elec_counter`, `daikin_elec_counter_heating`, `daikin_consumption_heatpump` | elektriciteitstellers van de Daikin zelf (eenheid = unit-teller, niet kWh) + het verbruikssaldo van de warmtepomp |
| `daikin_cop_lifetime`, `daikin_cop_realtime` | COP die de Daikin zelf bijhoudt (levensduur 2,93 bij de eerste meting); realtime is 0 zolang de pomp stil staat (`M/1/Flow` = 0) en volgt bij bedrijf de gemeten flow (~15 l/min, COP 3,3-4,0 bij 35-40 °C aanvoer) |
| `daikin_baseline_*` | dag-geankerd (middernacht + 30 min): warmte pomp/ketel, gas-m³, kosten (pomp = gemeten 5-min vermogen × uurprijs, ketel = m³ × gasprijs), €/kWh warmte per bron, ketelwarmte bij vraag > 7 kW (capaciteit) vs daaronder (prijsgestuurd), pomp-/ketelminuten — bron `hermes/scripts/daikin_baseline.py` (cron 00:15, CSV `/var/lib/daikin-price/baseline.csv`) |
| `daikin_fuel_price_eur`, `daikin_el_tariff_eur`, `daikin_hour_price_eur`, `daikin_omslag_target`, `daikin_deviation_target` | de prijsbrug: geschreven brandstofprijs, actief stroomtarief van de manager, NextEnergy-uurprijs, de gekozen omslag-COP en de ingestelde stooklijn-deviatie in K (uit `/var/lib/daikin-price/status.json`) |
| `daikin_heat_dhw_kwh_today`, `daikin_dhw_minutes_today`, `daikin_dhw_boiler_minutes_today`, `daikin_heat_dhw_share_pct` | tapwater als eigen bron in de warmtebalans (sinds 27-11-2026): warmte tijdens tapwatervraag, minuten tapwatervraag en hoeveel daarvan met de ketel ging |

De brandstofprijs die de brug schrijft volgt sinds 28-11-2026 een **exacte formule** in plaats van drie dagtypes: `brandstof = stroomtarief_van_de_manager × 0,225 ÷ uurprijs`. De manager vergelijkt zijn gemeten COP met `stroomtarief ÷ brandstofprijs`, dus die verhouding is dan precies het economische omslagpunt van dat uur (`uurprijs ÷ 0,225`), zonder drempels of aannames. De 0,225 is 2,05 €/m³ ÷ 9,77 kWh/m³ ÷ 92% ketelrendement (sinds 03-12-2026; zonder het rendement leek gas ~8% te goedkoop). De impliciete omslag is geklemd op 1,15–6,0 en de brandstofprijs op 0,05–0,50 €/kWh; die bovengrens van 3,5 klemde op dure dagen de formule zelf af (bij uurprijzen boven ~0,72 € ligt het kantelpunt hoger en liep de pomp door terwijl gas goedkoper was) en is daarom naar 6,0 gezet. De oude dagtypes (1,6 / 1,9 / 2,4 op basis van P30/P70) faalden op vlakke dagen: bij uurprijzen van 0,33-0,40 werd bijna elk uur "duur" en stond de omslag op 2,4 terwijl het echte kantelpunt 1,5-1,8 was — de ketel sprong dan onnodig bij. `daikin_omslag_target` toont de impliciete omslag, `kind` in `status.json` is nu alleen nog informatie (relatief dagtype).
| `forecast_weather_age_s` | leeftijd van de weer-cache (stagneert bij Open-Meteo/ipinfo-fout; poller back-offt 10 min en serveert dan de cache van vandaag) |
| `energy_books_since_ts` | epoch the books started (2026-11-04) |

## Verwarming "Voorspelling" (dashboard `verwarming`, sinds 2026-11-10)

Per uur 00-24 van vandaag de goedkoopste warmtebron. Model (constanten staan
in de queries en kunnen daar aangepast):

- Stroom: `€/kWh warmte = uurprijs ÷ COP(T)`, `COP = max(1,5; 2,2 + 0,10·T_buiten)` — anker 2,2 bij 0 °C: radiatoren met hoge watertemperatuur (Robert, 10-11-2026; eerdere 3,2-aanname gaf een te optimistische streep). Drempel vandaag: stroom wint bij uurprijs < 0,218 × COP.
- Gas: `€/kWh warmte = gastarief ÷ (9,77 kWh/m³ × 0,95 rendement cv-ketel)` = 0,1024 × €/m³ (gastarief geldt per kalenderdag; NextEnergy zet het om ±06:00).
- Warmtevraag (huiskamer, 2 convectorputten): stooklijst `18 °C 07:00-22:00 / 15 °C 22:00-07:00`, verliesfactor `0,05 kW/K` per °C onder de setpoint — setpoint als query-blokken via `timestamp()` sinds NL-midnacht (grenzen 25200/79200 s, CET). Schaal de factor naar je kamer; de gas-vs-stroomdrempel (per kWh) verandert er niet door.
- Keuze-serie: `1 - clamp_max(floor(stroom€/u ÷ gas€/u), 1)` = 1 = stroom. MetricsQL heeft geen `bool`-modifier — deze vallende-vorm is de stapelvervanger (geverifieerd 10-11-2026). De 0/1-staven staan op de €-as: kosten-as vast `0-0,50 €` (Robert) zodat de staven tegen de bovenrand lopen i.p.v. de as op te blazen; de temp-aan de rechteras heeft een eigen min/max (-10/15), anders erft die de €-limiet.
- Suggestieserie is elementgewijs: temp/prijs/gas zijn alle uur-geankerd `[1h]`-last_over_time → full-slot op élke grafana-step (300-1800 s). Één randartefact: het slot op exact 24:00 is leeg (uur 0-23 bestaan, geen uur-24-sample) — cosmetisch aan de rechterrand.
- **Duplicate-tie gotcha (10-11-2026)**: bij gelijke timestamps kiest VM's `last_over_time` de OUDSTE sample — een her-gepushte ankerwaarde met een gewijzigde waarde (weather-refresh, gaswissel 06:00) zou dus nóóit doorzetten. Fix in poller v4.1: bij waardeverandering eerst het héle series via `delete_series` verwijderen, dan opnieuw ankeren (boeken-pattern); opnieuw ingevoerde samples kunnen kort vóór de daadwerkelijke cleanup worden gedropt — overgangsvenstertje uiteindelijk-consistent. Manual import-probes via het import-API gaven 204 maar duikelen soms niet zichtbaar op in queries (rollup-result-cache) — verifieer altijd via de poller-cyclus zelf.

## Savings bookkeeping (Besparing dashboard, since 2026-11-04)

The poller keeps cumulative kWh/€ books (`/var/lib/energy-poller/state.json`, systemd `StateDirectory` — survives restarts and rebuilds). Assumptions, deliberately explicit:

1. **Discharge value** = delivered kWh × the hourly all-in price (zero-export regime: the delivered kWh replaces a purchase at that hour's price). Correct counterfactual for arbitrage under saldering.
2. **Charge cost** = kWh into the AC port × that hour's price. Round-trip losses enter automatically (charged kWh includes them). DC panel input into the Zendure bypasses the meter and is booked as free energy — shows up as saving inside the battery numbers, not the PV panel.
3. **PV value** = SolarEdge generation (via Homey) × hourly price — valid while saldering lasts; the definition changes when saldering ends (2027). Surplus-AC-charging is booked at the hour price, which *understates* battery savings slightly (that energy would have been exported ≈ same value under saldering).
4. **Wear is not included.** Rough reference if you want to subtract it: AB-series pack ≈ €433 / ~3 kWh / 6000 cycles ≈ €0.02–0.03 per delivered kWh.
5. Stale prices (> 90 min or wrong day) → kWh counters keep running, € counters pause (no wrong-hour pricing enters the books). Gaps > 40 s (restarts/downtime) are skipped, never extrapolated.

"Netto besparing (accu)" = `increase(battery_discharge_eur[$__range]) − increase(battery_charge_eur[$__range])` — cross-check any range against the NextEnergy verbruik page before trusting a policy decision to it.

Electricity-cost books (poller v3): `purchase_eur` and `export_eur` price the P1's own cumulative kWh counter deltas at the hour's all-in rate — exact, gap-immune, and reset-skip (deltas ≥ 100 kWh are treated as counter glitches and never booked). The Live dashboard's "Stroomkosten (vandaag)" panel shows both (`inkoop €/u` and the saldering-style net `inkoop − export €/u`) with its own midnight anchor (`timeFrom now/d`), independent of the dashboard's 6 h range. Saldering nets monthly, so the hourly net line is an approximation of the settlement, while the `inkoop` line is the exact gross purchase.

## Gotchas

- **vm_delete_series must POST** (fixed 13-11-2026): VM's `/api/v1/admin/tsdb/delete_series` rejects urllib's implicit GET with 405 — the poller's re-anchor path (gas rate, forecast generation) then loops every tick, `last_over_time` ties freeze the forecast at the midnight generation (duplicate-tie rule: oldest wins) and the Verwarming temperature line goes stale. Fix: send the `match[]` filter as a POST body (`application/x-www-form-urlencoded`); verified by the "forecast re-anchored" / "gas rate anchored fresh" journal lines right after the restart.

- **VictoriaMetrics on NFS is a watch item**: VM's docs are lukewarm on network filesystems; NFS won because it's the standing data-home convention and the write rate is tiny (~5 samples/s). If VM ever logs NFS I/O errors, move `vm-data` to a local volume and back up with its snapshot API.
- `grafana` + `victoria-metrics` float on `:latest` → daily image-update timer applies upgrades (VM storage auto-migrates backward-compatibly).
- `house_load_w` is an identity-derivation, not a meter — if Homey (PV) is stale, the number is stale too.
- Homey outage 06/07-11-2026 (post-mortem): the hub invalidated its session ~14:40 on 06-11; the exporter's heal path called a bare `homey` (not on the unit's PATH) whose `FileNotFoundError` was swallowed — so the CLI re-auth NEVER ran and the stale snapshot re-served forever. Outcome: `pv_power_w` flat at 520 W for ~16 h → poller v3 pushed it straight into `pv_kwh`/`pv_eur` (+8.39 kWh / +€3.97 fictitious). Repaired 07-11 on Robert's OK: `state.json` corrected (pv_kwh → 7.570, pv_eur → 3.050), `pv_kwh`/`pv_eur` series deleted and re-seeded by the poller — verified live (`pv_kwh = 7.57`, `pv_eur = 3.05`; the flat 520 power-line block of 06-11 remains in history by design). Exporter v4 also writes `stale`/`error` on EVERY body now (`stale:false` + `error:null` when healthy — the keys were absent on success before, defeating keyword monitors); Kuma monitor #23 "Homey energy stale" (keyword `'"stale":false'`) watches the drift and alerts via Telegram + webhook. Two hardenings landed: (1) poller refuses stale/error `energy.json` snapshots (gap instead of frozen value — books stay clean); (2) exporter logs the REAL cause per failure transition (`down: HTTP 401/…`), heals with the ABSOLUTE CLI path (`/home/rkruit/.npm-global/bin/homey`) inside a guard, and logs `heal: exit=… → token refreshed` / `recovered after: …`. Self-heal verified live 07-11: 401 → heal → recovered within ~70 s.
- Price metric `nextenergy_price_eur` carries the *today* cache AND, once the app publishes (±16:00), the next day's 24 anchors stamped on the next day's slot space (poller v4.2, 15-11-2026); the controller refreshes it hourly (+2 min) with ONE app login followed by three day-queries (yesterday, today, tomorrow). Tomorrow's hourly prices ALSO live in their own label series (`nextenergy_price_tomorrow_hour`, the morgen bars table): the controller caches them to `prices-tomorrow.json` whenever the app already publishes the next day and the poller pushes them date-gated; before publication both the morgen slots and `controller_*_threshold_tomorrow_eur` are simply empty (no-data is normal there, not a fault). The morgen-drempels follow the LIVE law constants read from `zendure_follow.py` at scrape time — a constants edit alone triggers delete+re-anchor via the generation guard.
- SolarEdge is read **via Homey** (inverter app in Homey). Inverter-local Modbus TCP is disabled in the SetApp settings (checked 2026-11-04, no port 1502 on the IoT LAN) — enabling it would only be needed for direct 1–5 s inverter data.