"""Dispara a rotina diária do ambiente de staging pela rota interna protegida."""
import os
import json
import urllib.request
import urllib.error

base = os.environ["STAGING_APP_URL"].rstrip("/")
token = os.environ["DAILY_CAPTURE_TOKEN"]
request = urllib.request.Request(
    base + "/internal/scheduler/daily-capture", data=b"{}", method="POST",
    headers={"Content-Type": "application/json", "X-Daily-Capture-Token": token}
)
try:
    with urllib.request.urlopen(request, timeout=180) as response:
        payload = response.read().decode("utf-8")
        print(payload)
        result = json.loads(payload)
        if not result.get("ok"):
            raise SystemExit(1)
except urllib.error.HTTPError as exc:
    print("Scheduler HTTP error:", exc.code, exc.read().decode("utf-8", "replace")[:1000])
    raise SystemExit(1)
