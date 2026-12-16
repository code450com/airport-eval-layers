"""French eAIP aerodrome pages (AD 2) for Code450 Airport Eval's sourced pilot brief.

Runs from .github/workflows/eaip.yml once a day; does the work only when a new AIRAC cycle is out (or EAIP_FORCE=1).
Writes eaip.json to the "eaip" branch; the hourly layers job copies it into gh-pages, so the page reads
https://code450com.github.io/airport-eval-layers/eaip.json.

Source: SIA (Service de l'information aéronautique), eAIP France and overseas (PAC-P Polynesia, PAC-N New Caledonia,
CAR-SAM-NAM Antilles/Guyane/St-Pierre, RUN Réunion/Mayotte). Licence: Licence Ouverte / Open Licence (Etalab):
copy allowed with credit "SIA" and the date of the last update (the AIRAC date). We keep the text word for word.

eaip.json:
  { made, airac: "2026-11-26", src, lic, regions: {REG: base_url}, errs: [...],
    apts: { ICAO: { r: REG, u: page_url, n: name, s: [[num, title, [row, ...]], ...] } } }
  num = AD 2 section number ("2.3"); title = section title as printed; row = one table row's cells joined by " | ".
Only the sections a pilot brief uses are kept (see KEEP).
"""
import json, os, re, sys, time
from datetime import datetime, timedelta, timezone
import requests
from bs4 import BeautifulSoup

UA = {"User-Agent": "Code450-AirportEval-layers/1.0 (github.com/code450com/airport-eval-layers)"}
OUT = os.environ.get("EAIP_OUT", "out_eaip")
PREV = os.environ.get("EAIP_PREV", "https://raw.githubusercontent.com/code450com/airport-eval-layers/eaip/eaip.json")
FORCE = os.environ.get("EAIP_FORCE") == "1"
LIMIT = int(os.environ.get("EAIP_LIMIT", "0"))
ROOT = "https://www.sia.aviation-civile.gouv.fr/media/dvd"
REGIONS = ["FRANCE", "PAC-P", "PAC-N", "CAR-SAM-NAM", "RUN"]
KEEP = {"2.2", "2.3", "2.4", "2.6", "2.7", "2.9", "2.10", "2.12", "2.13", "2.14", "2.20", "2.21", "2.22", "2.23"}
MON = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
errs = []
S = requests.Session(); S.headers.update(UA)


def airacs(now):
    """AIRAC effective dates, newest first (28-day cycles from 2026-01-22)."""
    d0 = datetime(2026, 1, 22, tzinfo=timezone.utc)
    n = (now - d0).days // 28
    return [d0 + timedelta(days=28 * k) for k in range(n, n - 4, -1)]


def get(url, tries=3):
    for i in range(tries):
        try:
            r = S.get(url, timeout=60)
            if r.status_code == 200:
                r.encoding = r.apparent_encoding if not r.encoding or r.encoding.lower() == "iso-8859-1" else r.encoding
                return r.text
            if r.status_code == 404:
                return None
        except requests.RequestException as e:
            if i == tries - 1:
                errs.append(f"{url}: {e}")
        time.sleep(2 + 3 * i)
    return None


def base_for(d, reg):
    tag = f"eAIP_{d.day:02d}_{MON[d.month - 1]}_{d.year}"
    return f"{ROOT}/{tag}/{reg}/AIRAC-{d:%Y-%m-%d}/html"


def find_cycle(now):
    for d in airacs(now):
        if d > now:
            continue
        b = base_for(d, "FRANCE")
        for p in ("index-fr-FR.html", "eAIP/FR-menu-fr-FR.html", "toc-frameset-fr-FR.html"):
            if get(f"{b}/{p}", tries=1):
                return d
    return None


def ad_list(base):
    """All AD 2 page names (ICAO) linked from the region's menu."""
    found = set()
    for p in ("eAIP/FR-menu-fr-FR.html", "eAIP/menu-fr-FR.html", "toc-frameset-fr-FR.html", "index-fr-FR.html"):
        t = get(f"{base}/{p}", tries=1)
        if t:
            found |= set(re.findall(r"FR-AD-2\.([A-Z]{4})-fr-FR\.html", t))
    return sorted(found)


def clean(s):
    return re.sub(r"\s+", " ", s or "").strip()


def parse(html):
    """Return (name, [[num, title, rows]]) from one AD 2 page."""
    soup = BeautifulSoup(html, "html.parser")
    for x in soup(["script", "style", "del"]):  # <del> = text removed this cycle
        x.decompose()
    for x in soup.select(".AmdtDeletedAIRAC, .sdParams, .hidden"):
        x.decompose()
    name = ""
    secs, cur = [], None
    # Headings: any element whose own text starts with "<ICAO> AD 2.N" (or "AD 2.N"), e.g. "LFPG AD 2.3 HORAIRES ..."
    head_re = re.compile(r"^(?:[A-Z]{4}\s+)?AD\s*2\.(\d{1,2})\b\.?\s*(.*)$")
    body = soup.body or soup
    for el in body.find_all(["h1", "h2", "h3", "h4", "h5", "p", "div", "tr"], recursive=True):
        if el.name != "tr":
            if el.find(["h1", "h2", "h3", "h4", "h5", "table"]) is not None and el.name in ("div", "p"):
                continue
            txt = clean(el.get_text(" "))
            m = head_re.match(txt)
            if m and len(txt) < 200 and el.name in ("h1", "h2", "h3", "h4", "h5", "div", "p"):
                num = "2." + m.group(1)
                if num == "2.1" and not name:
                    name = clean(m.group(2))
                if cur and cur[0] == num:
                    continue
                cur = [num, clean(m.group(2)), []]
                secs.append(cur)
            continue
        if cur is None or cur[0] not in KEEP:
            continue
        if el.find("tr") is not None:  # outer row of a nested table
            continue
        cells = [clean(td.get_text(" ")) for td in el.find_all(["td", "th"], recursive=False)]
        cells = [c for c in cells if c and c not in ("-", "NIL")] or []
        row = " | ".join(cells)[:700]
        if row and row not in cur[2]:
            cur[2].append(row)
    if not name:
        t = soup.find("title")
        name = clean(t.get_text()) if t else ""
    out = [s for s in secs if s[0] in KEEP and s[2]]
    return name, out


def main():
    now = datetime.now(timezone.utc)
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(f"{OUT}/raw", exist_ok=True)
    prev = None
    try:
        prev = requests.get(PREV, timeout=30, headers=UA).json()
    except Exception:
        pass
    d = find_cycle(now)
    if not d:
        errs.append("no AIRAC cycle found on the SIA site")
        if prev:
            prev["errs"] = errs
            json.dump(prev, open(f"{OUT}/eaip.json", "w"), ensure_ascii=False, separators=(",", ":"))
        else:
            json.dump({"made": now.isoformat(), "airac": None, "apts": {}, "errs": errs}, open(f"{OUT}/eaip.json", "w"))
        print("\n".join(errs)); return
    airac = f"{d:%Y-%m-%d}"
    if prev and prev.get("airac") == airac and prev.get("apts") and not FORCE:
        print("eAIP", airac, "already done:", len(prev["apts"]), "aerodromes")
        json.dump(prev, open(f"{OUT}/eaip.json", "w"), ensure_ascii=False, separators=(",", ":"))
        return
    apts, regs, n = {}, {}, 0
    for reg in REGIONS:
        base = base_for(d, reg)
        lst = ad_list(base)
        regs[reg] = base
        print(reg, len(lst), "aerodromes", flush=True)
        if not lst:
            errs.append(f"{reg}: no AD 2 list")
        for icao in lst:
            if LIMIT and n >= LIMIT:
                break
            u = f"{base}/eAIP/FR-AD-2.{icao}-fr-FR.html"
            t = get(u)
            time.sleep(0.4)
            if not t:
                errs.append(f"{icao}: page not reached"); continue
            n += 1
            if n <= 2 or icao in ("LFPG", "LFMN", "NTTB", "TFFJ", "LFLB"):
                open(f"{OUT}/raw/{icao}.html", "w").write(t)  # samples for checking the parser
            try:
                name, secs = parse(t)
            except Exception as e:
                errs.append(f"{icao}: {e}"); continue
            if not secs:
                errs.append(f"{icao}: no sections parsed"); continue
            apts[icao] = {"r": reg, "u": u, "n": name, "s": secs}
    doc = {"made": now.isoformat(timespec="seconds"), "airac": airac, "src": "SIA eAIP",
           "lic": "Licence Ouverte / Open Licence (Etalab), credit SIA", "regions": regs, "errs": errs[:200], "apts": apts}
    if not apts and prev:  # keep the last good copy
        prev["errs"] = errs[:200]
        doc = prev
    json.dump(doc, open(f"{OUT}/eaip.json", "w"), ensure_ascii=False, separators=(",", ":"))
    print("eAIP", airac, len(apts), "aerodromes,", len(errs), "problems", flush=True)
    for e in errs[:20]:
        print(" ", e)


if __name__ == "__main__":
    main()
