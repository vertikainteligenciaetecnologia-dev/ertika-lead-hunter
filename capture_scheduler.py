"""Dispara a rotina protegida de captação OSM no serviço web."""
import os
import sys
import urllib.request
import urllib.error

base = os.getenv("CAPTURE_TARGET_URL", "").strip().rstrip("/")
token = os.getenv("OSM_CAPTURE_TOKEN", "").strip()
if not base or not token:
    raise SystemExit("Configure CAPTURE_TARGET_URL e OSM_CAPTURE_TOKEN no cron.")

url = base + "/api/internal/capture/daily"
request = urllib.request.Request(
    url,
    data=b"",
    headers={"X-Capture-Token": token, "User-Agent": "VertikaLeadHunterScheduler/1.0"},
    method="POST",
)
try:
    with urllib.request.urlopen(request, timeout=180) as response:
        body = response.read().decode("utf-8", "replace")
        print("HTTP {}: {}".format(response.status, body[:4000]))
        if response.status >= 300:
            raise SystemExit(1)
except urllib.error.HTTPError as exc:
    print("HTTP {}: {}".format(exc.code, exc.read().decode("utf-8", "replace")[:1000]))
    raise SystemExit(1)
except Exception as exc:
    print("Falha ao executar captação: {}".format(exc))
    raise SystemExit(1)
