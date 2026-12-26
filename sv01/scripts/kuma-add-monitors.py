#!/usr/bin/env python3
"""Uptime Kuma v2 headless monitor-set (idempotent).

Run: ~/.hermes/venvs/monitoring/bin/python scripts/kuma-add-monitors.py
Creds: /srv/sv01-secrets/kuma-admin.env (KUMA_ADMIN_USER / KUMA_ADMIN_PASSWORD).
v2.5.x socket-API: setup = tuple-args, login = dict, add = (monitor,).
Verplicht in elke monitor-payload: conditions: [] + accepted_statuscodes.
sv02 bewust NIET in de set; alleen uitbreiden op Roberts verzoek.
"""
import json
import random, re, string
import subprocess, sys, time
import socketio

COMMON = {
    "interval": 60, "maxretries": 3, "retryInterval": 60,
    "accepted_statuscodes": ["200-299"], "ignoreTls": True,
    "conditions": [],
}

MONITORS = [
    dict(COMMON, type="http", name="Todo-app", url="https://todo.oostrandpark.com/healthz"),
    dict(COMMON, type="http", name="Beszel hub", url="https://beszel.oostrandpark.com/"),
    dict(COMMON, type="http", name="Docs site", url="https://docs.oostrandpark.com/"),
    # Log-zoeker (29-11-2026): loopback-only, dus een host-net check zoals
    # Kuma zelf ook draait.
    dict(COMMON, type="keyword", name="VictoriaLogs", url="http://127.0.0.1:9428/health",
         keyword="OK"),
    # Metrics-store (11-12-2026): had als enige datastore geen monitor; /health
    # antwoordt "OK" op 127.0.0.1:8428 (loopback-only, Kuma draait host-net).
    dict(COMMON, type="http", name="VictoriaMetrics", url="http://127.0.0.1:8428/health"),
    # ntfy (26-12-2026): push-server voor de alerts. Loopback-URL, geen DNS/cert
    # nodig — de publieke route https://ntfy.oostrandpark.com is voor de app.
    dict(COMMON, type="http", name="ntfy", url="http://127.0.0.1:8085/v1/health"),
    # Matrix (27-12-2026): gesloten homeserver voor de agent-chat. LAN-only DNS,
    # dus deze twee pas draaien ná Robert's unbound-entries; Synapse antwoordt
    # anoniem op /health, Element staat achter Authelia (302 = route up).
    dict(COMMON, type="http", name="Matrix Synapse", url="https://matrix.oostrandpark.com/health"),
    dict(COMMON, type="http", name="Element Web", url="https://element.oostrandpark.com/",
         accepted_statuscodes=["200-299", "302-302"]),
    dict(COMMON, type="http", name="Homepage", url="https://homepage.oostrandpark.com/"),
    # create AFTER Robert's unbound entry for the hostname (Kuma resolves
    # via unbound; runs only when the script below is executed on purpose)
    dict(COMMON, type="http", name="Grafana UI", url="https://grafana.oostrandpark.com/"),
    # Frigate: Authelia-gate + eigen login -> anonieme GET / is een 302;
    # bewijst alleen dat de route up is (detectie-check: docker exec curl
    # 127.0.0.1:5000/stats — zie docs/services/frigate.md).
    # Draaien pas ná Robert's unbound-entry voor frigate.oostrandpark.com.
    dict(COMMON, type="http", name="Frigate UI", url="https://frigate.oostrandpark.com/",
         accepted_statuscodes=["200-299", "302-302"]),
    dict(COMMON, type="http", name="IT-Tools", url="https://tools.oostrandpark.com/"),
    # Ansible Vault tool (01-12-2026): /health antwoordt anoniem via de
    # XFF-bypass (192.168.1.10); 302-tolerant mocht de bypass ooit wijzigen.
    dict(COMMON, type="http", name="Ansible Vault", url="https://vault.oostrandpark.com/health",
         accepted_statuscodes=["200-299", "302-302"]),
    # n8n (08-12-2026): editor zit achter Authelia (anonieme GET / = 302);
    # /webhook/* is SSO-vrij, dus deze monitor test bewust de UI-route.
    dict(COMMON, type="http", name="n8n", url="https://n8n.oostrandpark.com/",
         accepted_statuscodes=["200-299", "302-302"]),
    # Hermes Webapp (15-12-2026): Desktop-workspace in de browser, geserveerd door
    # de host-gateway op 172.18.0.1:9120 achter de Caddy-route. Kuma draait host-net
    # en komt vanaf 192.168.1.10 binnen = Authelia-XFF-bypass, dus deze check meet
    # de Caddy-route PLUS de gateway-listener (anoniem = 302 naar de Webapp-login).
    dict(COMMON, type="http", name="Hermes Webapp", url="https://hermes.oostrandpark.com/",
         accepted_statuscodes=["200-299", "302-302"]),
    dict(COMMON, type="http", name="Authelia", url="https://auth.oostrandpark.com/api/health"),
    dict(COMMON, type="http", name="GitHub webhook (hooks)", url="https://hooks.oostrandpark.com/"),
    dict(COMMON, type="http", name="Uptime Kuma", url="http://127.0.0.1:3001/",
         accepted_statuscodes=["200-299", "302-302"]),
    dict(COMMON, type="http", name="Hindsight API", url="http://127.0.0.1:9177/health",
         keyword="healthy"),
    dict(COMMON, type="http", name="Ollama", url="http://127.0.0.1:11434/"),
    dict(COMMON, type="port", name="PostgreSQL (pg0)", hostname="127.0.0.1", port=5432),
    dict(COMMON, type="port", name="WAHA (WhatsApp bridge)", hostname="127.0.0.1", port=3000),
    dict(COMMON, type="port", name="Mosquitto MQTT", hostname="192.168.1.10", port=1883),
    dict(COMMON, type="port", name="MystNodes UI (dVPN node)", hostname="192.168.1.10", port=4449),
    # Kuma v2: keyword-matching ONLY runs on type "keyword" — on type "http"
    # the keyword field is serialized but ignored (server/model/monitor.js:688).
    dict(COMMON, type="keyword", name="Homey energy export", url="http://192.168.1.10:8890/energy.json",
         keyword="consumed_w"),
    dict(COMMON, type="keyword", name="Zendure regelaar", url="http://192.168.1.10:8891/status.json",
         retryInterval=30, keyword='"last_error":""'),
    # stale-drift watch: the exporter v4 writes '"stale":false' on EVERY body
    # (healthy: stale:false+error:null; any failure shape: stale:true) — a
    # keyword monitor on it catches a hub-session freeze (2026-11-07 520 W PV
    # lesson) that the body-level 'consumed_w' monitor cannot see
    dict(COMMON, type="keyword", name="Homey energy stale", url="http://192.168.1.10:8890/energy.json",
         keyword='"stale":false'),
    dict(COMMON, type="ping", name="Homey Pro (hub)", hostname="192.168.68.188"),  # ethernet
    # P1P2MQTT bridge (Daikin warmtepomp, added 23-11-2026). HTTP-only check:
    # the bridge serves the firmware-update page on port 80; there is no
    # health endpoint, but a 200 proves WiFi + ESP alive. Bus health itself is
    # covered by the P1P2/L/... "online" MQTT topic (not monitorable by Kuma).
    dict(COMMON, type="http", name="P1P2MQTT bridge (Daikin)", url="http://192.168.68.82/"),
    # ------------------------------------------------------------------
    # Dead-man's switches (26-11-2026, Robert): Kuma bewaakt de sites en de
    # poorten, maar niets bewaakte de bewakers. Deze twee monitors worden door
    # de scripts ZELF gepusht; stilte is het alarm.
    #   back-up  : dagelijks 03:30 -> 1 u interval x 26 = alarm na ~26 uur
    #   prijsbrug: schrijft elke 5 min -> 5 min x 12 = alarm na ~1 uur
    # De pushtoken wordt door Kuma bij het aanmaken gegenereerd; hij staat na
    # de run in /srv/sv01-secrets/kuma-push.env (zie kuma_push_tokens.py).
    # interval 86400 + 1 retry van 1 uur: de back-up loopt één keer per dag, dus
    # een uur tolerantie en alarm ~25 uur na de laatste ping. (Stond op 3600/26 →
    # de monitor hing 23 uur per dag op 'pending' en gaf 4% 24h-uptime.)
    dict(COMMON, type="push", name="Hermes back-up", interval=86400, maxretries=1,
         retryInterval=3600,
         description="Elke nacht 03:30 een versleuteld archief. Geen ping binnen ~26 uur = back-up stilgevallen."),
    dict(COMMON, type="push", name="Daikin prijsbrug", interval=300, maxretries=12,
         retryInterval=300,
         description="daikin_price_bridge.py draait elke 5 minuten. Geen ping binnen ~1 uur = brug staat stil."),
    # SSD-health (29-11-2026, Robert): ssd-health.sh leest dagelijks SMART en
    # pusht levensduur/wear. Stilte = check loopt niet (2x24 u tolerantie);
    # de drempel zelf komt als status=down binnen, dus geen aparte monitor.
    dict(COMMON, type="push", name="SSD health", interval=86400, maxretries=2,
         retryInterval=3600,
         description="ssd-health.sh pusht dagelijks ~04:40 de SMART-levensduur van /dev/sda. "
                     "Geen ping binnen ~2 dagen = de check staat stil; status=down = drempel gehaald."),
]


def read_env_file(path):
    out = subprocess.run(["sudo", "cat", path], capture_output=True, text=True).stdout
    d = {}
    for line in out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            d[k.strip()] = v.strip()
    return d


def fetch_monitors(sio, wait=2.5):
    box = {}
    @sio.on("monitorList")
    def _on(data):
        box.update(data or {})
    sio.emit("getMonitorList")
    time.sleep(wait)
    return box


def fetch_notifications(sio, wait=2.5):
    """Notificatielijst via login-push-event (getNotifications ack't in 2.5.9 niet).

    Let op 2.5.9-shape: top-level heeft id/name maar type zit IN de
    JSON-string 'config' — die hier meegeparseerd als config_parsed."""
    out = []
    @sio.on("notificationList")
    def _on(data):
        out.append(data)
    sio.emit("getNotifications")
    time.sleep(wait)
    data = out[-1] if out else []
    res = {}
    for n in (data or []):
        if not isinstance(n, dict):
            continue
        try:
            cfg = json.loads(n.get("config") or "{}")
        except Exception:
            cfg = {}
        if isinstance(cfg, dict):
            n["config_parsed"] = cfg
        res[n.get("id")] = n
    return res


creds = read_env_file("/srv/sv01-secrets/kuma-admin.env")
USER = creds.get("KUMA_ADMIN_USER", "hermes-monitoring")
PWD = creds.get("KUMA_ADMIN_PASSWORD", "")
if not PWD:
    sys.exit("geen wachtwoord in kuma-admin.env")

# WAHA session monitor (2026-11-09): keyword check on GET /api/sessions with
# X-Api-Key header. Session bodies always carry 'status' (WORKING/STARTING/
# FAILED), so keyword 'WORKING' goes DOWN once the session drops — the port
# monitor on :3000 stays green while the session is FAILED (incident 04→09-11:
# 5 days of silently missed daily reports). interval 60 + maxretries 2:
# a ~20 s wrapper-selfheal restart blip must not alarm.
WAHA_SESSION = dict(COMMON, type="keyword", name="WAHA (WhatsApp sessie)",
                    url="http://127.0.0.1:3000/api/sessions",
                    headers=json.dumps(
                        {"X-Api-Key": read_env_file("/srv/sv01-secrets/waha.env").get("WAHA_API_KEY", "")}),
                    keyword="WORKING", maxretries=2)
MONITORS.append(WAHA_SESSION)

sio = socketio.Client()

# De notificationList-push komt ALLEEN direct na login (getNotifications ackt in
# 2.5.9 niet). Zonder listener zag de dedupe dus niets en maakte elke run een
# nieuwe 'Hermes Webhook'-notificatie aan — op 29-11-2026 stonden er 9 naast
# elkaar, dus 9 POSTs (en dus 9 agent-runs) per DOWN. Daarom hier registreren,
# vóór connect.
NOTIF_PUSH = {}


@sio.on("notificationList")
def _on_notification_list(data):
    for n in data or []:
        if isinstance(n, dict) and n.get("id") is not None:
            try:
                n["config_parsed"] = json.loads(n.get("config") or "{}")
            except Exception:
                n["config_parsed"] = {}
            NOTIF_PUSH[n["id"]] = n


@sio.event
def connect():
    print("connected", flush=True)


sio.connect("http://127.0.0.1:3001", wait_timeout=15)
time.sleep(1.0)

try:
    r = sio.call("setup", (USER, PWD), timeout=10)
    print("setup:", r, flush=True)
except socketio.exceptions.TimeoutError:
    print("setup: geen ack (al geinitialiseerd?) — doorgaan naar login", flush=True)

r = sio.call("login", {"username": USER, "password": PWD, "token": None}, timeout=15)
if not (isinstance(r, dict) and r.get("ok")):
    sys.exit(f"login mislukt: {r}")
print("login ok", flush=True)

existing = {m.get("name") for m in fetch_monitors(sio).values()}
for m in MONITORS:
    if m["name"] in existing:
        print(f"skip {m['name']} (bestaat al)", flush=True)
        continue
    try:
        r = sio.call("add", (m,), timeout=15)
        print("add", m["name"], "->", r, flush=True)
    except Exception as ex:
        print("add", m["name"], "ERR", ex, flush=True)

final = fetch_monitors(sio)

# --- notificaties idempotent linken (les: API-monitors krijgen de
#     isDefault-notificatie NIET automatisch mee) ---
# Twee keren: id 1 = Telegram (Hermes Telegram), plus de webhook-notificatie
# 'Hermes Webhook' (POST naar de gateway -> agent-triage-route kuma-alerts).
WEBHOOK_NOTIFICATION = {
    "type": "webhook", "name": "Hermes Webhook",
    "webhookURL": "http://127.0.0.1:8644/webhooks/kuma-alerts",
    "httpMethod": "post", "applyExisting": True, "isDefault": False,
}
notifs = NOTIF_PUSH or fetch_notifications(sio)
wh = next((n for n in notifs.values()
           if (n.get("config_parsed") or {}).get("type") == "webhook"
           and "webhooks/kuma-alerts" in json.dumps(n.get("config_parsed") or {})), None)
if wh is None:
    r = sio.call("addNotification", (WEBHOOK_NOTIFICATION, None), timeout=15)
    print("addNotification webhook ->", r, flush=True)
    nid = r.get("id") if isinstance(r, dict) else None
    if not nid:
        sys.exit("addNotification gaf geen id terug")
else:
    nid = wh["id"]
# ntfy-push (26-12-2026): tweede kanaal naast Telegram. De app op de telefoon
# leest het topic met een access token; de publish-URL is de loopback-poort van
# de ntfy-container (Kuma draait host-net), zodat er geen DNS/cert nodig is.
# Topic + token staan buiten git in /srv/sv01-secrets/ntfy.env.
NTFY_ENV = "/srv/sv01-secrets/ntfy.env"
ntfy_id = None
try:
    nenv = read_env_file(NTFY_ENV)
    NTFY_NOTIFICATION = {
        "type": "ntfy", "name": "ntfy sv01",
        "ntfyserverurl": "http://127.0.0.1:8085",
        "ntfytopic": nenv.get("NTFY_TOPIC", ""),
        "ntfyPriority": 4, "ntfyPriorityDown": 5,
        "ntfyAuthenticationMethod": "accessToken",
        "ntfyaccesstoken": nenv.get("NTFY_TOKEN", ""),
        "ntfyUseTemplate": False, "applyExisting": False, "isDefault": False,
    }
    if NTFY_NOTIFICATION["ntfytopic"] and NTFY_NOTIFICATION["ntfyaccesstoken"]:
        cur = next((n for n in notifs.values() if n.get("name") == "ntfy sv01"), None)
        if cur is None:
            r = sio.call("addNotification", (NTFY_NOTIFICATION, None), timeout=15)
            print("addNotification ntfy ->", r, flush=True)
            ntfy_id = r.get("id") if isinstance(r, dict) else None
        else:
            ntfy_id = cur["id"]
except Exception as ex:  # geen ntfy.env = Telegram-only, script mag niet stuk
    print("ntfy-notificatie overgeslagen:", ex, flush=True)

LINKED_NOTIFS = {str(nid): True}
if ntfy_id:
    LINKED_NOTIFS[str(ntfy_id)] = True
# Telegram (id 1) is er op 26-12-2026 bewust UIT: ntfy id 13 neemt het over.
# De notificatie blijft bestaan (dormant) — terugzetten = "1" weer in deze set
# en één run.
print("link-notificaties:", sorted(LINKED_NOTIFS), flush=True)

for mname in [m["name"] for m in MONITORS]:
    mon = next((v for v in final.values() if v.get("name") == mname), None)
    if mon is None:
        print(f"notif {mname}: monitor ontbreekt", flush=True)
        continue
    raw = mon.get("notificationIDList")
    lst = raw if isinstance(raw, dict) else (json.loads(raw) if isinstance(raw, str) and raw.strip() else {})
    need = [k for k in LINKED_NOTIFS if not lst.get(k)]
    if not need:
        continue
    for k in need:
        lst[k] = True
    mon["notificationIDList"] = lst  # dict — editMonitor verwacht géén json-string
    try:
        r = sio.call("editMonitor", (mon,), timeout=15)
        print("notif link", mname, "->", r, flush=True)
    except Exception as ex:
        print("notif link", mname, "ERR", ex, flush=True)

# --- pushtokens voor push-monitors -------------------------------------
# Kuma genereert de pushToken NIET bij een API-add (de UI doet dat
# client-side); zonder token is een push-monitor dood. Hier idempotent
# zetten + de ping-URL wegschrijven naar /srv/sv01-secrets/kuma-push.env
# (buiten git, root:rkruit 640). Bestaande tokens worden nooit overschreven.
PUSH_ENV = "/srv/sv01-secrets/kuma-push.env"


def _token(n=32):
    return "".join(random.choice(string.ascii_letters + string.digits) for _ in range(n))


for m in MONITORS:
    if m.get("type") != "push":
        continue
    mon = next((v for v in final.values() if v.get("name") == m["name"]), None)
    if mon is None:
        continue
    try:
        g = sio.call("getMonitor", (mon["id"],), timeout=10)
        push_token = ((g or {}).get("monitor") or {}).get("pushToken") if isinstance(g, dict) else None
    except Exception as ex:
        print("getMonitor", m["name"], "ERR", ex, flush=True)
        continue
    if push_token:
        continue  # al voorzien — nooit roteren vanaf hier
    tok = _token()
    mon["pushToken"] = tok
    try:
        r = sio.call("editMonitor", (mon,), timeout=15)
    except Exception as ex:
        print("pushToken", m["name"], "ERR", ex, flush=True)
        continue
    print("pushToken", m["name"], "->", r, flush=True)
    key = "KUMA_PUSH_" + re.sub(r"[^A-Za-z0-9]+", "_", m["name"].upper()).strip("_") + "_URL"
    line = f'{key}="http://127.0.0.1:3001/api/push/{tok}?status=up&msg=OK&ping="\n'
    subprocess.run(["sudo", "tee", "-a", PUSH_ENV], input=line, text=True, capture_output=True)
    print("  ping-URL opgeslagen in", PUSH_ENV, "als", key, flush=True)

print("--- monitors:", sorted(final.keys()) if final else "(leeg)", flush=True)
sio.disconnect()
