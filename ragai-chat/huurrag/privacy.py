"""Question logging with PII redaction (docs/DECISIONS.md, D5).

Modes (HUURRAG_LOG_MODE):
  off       nothing is written
  metadata  only non-content metadata (language, role, retrieved/cited ids, metrics)
  redacted  metadata + question/answer text after PII redaction   (default)
Raw, unredacted user text is never written to disk. Logs older than the retention
period are deleted by `purge_old_logs` (run on every start and via `main.py purge-logs`).
"""
from __future__ import annotations

import datetime as dt
import json
import re
import uuid

from .config import SETTINGS, Settings

_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}\s?(?:[A-Z0-9]{4}\s?){2,7}[A-Z0-9]{1,4}\b")),
    ("PHONE", re.compile(r"(?<!\d)(?:\+31|0031|0)\s?(?:[1-9](?:[\s-]?\d){8})(?!\d)")),
    ("POSTCODE", re.compile(r"\b[1-9]\d{3}\s?(?!SA|SD|SS)[A-Z]{2}\b")),
    ("BSN", re.compile(r"(?<!\d)\d{9}(?!\d)")),
    # street + house number, e.g. "Kerkstraat 12a", "Lange Voorhout 3"
    ("ADDRESS", re.compile(
        r"\b[A-Z][a-z]+(?:\s[A-Z][a-z]+)*(?:straat|laan|weg|plein|gracht|kade|singel|dijk|"
        r"steeg|hof|park|dreef|pad|markt)\s+\d+\s?[a-zA-Z]?\b")),
]


# Names after common self-introductions ("my name is X", "ik heet X").
_NAME = re.compile(r"(?<![\w])((?i:my name is|i am|i'm|ik heet|mijn naam is|ik ben)\s+)"
                   r"([A-Z][a-z]+(?:\s(?:van|de|der|den|ter)?\s?[A-Z][a-z]+)*)")


def redact(text: str) -> str:
    """Best-effort PII removal. Regex redaction is not perfect, which is why redacted logs
    are still treated as personal data (restricted access, limited retention)."""
    for label, pat in _PATTERNS:
        text = pat.sub(f"[{label}]", text)
    return _NAME.sub(lambda m: m.group(1) + "[NAME]", text)


def new_session_id() -> str:
    """Random id, not derived from any user attribute; links turns of one chat only."""
    return uuid.uuid4().hex[:12]


def log_interaction(record: dict, settings: Settings = SETTINGS) -> None:
    mode = settings.log_mode
    if mode == "off":
        return
    rec = dict(record)
    rec["ts"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    if mode == "metadata":
        rec.pop("question", None)
        rec.pop("answer", None)
    else:
        for key in ("question", "answer"):
            if key in rec and rec[key]:
                rec[key] = redact(rec[key])
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    path = settings.log_dir / f"{dt.date.today().isoformat()}.jsonl"
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def purge_old_logs(settings: Settings = SETTINGS) -> int:
    if not settings.log_dir.exists():
        return 0
    cutoff = dt.date.today() - dt.timedelta(days=settings.log_retention_days)
    n = 0
    for f in settings.log_dir.glob("*.jsonl"):
        try:
            if dt.date.fromisoformat(f.stem) < cutoff:
                f.unlink()
                n += 1
        except ValueError:
            continue
    return n
