"""Chart releases for an Open WebUI version: `helm search repo open-webui/open-webui --versions -o json | python3 chart_versions.py v0.12.3`.

Charts lag upstream releases, so this lists every chart of the same minor version
(the image tag is overridden in values.yaml anyway) plus the newest chart overall.
"""

import json
import sys

to = sys.argv[1].lstrip("v")
minor = ".".join(to.split(".")[:2])
rows = json.load(sys.stdin)
same = [
    r for r in rows if r["app_version"].lstrip("v").startswith(minor + ".") or r["app_version"].lstrip("v") == minor
]
for r in same:
    exact = "  <- exact match" if r["app_version"].lstrip("v") == to else ""
    print(f"{r['version']}\tappVersion {r['app_version']}{exact}")
if not same:
    print(f"no chart release for {minor}.x yet")
if rows:
    print(f"newest chart: {rows[0]['version']} (appVersion {rows[0]['app_version']})")
