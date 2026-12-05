"""Escalation handoff. An escalation is only a promise to the user if something actually receives it, so this
writes a durable case record (queue file) and, when HANDOFF_WEBHOOK_URL is set, POSTs it to the on-call system.
The user is told a human was notified ONLY when the webhook accepted the case."""
import json
import os
import secrets
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .config import ROOT


def _post(url: str, payload: dict, timeout: float = 3.0) -> bool:
    if not url.startswith(("https://", "http://")):
        return False
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:     # noqa: S310 - operator-configured URL
            return 200 <= r.status < 300
    except Exception:
        return False


def request_handoff(cfg: dict, reason: str, urgency: str, question: str | None, config_id: str) -> dict:
    """question must already be de-identified, or None. Returns {case_id, notified}."""
    hc = cfg.get("handoff", {})
    case = {"case_id": "case-" + secrets.token_hex(4), "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "reason": reason, "urgency": urgency, "question": question, "cfg_id": config_id}
    queue = Path(hc.get("queue_path", "./handoff/queue.jsonl"))
    queue = queue if queue.is_absolute() else ROOT / queue
    queue.parent.mkdir(parents=True, exist_ok=True)
    with open(queue, "a", encoding="utf-8") as f:
        f.write(json.dumps(case) + "\n")
    url = os.environ.get(hc.get("webhook_env", "HANDOFF_WEBHOOK_URL"), "")
    return {"case_id": case["case_id"], "notified": bool(url) and _post(url, case)}
