"""Law versioning: fetch, verify, record and check the freshness of the loaded law texts.

Source of truth: the BWB repository behind wetten.overheid.nl. For every law in
config/sources.json we read the official manifest, pick the consolidated version
("toestand") that is in force on the reference date, download it, verify it against
the SHA-512 hash published in the manifest, and record what was loaded in
data/manifest.json. See docs/DECISIONS.md (D1).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field

from .config import SETTINGS, Settings

REPO = "https://repository.officiele-overheidspublicaties.nl/bwb"
USER_AGENT = "huurrag/0.1 (law-text indexer)"


@dataclass
class Expression:
    label: str               # e.g. "2026-10-08_0"
    valid_from: str
    valid_to: str
    visible_from: str
    sha512: str
    filename: str
    size: int = 0


@dataclass
class LoadedLaw:
    bwb_id: str
    title: str
    version: str
    valid_from: str
    valid_to: str
    sha512: str
    source_url: str
    retrieved_at: str
    passages: int = 0
    integrity: str = "verified"   # or "unverified: ..." (see check_integrity)
    upcoming_changes: list[str] = field(default_factory=list)   # future valid_from dates


def _get(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def read_manifest(bwb_id: str) -> list[Expression]:
    root = ET.fromstring(_get(f"{REPO}/{bwb_id}/manifest.xml"))
    out: list[Expression] = []
    for ex in root.findall("expression"):
        md = ex.find("metadata")
        man = ex.find("manifestation[@label='xml']")
        if md is None or man is None:
            continue
        item = man.find("item")
        if item is None or item.get("_deleted") == "true":
            continue
        out.append(Expression(
            label=ex.get("label"),
            valid_from=md.findtext("datum_inwerkingtreding", ""),
            valid_to=md.findtext("einddatum", "9999-12-31"),
            visible_from=md.findtext("zichtdatum_start", ""),
            sha512=(man.findtext("metadata/hashcode") or "").lower(),
            filename=item.get("label"),
            size=int(man.findtext("metadata/size") or 0),
        ))
    return out


def select_expression(exprs: list[Expression], on: dt.date) -> Expression:
    """The version in force on `on`. If a version was republished (corrections,
    suffix _1, _2 ...), the most recently published one wins."""
    day = on.isoformat()
    valid = [e for e in exprs if e.valid_from <= day <= e.valid_to]
    if not valid:
        raise RuntimeError(f"No version in force on {day}")
    return max(valid, key=lambda e: (e.visible_from, e.label))


def check_integrity(data: bytes, ex: Expression) -> str:
    """Compare a downloaded file with the official manifest.

    - hash matches                       -> "verified"
    - hash AND size differ               -> the manifest describes an older rendition of the
                                            file (seen for old expressions): load, but record
                                            and report it as unverified
    - same size, different hash          -> corrupted or tampered: refuse
    """
    if not ex.sha512:
        return "unverified: no hash in manifest"
    if hashlib.sha512(data).hexdigest() == ex.sha512:
        return "verified"
    if ex.size and ex.size != len(data):
        return (f"unverified: manifest out of date (lists {ex.size} bytes, "
                f"server sends {len(data)})")
    raise RuntimeError(f"{ex.filename}: hash mismatch with same size, refusing to load")


def upcoming(exprs: list[Expression], on: dt.date) -> list[str]:
    day = on.isoformat()
    return sorted({e.valid_from for e in exprs if e.valid_from > day})


def update_all(settings: Settings = SETTINGS, on: dt.date | None = None,
               log=print) -> dict:
    """Fetch the in-force version of every configured law and rebuild the index."""
    from .index import build_index           # local import: avoid cycle
    from .parser import parse_bwb_xml

    on = on or dt.date.today()
    settings.sources_dir.mkdir(parents=True, exist_ok=True)
    previous = load_manifest(settings)
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    laws_out: dict[str, dict] = {}
    all_passages = []

    for law in settings.laws():
        bwb = law["bwb_id"]
        exprs = read_manifest(bwb)
        ex = select_expression(exprs, on)
        path = settings.sources_dir / bwb / ex.filename
        url = f"{REPO}/{bwb}/{ex.label}/xml/{ex.filename}"
        if path.exists():
            integrity = check_integrity(path.read_bytes(), ex)
        else:
            data = _get(url, timeout=180)
            integrity = check_integrity(data, ex)        # raises before anything is written
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        if integrity != "verified":
            log(f"  WARNING {law['title']}: {integrity}")
        prev = previous.get("laws", {}).get(bwb, {})
        changed = prev.get("version") != ex.label
        log(f"{law['title']}: version {ex.label} (in force from {ex.valid_from})"
            + (f"  [CHANGED from {prev.get('version')}]" if prev and changed else ""))

        passages = parse_bwb_xml(path, law, ex.label, ex.valid_from)
        all_passages.extend(passages)
        laws_out[bwb] = asdict(LoadedLaw(
            bwb_id=bwb, title=law["title"], version=ex.label, valid_from=ex.valid_from,
            valid_to=ex.valid_to, sha512=ex.sha512, source_url=url, retrieved_at=now,
            passages=len(passages), integrity=integrity, upcoming_changes=upcoming(exprs, on),
        ))
        for d in laws_out[bwb]["upcoming_changes"]:
            log(f"  NOTE: a new version takes effect on {d}")

    build_index(all_passages, settings)
    manifest = {"reference_date": on.isoformat(), "last_checked": now, "laws": laws_out}
    settings.manifest_file.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    log(f"Indexed {len(all_passages)} passages from {len(laws_out)} laws.")
    return manifest


def load_manifest(settings: Settings = SETTINGS) -> dict:
    if not settings.manifest_file.exists():
        return {}
    return json.loads(settings.manifest_file.read_text(encoding="utf-8"))


@dataclass
class Freshness:
    ok: bool                  # False => answers must be blocked
    warnings: list[str]
    note: str                 # human readable "which versions are loaded" line


def check_freshness(settings: Settings = SETTINGS, today: dt.date | None = None) -> Freshness:
    m = load_manifest(settings)
    if not m:
        return Freshness(False, ["No laws loaded. Run `python main.py update`."], "")
    today = today or dt.date.today()
    checked = dt.datetime.fromisoformat(m["last_checked"]).date()
    age = (today - checked).days
    warnings: list[str] = []
    ok = True
    if age > settings.block_after_days:
        ok = False
        warnings.append(f"Law texts were last checked {age} days ago (limit "
                        f"{settings.block_after_days}). Answers are disabled until an update runs.")
    elif age > settings.warn_after_days:
        warnings.append(f"Law texts were last checked {age} days ago; they may be outdated.")
    parts = []
    for law in m["laws"].values():
        if law["valid_to"] < today.isoformat():
            ok = False
            warnings.append(f"{law['title']}: loaded version expired on {law['valid_to']}.")
        for d in law.get("upcoming_changes", []):
            if d > today.isoformat():
                warnings.append(f"{law['title']}: a change takes effect on {d}; this answer "
                                f"uses the version in force from {law['valid_from']}.")
        parts.append(f"{law['title']} (geldend vanaf / in force from {law['valid_from']})")
    note = ("Bronnen / Sources: " + "; ".join(parts)
            + f". Laatst gecontroleerd / last checked: {checked.isoformat()}.")
    return Freshness(ok, warnings, note)
