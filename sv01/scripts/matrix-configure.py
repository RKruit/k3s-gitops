#!/usr/bin/env python3
"""Zet een gegenereerde Synapse-homeserver.yaml om naar de sv01-vorm.

Idempotent: leest de yaml, past alleen deze sleutels aan en schrijft terug.
De secrets (macaroon/form/registration/signing key) blijven staan zoals
`generate` ze maakte.

Gebruik: matrix-configure.py [pad naar homeserver.yaml]   (default /data/homeserver.yaml)

Waarom een script en geen handmatige edit: de yaml leeft in het NFS-datavolume
(buiten git, want hij bevat secrets). Zo is de configuratie reproduceerbaar
zonder de secrets in de repo te zetten.
"""
import os
import sys

import yaml

CONFIG = sys.argv[1] if len(sys.argv) > 1 else "/data/homeserver.yaml"
SECRETS = os.environ.get("MATRIX_ENV", "/srv/sv01-secrets/matrix.env")
PUBLIC_URL = os.environ.get("MATRIX_PUBLIC_URL", "https://matrix.oostrandpark.com/")
DB_HOST = os.environ.get("MATRIX_DB_HOST", "matrix-postgres")


def read_env(path):
    out = {}
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k] = v
    return out


secrets = read_env(SECRETS)
with open(CONFIG) as fh:
    cfg = yaml.safe_load(fh)

cfg["database"] = {
    "name": "psycopg2",
    "args": {
        "host": DB_HOST,
        "database": secrets["POSTGRES_DB"],
        "user": secrets["POSTGRES_USER"],
        "password": secrets["POSTGRES_PASSWORD"],
        "cp_min": 1,
        "cp_max": 5,
    },
}
cfg["public_baseurl"] = PUBLIC_URL
# Synapse serveert zelf /.well-known/matrix/client op de listener, zodat
# Element X genoeg heeft aan de kale hostname.
cfg["serve_server_wellknown"] = True
cfg["enable_registration"] = False
cfg["enable_registration_without_verification"] = False
cfg["allow_guest_access"] = False
# Geen federatie: geen trusted key servers (geen key-lookups naar matrix.org)
# en geen publieke rooms over federatie.
cfg["trusted_key_servers"] = []
cfg["allow_public_rooms_over_federation"] = False
cfg.setdefault("room_invite_state_types", ["m.room.join_rules", "m.room.canonical_alias", "m.room.avatar", "m.room.encryption", "m.room.name", "m.room.create"])
cfg["max_upload_size"] = "50M"
# De image draait als 991:991 en schrijft in /data; geen root nodig.
cfg.setdefault("user_directory", {"enabled": False})

# Federatie-poorten/resources niet aanbieden: alleen client-verkeer.
for listener in cfg.get("listeners", []):
    if listener.get("type") == "http":
        listener["resources"] = [{"names": ["client"], "compress": False}]

with open(CONFIG, "w") as fh:
    yaml.safe_dump(cfg, fh, sort_keys=False, default_flow_style=False)

print(f"{CONFIG} bijgewerkt: postgres={DB_HOST}/{secrets['POSTGRES_DB']} "
      f"baseurl={PUBLIC_URL} federatie=uit registratie=dicht")
