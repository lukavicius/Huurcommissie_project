"""Parse official BWB 'toestand' XML (wetten.overheid.nl) into citable passages.

One passage = one lid (paragraph) of one artikel. Articles without numbered leden
become a single passage with paragraph "". Text is taken verbatim from the XML;
the only change is whitespace normalisation (newlines/indentation from the XML
layout, non-breaking spaces -> spaces), so a quote is always a substring of the
official text as displayed on wetten.overheid.nl.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from .models import Passage

# Elements whose text is never part of the legal text proper.
_SKIP = {"meta-data", "kop", "lidnr", "redactie", "noot", "aanhef", "jcis"}
# Structural containers we record in the breadcrumb.
_STRUCT = {"boek", "titeldeel", "hoofdstuk", "afdeling", "paragraaf", "sub-paragraaf"}


def normalize_ws(text: str) -> str:
    text = text.replace(" ", " ").replace(" ", " ").replace(" ", " ")
    return re.sub(r"\s+", " ", text).strip()


def _text(el: ET.Element) -> str:
    """Verbatim text of an element, skipping metadata, with list items on their own line."""
    parts: list[str] = []

    def walk(e: ET.Element) -> None:
        if e.tag in _SKIP:
            if e.tail:
                parts.append(e.tail)
            return
        if e.tag in ("al", "li") and parts:
            parts.append("\n")
        if e.tag == "li.nr":
            parts.append((e.text or "").strip() + " ")
            if e.tail:
                parts.append(e.tail)
            return
        if e.text:
            parts.append(e.text)
        for child in e:
            walk(child)
        if e.tail:
            parts.append(e.tail)

    for child in el:
        walk(child)
    lines = [normalize_ws(l) for l in "".join(parts).split("\n")]
    lines = [l for l in lines if l]
    # Re-attach list markers ("a.", "1°", "2.") to the text of their item.
    merged: list[str] = []
    for line in lines:
        if merged and re.fullmatch(r"[a-z0-9]{1,4}[.°)]|[•\-–—·*]", merged[-1]):
            merged[-1] = f"{merged[-1]} {line}"
        else:
            merged.append(line)
    return "\n".join(merged)


def _kop_label(el: ET.Element) -> str:
    kop = el.find("kop")
    if kop is None:
        return ""
    bits = [normalize_ws("".join(x.itertext())) for x in kop if x.tag in ("label", "nr", "titel")]
    return " ".join(b for b in bits if b)


def _article_number(el: ET.Element) -> str:
    nr = el.find("kop/nr")
    if nr is not None and nr.text:
        return normalize_ws(nr.text)
    return el.get("label", "").replace("Artikel", "").strip()


def _in_range(number: str, rng: dict | None) -> bool:
    if not rng:
        return True
    m = re.match(r"(\d+)", number)
    return bool(m) and rng["from"] <= int(m.group(1)) <= rng["to"]


def source_url(node: ET.Element, bwb_id: str, valid_from: str, path: str) -> str:
    """Persistent link to the exact lid/article. Prefers the official JCI identifier
    (resolved by wetten.overheid.nl, pinned to the loaded version's date)."""
    jci = node.find("meta-data/jcis/jci")
    if jci is not None and jci.get("verwijzing"):
        return "https://wetten.overheid.nl/" + jci.get("verwijzing")
    return f"https://wetten.overheid.nl/{bwb_id}/{valid_from}#{path.strip('/').replace('/', '_')}"


def parse_bwb_xml(xml_path: Path, law: dict, version: str, valid_from: str) -> list[Passage]:
    tree = ET.parse(xml_path)
    passages: list[Passage] = []
    seen: set[str] = set()

    def visit(el: ET.Element, crumbs: list[str]) -> None:
        if el.tag in _STRUCT:
            label = _kop_label(el)
            crumbs = crumbs + ([label] if label else [])
        if el.tag == "artikel":
            handle_article(el, crumbs)
            return
        if el.tag == "bijlage":
            if law.get("annexes"):
                handle_annex(el)
            return
        for child in el:
            visit(child, crumbs)

    def handle_article(el: ET.Element, crumbs: list[str]) -> None:
        if el.get("status") in ("vervallen", "nogniet") or el.get("vervallen") == "true":
            return
        number = _article_number(el)
        if not number or not _in_range(number, law.get("articles")):
            return
        article = f"{law.get('article_prefix', '')}{number}"
        path = el.get("bwb-ng-variabel-deel", "")
        leden = [c for c in el if c.tag == "lid"]
        units = [(_lid_nr(l), l) for l in leden] if leden else [("", el)]
        for lid, node in units:
            text = _text(node)
            if not text or text.lower().startswith("[vervallen"):
                continue
            pid = f"{law['bwb_id']}:{article}:{lid}"
            if pid in seen:          # BWB occasionally repeats an element; keep the first
                continue
            seen.add(pid)
            passages.append(Passage(
                passage_id=pid, bwb_id=law["bwb_id"], law_title=law["title"],
                law_short=law["short"], article=article, paragraph=lid, text=text,
                version=version, valid_from=valid_from,
                structure=" > ".join(crumbs[-3:]),
                url=source_url(node, law["bwb_id"], valid_from, path),
            ))

    def handle_annex(el: ET.Element) -> None:
        """An annex becomes one passage per lettered item ("a. ...", with its sub-list),
        or one passage per top-level block if it has no lettered items."""
        if el.get("status") == "vervallen":
            return
        title = _kop_label(el)
        nr = el.find("kop/nr")
        article = f"Bijlage {normalize_ws(nr.text)}" if nr is not None and nr.text else "Bijlage"
        groups: list[tuple[str, list[ET.Element]]] = []
        heads: dict[str, str] = {}
        for child in el:
            if child.tag in _SKIP:
                continue
            if child.tag == "divisie":
                # Numbered section (e.g. Besluit servicekosten "4 Kleine herstellingen"):
                # one passage per section; text after an empty section belongs to it.
                nr_el = child.find("kop/nr")
                nr = normalize_ws(nr_el.text or "") if nr_el is not None else str(len(groups) + 1)
                heads[nr] = _kop_label(child)
                groups.append((nr, [c for c in child if c.tag != "kop"]))
                continue
            txt = normalize_ws("".join(child.itertext()))
            m = re.match(r"([a-z]{1,2}|\d{1,2})[.)] ", txt) if child.tag == "al" else None
            if m or not groups:
                groups.append((m.group(1) if m else "", [child]))
            else:
                groups[-1][1].append(child)
        for item, nodes in groups:
            wrapper = ET.Element("annex")
            wrapper.extend(nodes)
            text = _text(wrapper)
            if not text or text.lower().startswith("[vervallen"):
                continue
            pid = f"{law['bwb_id']}:{article}:{item}"
            if pid in seen:
                continue
            seen.add(pid)
            passages.append(Passage(
                passage_id=pid, bwb_id=law["bwb_id"], law_title=law["title"],
                law_short=law["short"], article=article, paragraph=item, text=text,
                version=version, valid_from=valid_from,
                structure=f"{title} > {heads[item]}" if item in heads else title,
                url=source_url(el, law["bwb_id"], valid_from, el.get("bwb-ng-variabel-deel", "")),
            ))

    visit(tree.getroot(), [])
    return passages


def _lid_nr(lid: ET.Element) -> str:
    nr = lid.find("lidnr")
    return normalize_ws(nr.text or "").rstrip(".") if nr is not None else ""
