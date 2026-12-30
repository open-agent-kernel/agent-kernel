"""The container. It pretends to hold a call: it protects its own task, renews that, then clears it.

Terraform passes this file to a stock Python image as `python -u -c <file>`, so no image is built.
Every line it prints is JSON; `run_test.py` reads the lines back from CloudWatch.
"""

import json
import os
import signal
import sys
import time
import urllib.error
import urllib.request

STATE_URL = os.environ["ECS_AGENT_URI"] + "/task-protection/v1/state"
CALL_DELAY = float(os.environ["CALL_DELAY_SECONDS"])  # idle time before the pretend call
CALL_SECONDS = float(os.environ["CALL_SECONDS"])  # 0: this task never holds a call
RENEW_SECONDS = float(os.environ.get("RENEW_SECONDS", "20"))
EXPIRES_MINUTES = int(os.environ.get("EXPIRES_MINUTES", "5"))


def log(event, **fields):
    print(json.dumps({"t": time.time(), "event": event, **fields}), flush=True)


def set_protection(enabled):
    """Ask ECS, and return its whole answer. A refusal may come with any HTTP status."""
    body = {"ProtectionEnabled": enabled}
    if enabled:
        body["ExpiresInMinutes"] = EXPIRES_MINUTES
    request = urllib.request.Request(STATE_URL, json.dumps(body).encode(), {"Content-Type": "application/json"}, method="PUT")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        text = error.read().decode(errors="replace")
        try:
            return json.loads(text)
        except ValueError:
            return {"error": {"Code": f"HTTP_{error.code}", "Message": text}}
    except Exception as error:
        return {"error": {"Code": type(error).__name__, "Message": str(error)}}


def on_sigterm(*_):
    log("sigterm")
    sys.exit(0)


signal.signal(signal.SIGTERM, on_sigterm)
log("started")
time.sleep(CALL_DELAY)
if CALL_SECONDS:
    log("call_start")
    end = time.monotonic() + CALL_SECONDS
    while (left := end - time.monotonic()) > 0:
        log("protect", answer=set_protection(True))
        time.sleep(min(RENEW_SECONDS, left))
    log("call_end")
    log("clear", answer=set_protection(False))
while True:
    time.sleep(1)
