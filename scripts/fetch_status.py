#!/usr/bin/env python3
"""Hakee jokaisen services.json-tiedoston palvelun tilan ja kirjoittaa site/status.json.

Ajetaan GitHub Actionsissa. Käyttää vain Pythonin vakiokirjastoa.
Tila on aina yksi näistä: ok, issue, unknown.
"""
import json
import re
import sys
import urllib.request
from datetime import datetime, timezone
from html import unescape
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "services.json"
OUTPUT = ROOT / "site" / "status.json"
TIMEOUT = 20
UA = "services-dashboard/1.0 (+https://github.com)"


def get(url, as_json=True):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json, */*"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        body = resp.read().decode("utf-8", errors="replace")
        return json.loads(body) if as_json else (resp.status, body)


def strip_html(text):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


# ---------- Adapterit: yksi funktio per palvelutyyppi ----------

def check_statuspage(svc):
    data = get(svc["url"].rstrip("/") + "/api/v2/summary.json")
    indicator = data.get("status", {}).get("indicator", "none")
    details = [f"{i['name']} ({i.get('status', '')})" for i in data.get("incidents", [])]
    details += [
        f"{c['name']}: {c['status'].replace('_', ' ')}"
        for c in data.get("components", [])
        if not c.get("group") and c.get("status") != "operational"
    ]
    return {
        "state": "ok" if indicator == "none" else "issue",
        "summary": data.get("status", {}).get("description", ""),
        "details": details,
    }


def check_m365(svc):
    base = svc["url"].rstrip("/")
    consumer = get(base + "/api/posts/m365Consumer")
    admin = get(base + "/api/posts/mac")
    details = [
        f"{p.get('ServiceDisplayName')}: {p.get('Status')}"
        + (f" – {p['Title']}" if p.get("Title") else "")
        for p in consumer
        if p.get("Status") not in ("Operational", "Available")
    ]
    if admin.get("Status") not in ("Available", "Operational", None):
        details.append(f"Microsoft 365 (yritykset): {admin.get('Title') or admin.get('Status')}")
    return {
        "state": "issue" if details else "ok",
        "summary": "Kaikki palvelut toiminnassa" if not details else f"{len(details)} palvelussa häiriö",
        "details": details,
    }


def check_elisa(svc):
    items = get("https://cms-rest-api-public.csf.elisa.fi/public/bulletins/?tags=elisa.fi:disturbance")
    keywords = [k.lower() for k in svc.get("keywords", [])]

    def matches(b):
        text = (b.get("title", "") + " " + strip_html(b.get("content", ""))).lower()
        return any(k in text for k in keywords)

    def is_open(b):
        # fixed-kenttä ei ole aina luotettava: "Korjattu:"-otsikko tarkoittaa korjattua.
        return not b.get("fixed") and not b.get("title", "").strip().lower().startswith("korjattu")

    local = [b for b in items if not b.get("deleted") and matches(b)]
    active = [b for b in local if is_open(b)]
    if active:
        return {
            "state": "issue",
            "summary": f"{len(active)} aktiivinen häiriö",
            "details": [b["title"].strip() for b in active],
        }
    latest = max(local, key=lambda b: b.get("publishDate", ""), default=None)
    return {
        "state": "ok",
        "summary": "Ei aktiivisia häiriöitä alueella",
        "details": [f"Viimeisin: {latest['title'].strip()}"] if latest else [],
    }


def check_http(svc):
    status, _ = get(svc["url"], as_json=False)
    return {
        "state": "ok" if 200 <= status < 400 else "issue",
        "summary": f"Sivu vastaa (HTTP {status})",
        "details": [],
    }


ADAPTERS = {
    "statuspage": check_statuspage,
    "m365": check_m365,
    "elisa": check_elisa,
    "http": check_http,
}


def main():
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    results = []
    for svc in config["services"]:
        entry = {"id": svc["id"], "name": svc["name"], "url": svc.get("link", svc["url"])}
        try:
            entry.update(ADAPTERS[svc["type"]](svc))
        except Exception as exc:  # yksi rikkinäinen lähde ei kaada muita
            print(f"[{svc['id']}] virhe: {exc}", file=sys.stderr)
            entry.update({"state": "unknown", "summary": "Tilaa ei saatu haettua", "details": [str(exc)[:200]]})
        results.append(entry)
        print(f"[{svc['id']}] {entry['state']}: {entry['summary']}")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(
            {"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "services": results},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
