#!/usr/bin/env python3
"""Hakee jokaisen services.json-tiedoston palvelun tilan ja kirjoittaa site/status.json.

Ajetaan GitHub Actionsissa. Käyttää vain Pythonin vakiokirjastoa.
Tila on aina yksi näistä: ok, issue, unknown.
"""
import gzip
import json
import re
import sys
import urllib.error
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


def probe(url):
    """Tarkistaa, että sivu vastaa. Palauttaa (state, kuvaus).

    5xx, aikakatkaisu ja yhteysvirhe = häiriö. Muut 4xx-vastaukset (esim. bottisuojaus) = ei tietoa,
    koska ne kertovat yleensä palvelun torjuvan automaattisen haun, eivät katkosta.
    """
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (services-dashboard)", "Accept": "text/html,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return "ok", f"Sivu vastaa (HTTP {resp.status})"
    except urllib.error.HTTPError as exc:
        if exc.code >= 500:
            return "issue", f"Sivu palauttaa virheen (HTTP {exc.code})"
        return "unknown", f"Sivu esti tarkistuksen (HTTP {exc.code})"
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return "issue", f"Sivu ei vastaa ({getattr(exc, 'reason', exc)})"


def check_http(svc):
    state, text = probe(svc.get("check_url", svc["url"]))
    return {"state": state, "summary": text, "details": []}


NORDEA_INTRO = "Tällä sivulla kerromme mahdollisista ennalta suunnitelluista palvelukatkoista"


def check_nordea(svc):
    """Nordean verkkopankin kirjautumissivu + häiriötiedotesivun suunnitellut huoltokatkot."""
    state, text = probe(svc["check_url"])
    details = []
    try:
        _, page = get("https://www.nordea.fi/henkiloasiakkaat/tuki/hairiotiedotteet.html", as_json=False)
        m = re.search(r"<h2>\s*Ajankohtaista häiriöistä ja palvelukatkoista\s*</h2>(.*?)</article>", page, re.S)
        if m:
            paragraphs = [strip_html(p) for p in re.split(r"</p>|<br\s*/?>|</li>|</h[3-6]>", m.group(1))]
            notices = [p for p in paragraphs if p and not p.startswith(NORDEA_INTRO)]
            details += [f"Huoltotiedote: {n}" for n in notices[:4]]
        else:
            details.append("Huoltotiedotesivun rakenne on muuttunut")
    except Exception as exc:
        details.append(f"Huoltotiedotteita ei saatu haettua ({exc})")
    summary = "Verkkopankki vastaa" if state == "ok" else text
    if state == "ok" and not any(d.startswith("Huoltotiedote") for d in details):
        summary += ", ei ilmoitettuja huoltokatkoja"
    return {"state": state, "summary": summary, "details": details}


def check_elenia(svc):
    """Elenian sähkökatkokartta: viat (fc) ja käynnissä olevat huoltokatkot (pc) kunnittain."""
    raw = get("https://katkokartta.elenia.fi/kartta/geoserver-api/GetApplicationData")
    data = json.loads(raw) if isinstance(raw, str) else raw  # vastaus on JSON-merkkijonon sisällä
    areas = data["scopes"]["p"]["areas"]
    wanted = {a.lower() for a in svc.get("areas", [])}
    local = [a for a in areas if a.get("label", "").lower() in wanted]
    if wanted and not local:
        raise ValueError("aluetta ei löytynyt Elenian datasta: " + ", ".join(svc["areas"]))
    details = []
    for a in local:
        if a.get("fc"):
            details.append(f"{a['label']}: {a['fc']} vikaa, {a.get('fcc', 0)} asiakasta ilman sähköä")
        if a.get("pc"):
            details.append(f"{a['label']}: {a['pc']} huoltokatkoa käynnissä, {a.get('pcc', 0)} asiakasta")
    total = get("https://katkokartta.elenia.fi/kartta/geoserver-api/content/outageTableData.json")
    fr = total.get("p", {}).get("summary", {}).get("faultrunning", {})
    elenia_note = f"Koko Elenian verkossa: {fr.get('nr', '?')} vikaa, {fr.get('customers', '?')} asiakasta ilman sähköä"
    return {
        "state": "issue" if details else "ok",
        "summary": "Sähkökatko alueella" if details else "Ei sähkökatkoja alueella",
        "details": details + [elenia_note],
    }


FINGRID_STATES = {
    1: ("ok", "Normaali (vihreä)"),
    2: ("issue", "Vaarantunut (keltainen)"),
    3: ("issue", "Häiriintynyt, kulutusta kytketty irti (punainen)"),
    4: ("issue", "Vakava häiriö tai laaja sähkökatko (musta)"),
    5: ("issue", "Verkkoa palautetaan vakavan häiriön jälkeen (sininen)"),
}


def check_fingrid(svc):
    """Fingridin sähköjärjestelmän tila (avoimen datan tietoaineisto 209) ilman API-avainta."""
    _, page = get("https://data.fingrid.fi/fi/datasets/209", as_json=False)
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page, re.S)
    rows = json.loads(m.group(1))["props"]["pageProps"]["datasetDataJson"]["data"]
    latest = max(rows, key=lambda r: r["startTime"])
    state, label = FINGRID_STATES.get(int(latest["value"]), ("unknown", f"Tuntematon tila {latest['value']}"))
    return {"state": state, "summary": "Sähköjärjestelmä: " + label, "details": []}


def check_telia(svc):
    """Telian häiriötiedotesivun 'Meneillään olevat häiriöt', suodatettuna avainsanoilla."""
    _, page = get("https://www.telia.fi/asiakastuki/viat-ja-hairiot", as_json=False)
    ongoing = []
    for blob in re.findall(r"data-component-data='([^']*)'", page):
        try:
            cards = json.loads(unescape(blob)).get("content", [])
        except ValueError:
            continue
        for card in cards:
            if card.get("cardTitle", {}).get("title", "").lower().startswith("meneill"):
                ongoing += [a.get("title", "").strip() for a in card.get("articles", [])]
    keywords = [k.lower() for k in svc.get("keywords", [])]
    relevant = [t for t in ongoing if not keywords or any(k in t.lower() for k in keywords)]
    others = len(ongoing) - len(relevant)
    details = relevant + ([f"Muita Telian häiriöitä käynnissä: {others}"] if others else [])
    return {
        "state": "issue" if relevant else "ok",
        "summary": (f"{len(relevant)} häiriö" if len(relevant) == 1 else f"{len(relevant)} häiriötä") + " matkapuhelinverkossa" if relevant else "Ei häiriötiedotteita matkapuhelinverkosta",
        "details": details,
    }


def _municipalities(announcement):
    loc = (announcement.get("locationDetails") or {}).get("roadAddressLocation") or {}
    return {
        (loc.get(k) or {}).get("municipality", "")
        for k in ("primaryPoint", "secondaryPoint")
    } - {""}


def check_digitraffic(svc):
    """Fintrafficin tieliikenteen tiedotteet (Digitraffic) valituissa kunnissa.

    Liikennetiedotteet (onnettomuudet, häiriöt) = häiriö. Tietyöt näytetään vain lukumääränä.
    """
    url = ("https://tie.digitraffic.fi/api/traffic-message/v1/messages?inactiveHours=0"
           "&includeAreaGeometry=false&situationType=TRAFFIC_ANNOUNCEMENT&situationType=ROAD_WORK")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Digitraffic-User": "services-dashboard",
                                               "Accept": "application/json", "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        body = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)  # Digitraffic vaatii gzip-pakkauksen
        data = json.loads(body.decode("utf-8"))
    wanted = {m.lower() for m in svc.get("municipalities", [])}
    incidents, roadworks = [], 0
    for feature in data.get("features", []):
        props = feature.get("properties", {})
        ann = next((a for a in props.get("announcements", []) if a.get("language") == "FI"),
                   (props.get("announcements") or [{}])[0])
        if not {m.lower() for m in _municipalities(ann)} & wanted:
            continue
        if props.get("situationType") == "TRAFFIC_ANNOUNCEMENT":
            what = ", ".join(f.get("name", "") for f in ann.get("features", []) if f.get("name"))
            incidents.append((ann.get("title", "").strip().rstrip(".") + (f": {what}" if what else "")).strip())
        else:
            roadworks += 1
    details = incidents[:5] + ([f"Tietöitä käynnissä: {roadworks}"] if roadworks else [])
    return {
        "state": "issue" if incidents else "ok",
        "summary": (f"{len(incidents)} liikennetiedote" if len(incidents) == 1 else f"{len(incidents)} liikennetiedotetta") if incidents else "Ei liikennehäiriöitä pääteillä",
        "details": details,
    }


def check_nysse(svc):
    """Nyssen häiriötiedotteet (ITS Factory GTFS-RT service alerts, JSON).

    Pitkäaikaiset tiedotteet (yli 7 vrk, esim. suljetut pysäkit) näytetään vain lukumääränä,
    jotta kortti punastuu vain lyhytaikaisista häiriöistä.
    """
    data = get("https://data.itsfactory.fi/journeys/api/1/gtfs-rt/service-alerts/json")
    now_ms = datetime.now(timezone.utc).timestamp() * 1000
    acute, longterm = [], 0
    for entity in data.get("entity", []):
        alert = entity.get("alert", {})
        periods = alert.get("active_period") or [{}]
        active = [p for p in periods if p.get("start", 0) <= now_ms <= p.get("end", float("inf"))]
        if not active:
            continue
        texts = (alert.get("header_text") or alert.get("description_text") or {}).get("translation", [])
        text = (next((t for t in texts if t.get("language") == "fi"), texts[0] if texts else {})).get("text", "").strip()
        p = active[0]
        if "end" in p and p["end"] - p.get("start", 0) <= 7 * 24 * 3600 * 1000:
            acute.append(text or "Häiriötiedote")
        else:
            longterm += 1
    details = acute[:5] + ([f"Pitkäaikaisia muutoksia (esim. suljetut pysäkit): {longterm}"] if longterm else [])
    return {
        "state": "issue" if acute else "ok",
        "summary": (f"{len(acute)} häiriötiedote" if len(acute) == 1 else f"{len(acute)} häiriötiedotetta") if acute else "Ei lyhytaikaisia häiriöitä",
        "details": details,
    }


ADAPTERS = {
    "statuspage": check_statuspage,
    "m365": check_m365,
    "elisa": check_elisa,
    "http": check_http,
    "elenia": check_elenia,
    "fingrid": check_fingrid,
    "telia": check_telia,
    "nordea": check_nordea,
    "digitraffic": check_digitraffic,
    "nysse": check_nysse,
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
