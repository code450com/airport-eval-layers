"""eAIP aerodrome pages (AD 2) for Code450 Airport Eval's sourced pilot brief: France (SIA), Estonia (EANS), Finland (Fintraffic ANS).

Only states whose terms allow reuse are read (checked 2026-12-20):
  France: Licence Ouverte / Open Licence (Etalab), credit SIA + AIRAC date.
  Estonia: aim.eans.ee/en/copyright allows use for informative or operational purposes with the notice
    "Copyright © by Estonian Air Navigation Services".
  Finland: AIP GEN 0.1 §5 / ais.fi "about the website": "Aeronautical data is available for further refining and research
    without a separate fee or agreement"; resale of the publications as such is not allowed. Credit Fintraffic ANS.


Runs from .github/workflows/eaip.yml once a day; does the work only when a new AIRAC cycle is out (or EAIP_FORCE=1).
Writes eaip.json to the "eaip" branch; the hourly layers job copies it into gh-pages, so the page reads
https://code450com.github.io/airport-eval-layers/eaip.json.

Source: SIA (Service de l'information aéronautique), eAIP France and overseas (PAC-P Polynesia, PAC-N New Caledonia,
CAR-SAM-NAM Antilles/Guyane/St-Pierre, RUN Réunion/Mayotte). Licence: Licence Ouverte / Open Licence (Etalab):
copy allowed with credit "SIA" and the date of the last update (the AIRAC date). We keep the text word for word.

eaip.json (index): { made, airac: "2026-11-26", src, lic, regions: {REG: base_url}, errs: [...], apts: { ICAO: [REG, name] } }
ad/ICAO.json (one per aerodrome, the page loads it on demand): { airac, src, u: page_url, n: name, s: [[num, title, [row, ...]], ...] }
  num = AD 2 section number ("2.3"); title = English section title; row = English side of one table row
  ("Label: value", or cells joined by " | "; numbered 2.20-2.23 paragraphs keep their heading + text, newlines kept).
The hourly layers job copies eaip.json and ad/ into gh-pages under eaip/.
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
LIMIT = int(os.environ.get("EAIP_LIMIT") or "0")  # scheduled runs pass "" (no inputs)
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
    return [d0 + timedelta(days=28 * k) for k in range(n, n - 14, -1)]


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


def base_for(d, reg, tag_d=None):
    """tag_d: the publication (dvd folder) date. Overseas regions sit in the current French folder under their own,
    older AIRAC date (found 2026-12-20: eAIP_26_NOV_2026/PAC-P/AIRAC-2026-10-29, CAR-SAM-NAM/AIRAC-2026-10-01)."""
    t = tag_d or d
    tag = f"eAIP_{t.day:02d}_{MON[t.month - 1]}_{t.year}"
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


MENUS = ("eAIP/FR-menu-fr-FR.html", "eAIP/menu-fr-FR.html", "toc-frameset-fr-FR.html", "index-fr-FR.html",
         "eAIP/PF-menu-fr-FR.html", "eAIP/NC-menu-fr-FR.html", "eAIP/RUN-menu-fr-FR.html", "eAIP/CAR-menu-fr-FR.html",
         "eAIP/FR-menu-en-GB.html", "index-en-GB.html", "index.html", "eAIP/", "")


def ad_list(base, probe=None):
    """All AD 2 page names (ICAO) linked from the region's menu (frames and menus are followed one level)."""
    found, seen = set(), set()
    todo = [f"{base}/{p}" for p in MENUS]
    while todo:
        u = todo.pop(0)
        if u in seen or len(seen) > 40:
            continue
        seen.add(u)
        t = get(u, tries=1)
        if probe is not None:
            probe.append([u, (t or "")[:20000] if t else None])
        if not t:
            continue
        found |= set(re.findall(r"[A-Z]{2,3}-AD-2\.([A-Z]{4})-(?:fr-FR|en-GB)\.html", t))
        if not found:  # follow frame and menu links
            for h in re.findall(r'(?:src|href)="([^"#]+?\.html)"', t):
                if re.search(r"menu|toc|index|frame", h, re.I):
                    todo.append(requests.compat.urljoin(u, h))
        else:
            break
    return sorted(found)


def page_name(base, icao, menu_text=None):
    return f"{base}/eAIP/FR-AD-2.{icao}-fr-FR.html"


OVR = {"PAC-P": ("NT",), "PAC-N": ("NW", "NL"), "CAR-SAM-NAM": ("TFF", "SOC", "SOO", "LFVP", "LFVM", "TFFJ", "TFFG"), "RUN": ("FM",)}
OVR_KEY = {"PAC-P": ["NTAA", "NTTB"], "PAC-N": ["NWWW"], "CAR-SAM-NAM": ["TFFR", "TFFF", "SOCA"], "RUN": ["FMEE"]}


def world_icaos():
    """ICAO codes of the app's world airports (world.js, from OurAirports) to try in overseas regions."""
    try:
        t = requests.get("https://raw.githubusercontent.com/code450com/airport-eval/main/world.js", timeout=60, headers=UA).text
        return set(re.findall(r'"([A-Z]{4})":\{"n"', t))
    except Exception as e:
        errs.append(f"world.js: {e}"); return set()


def clean(s):
    return re.sub(r"\s+", " ", s or "").strip()


def txt(el):
    """Text of an element, line breaks kept as newlines."""
    for br in el.find_all("br"):
        br.replace_with("\ue000")
    for p_ in el.find_all(["p", "li", "div"]):
        p_.insert_after("\ue000")
    t = re.sub(r"[ \t\r\n\f\v\u00a0]+", " ", el.get_text(" "))
    lines = [x.strip() for x in t.split("\ue000")]
    return "\n".join(x for x in lines if x)


def en_of(td):
    """English text of a cell: the --en span(s) when the cell has them, else the .foreign span, else all of it."""
    en = td.find_all(id=re.compile(r"--en$"))
    if en:
        return "\n".join(t for t in (txt(x) for x in en) if t)
    if td.find(id=re.compile(r"--fr$")):
        return ""
    f = td.find(class_="foreign")
    if f:
        return txt(f)
    return txt(td)


def h5_rows(box):
    """2.20-2.23 written as numbered sub-headings (h5) with paragraphs (Estonia): one row per sub-heading, "N Title\ntext"."""
    rows = []
    for h5 in box.find_all("h5", class_="Title"):
        nb = h5.find(class_="Numbering")
        n_ = clean(nb.get_text(" ")) if nb else ""
        if nb:
            nb.extract()
        t_ = clean(h5.get_text(" "))
        par = h5.parent
        h5.extract()
        for tr in par.find_all("tr"):
            tr.append("\ue000")
        for td in par.find_all(["td", "th"]):
            td.insert_after(" | ")
        body = "\n".join(re.sub(r"^(\s*\|\s*)+|(\s*\|\s*)+$", "", x).strip() for x in txt(par).split("\n"))
        body = "\n".join(x for x in body.split("\n") if x and x != "|")
        if body:
            rows.append((f"{n_} {t_}".strip() + "\n" + body)[:3000])
    return rows


def parse(html, style="fr"):
    """Return (name, [[num, title, rows]]) from one AD 2 page. Rows are the English side of the bilingual page.
    style "ee" = English-only Eurocontrol pages (Estonia): rows [n, label, value], 2.20-2.23 as h5 sub-headings."""
    soup = BeautifulSoup(html, "html.parser")
    for x in soup(["script", "style", "del"]):  # <del> = text taken out this cycle
        x.decompose()
    name = ""
    h3 = soup.find("h3", class_="TitleAD")
    if h3:
        name = clean(h3.get_text(" "))
    out = []
    for h in soup.find_all("h4", class_="Title"):
        nb = h.find(class_="Numbering")
        m = re.search(r"AD\s*2\.(\d{1,2})\s*$", clean(nb.get_text(" ")) if nb else "")
        if not m:
            continue
        num = "2." + m.group(1)
        if num not in KEEP:
            continue
        f = h.find(class_="foreign")
        title = clean(f.get_text(" ")) if f else clean(h.get_text(" "))
        box = h.parent
        rows = []
        for tr in box.find_all("tr"):
            if tr.find("tr") is not None:
                continue
            tds = tr.find_all(["td", "th"], recursive=False)
            if not tds:
                continue
            if any(td.find(id=re.compile(r"--(en|fr)$")) for td in tds) or (len(tds) >= 2 and tds[1].find(class_="foreign")):
                # 2.1-2.19 style: [n, "French / English" label, value fr, value en] or [n, label, value]
                lab = en_of(tds[1]) if len(tds) > 1 else ""
                val = "\n".join(v for v in (en_of(td) for td in tds[2:]) if v)
                if not val or val in ("NIL", "-"):
                    continue
                row = f"{lab}: {val}" if lab else val
            elif style != "fr" and len(tds) == 3 and re.fullmatch(r"\d{1,2}", clean(tds[0].get_text(" "))):
                lab, val = txt(tds[1]).replace("\n", " / "), txt(tds[2])
                if not val or val in ("NIL", "-", "Not applicable"):
                    continue
                row = f"{lab}: {val}"
            elif len(tds) == 5 and not txt(tds[2]):
                # 2.20+ style: [n fr, text fr, gap, n en, text en]
                n_, t_ = txt(tds[3]), txt(tds[4]) or txt(tds[1])
                row = f"{n_} {t_}".strip()
            else:
                cells = [txt(td) for td in tds]
                row = " | ".join(c for c in cells if c)
            row = row.strip()[:900]
            if row and row not in rows:
                rows.append(row)
        title = re.sub(r"^(?:AD 2 )?[A-Z]{4}[ .]AD 2\.\d+\s*", "", title)
        if style != "fr" and num in ("2.20", "2.21", "2.22", "2.23") and box.find("h5", class_="Title"):
            hr = h5_rows(box)
            if hr:
                out.append([num, title, hr]); continue
        if num in ("2.20", "2.21", "2.22", "2.23"):  # numbered paragraphs: join each heading with its text
            g = []
            for r in rows:
                if re.match(r"^\d+(\.\d+)+\s+[^a-z]*$", r) or not g:
                    g.append(r)
                else:
                    g[-1] = (g[-1] + "\n" + r)[:1500]
            rows = [r for r in g if "\n" in r or not re.match(r"^\d+(\.\d+)+\s+[^a-z]*$", r)]
        if rows:
            out.append([num, title, rows])
    return name, out


# ---------- Estonia (EANS) and Finland (Fintraffic ANS) ----------
SRCS = {
    "FR": {"src": "SIA eAIP", "who": "French eAIP (SIA, AIRAC {d}, Licence Ouverte)", "lic": "Licence Ouverte / Open Licence (Etalab), credit SIA"},
    "EE": {"src": "EANS eAIP", "who": "Estonian eAIP (Estonian Air Navigation Services, AIRAC {d})", "note": "Copyright © by Estonian Air Navigation Services.",
           "lic": "Informative or operational use with the notice “Copyright © by Estonian Air Navigation Services” (aim.eans.ee/en/copyright)"},
    "EF": {"src": "Fintraffic eAIP", "who": "Finnish eAIP (Fintraffic ANS, AIRAC {d}); where the page gives Finnish and English, both are kept",
           "lic": "Fintraffic ANS: aeronautical data free for further refining without a separate fee or agreement; no resale of the publications as such (AIP GEN 0.1 §5)"},
}


def save_ad(icao, reg, name, airac, u, secs, apts):
    sc = SRCS["FR" if reg in REGIONS else reg]
    apts[icao] = [reg, name, airac]
    os.makedirs(f"{OUT}/ad", exist_ok=True)
    json.dump({"airac": airac, "src": sc["src"], "who": sc["who"].replace("{d}", airac), "note": sc.get("note", ""), "u": u, "n": name, "s": secs},
              open(f"{OUT}/ad/{icao}.json", "w"), ensure_ascii=False, separators=(",", ":"))


def run_estonia(apts, regs):
    """eaip.eans.ee/ redirects to the cycle in force (…/2026-11-26/html/); English-only Eurocontrol pages."""
    try:
        r = S.get("https://eaip.eans.ee/", timeout=60)
        m = re.search(r"/(\d{4}-\d{2}-\d{2})/html/?", r.url)
    except requests.RequestException as e:
        errs.append(f"EE: {e}"); return 0
    if not m:
        errs.append(f"EE: no cycle in {r.url}"); return 0
    airac, base = m.group(1), f"https://eaip.eans.ee/{m.group(1)}/html"
    menu = get(f"{base}/eAIP/EE-menu-en-GB.html") or ""
    lst = sorted(set(re.findall(r"EE-AD-2\.([A-Z]{4})-en-GB\.html", menu)))
    regs["EE"] = [base, airac] if lst else None
    print("EE", len(lst), "aerodromes", flush=True)
    if not lst:
        errs.append("EE: no AD 2 list"); return 0
    n = 0
    for icao in lst:
        u = f"{base}/eAIP/EE-AD-2.{icao}-en-GB.html"
        t = get(u); time.sleep(0.4)
        if not t:
            errs.append(f"{icao}: page not reached"); continue
        try:
            name, secs = parse(t, "ee")
        except Exception as e:
            errs.append(f"{icao}: {e}"); continue
        if not secs:
            errs.append(f"{icao}: no sections parsed"); continue
        name = re.sub(rf"^{icao}\s*[—–-]\s*", "", name)
        save_ad(icao, "EE", name, airac, u, secs, apts); n += 1
        if icao in ("EETN", "EEKE"):
            open(f"{OUT}/raw/{icao}.html", "w").write(t)
    return n


FI = "https://www.ais.fi/eaip/currently_effective"


def fi_cell(td):
    return txt(td).strip()


def parse_fi(html, icao):
    """Finnish eAIP (IDS AIRNAV pages): sections start at <a id="AD2.N_TITLE">; label rows come in pairs, ROWn (number,
    Finnish label, value) + ROWnbis (blank, English label); 2.20-2.23 are div.sect1 numbered paragraphs."""
    pos, seen_ = [], set()
    for m in re.finditer(r'id="AD2\.(\d+)_TITLE(?:_RIGHT)?"', html):
        if m.group(1) not in seen_:
            seen_.add(m.group(1)); pos.append((m.start(), m.group(1)))
    out = []
    for i, (p_, n_) in enumerate(pos):
        num = "2." + n_
        if num not in KEEP:
            continue
        chunk = html[html.rfind("<", 0, p_):pos[i + 1][0] if i + 1 < len(pos) else len(html)]
        soup = BeautifulSoup(chunk, "html.parser")
        for x in soup(["script", "style", "del"]):
            x.decompose()
        m = re.search(rf"{icao}\s+AD\s+2\.{n_}\s+([^\n]+)", soup.get_text("\n"))
        title = clean(m.group(1)) if m else ""
        rows = []
        if num in ("2.20", "2.21", "2.22", "2.23") and soup.find(class_="sect1"):
            for sec in soup.find_all(class_="sect1"):
                h = sec.find(["h2", "h3"])
                head = clean(h.get_text(" ")) if h else ""
                tp = sec.find(class_="titlepage")
                if tp:
                    tp.extract()
                for tr in sec.find_all("tr"):
                    tr.append("\ue000")
                for td in sec.find_all(["td", "th"]):
                    td.insert_after(" | ")
                body = "\n".join(re.sub(r"^(\s*\|\s*)+|(\s*\|\s*)+$", "", x).strip() for x in txt(sec).split("\n"))
                body = "\n".join(x for x in body.split("\n") if x and x != "|" and not re.fullmatch(r"[\d |]+", x))
                if head or not rows:  # a numbered heading starts a paragraph; EFHK puts each text block in its own sect1 after it
                    if head or body:
                        rows.append((head + "\n" + body).strip()[:3000])
                elif body:
                    rows[-1] = (rows[-1] + "\n" + body)[:3000]
        else:
            prev = None  # (cells, Finnish label, value, sure): a numbered row waiting for its English label row

            def flush(pv, lab=None):
                if not pv:
                    return
                cells, fi, val, sure = pv
                if lab is None and not sure:  # no label row came: a plain table row (e.g. runway 15 in 2.12)
                    row = " | ".join(c for c in cells if c)
                    if row and row not in rows and not re.fullmatch(r"\d{1,2} \| [^|]+ \| (NIL|-)", row):
                        rows.append(row[:900])
                    return
                if val and val not in ("NIL", "-"):
                    rows.append(f"{(lab or fi).replace(chr(10), ' / ')}: {val}"[:900])
            for tr in soup.find_all("tr"):
                if tr.find("tr") is not None:
                    continue
                tds = tr.find_all(["td", "th"], recursive=False)
                cells = [fi_cell(td) for td in tds]
                ne = [c for c in cells if c]
                tid = tr.get("id") or ""
                if not ne or all(re.fullmatch(r"\d{1,2}", c) for c in ne):  # empty or column numbers 1 | 2 | 3
                    continue
                if prev and (re.search(r"_?bis$", tid) or (len(ne) == 1 and (len(cells) <= 2 or not cells[0])
                                                           and (prev[3] or re.search(r"[a-z]", ne[0])))):
                    flush(prev, ne[-1]); prev = None  # English label of the row above
                    continue
                if len(cells) >= 3 and (re.search(r"_ROW\d+$", tid) or re.fullmatch(r"\d{1,2}", cells[0])):
                    flush(prev)
                    prev = (cells, cells[1], "\n".join(c for c in cells[2:] if c), bool(re.search(r"_ROW\d+$", tid)))
                    continue
                flush(prev); prev = None
                row = " | ".join(ne)
                if re.search(rf"{icao}\s+AD\s+2\.\d+", row) or re.fullmatch(r"\d{1,2} \| [^|]+ \| (NIL|-)", row):
                    continue
                if row not in rows:
                    rows.append(row[:900])
            flush(prev)
        if rows:
            out.append([num, title, rows])
    return out


def run_finland(apts, regs):
    menu = get(f"{FI}/eAIP/menu.html") or ""
    lst_ = get("https://www.ais.fi/eaip/") or ""  # folders like 006-2026_2026_11_26 (amendment, effective date)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    ds = sorted({f"{a}-{b}-{c}" for a, b, c in re.findall(r"_(\d{4})_(\d{2})_(\d{2})", lst_)})
    airac = max([d for d in ds if d <= today], default="")
    pages = {}
    for f_, icao, nm in re.findall(r"(EF-AD\s+2\s+(EF[A-Z]{2}) - ([^'\"<>]{1,60}?) 1-en-GB\.html)", menu):
        pages.setdefault(icao, (f_, nm.strip()))
    regs["EF"] = [FI, airac] if pages else None
    print("EF", len(pages), "aerodromes, AIRAC", airac or "?", flush=True)
    if not pages:
        errs.append("EF: no AD 2 list"); return 0
    if not airac:
        errs.append("EF: effective date not found on ais.fi/eaip/")
    n = 0
    for icao, (f_, nm) in sorted(pages.items()):
        if LIMIT and n >= LIMIT:
            break
        u = f"{FI}/eAIP/{f_}"
        t = get(u); time.sleep(0.4)
        if not t:
            errs.append(f"{icao}: page not reached"); continue
        try:
            secs = parse_fi(t, icao)
        except Exception as e:
            errs.append(f"{icao}: {e}"); continue
        if not secs:
            errs.append(f"{icao}: no sections parsed"); continue
        save_ad(icao, "EF", nm.title(), airac, requests.utils.requote_uri(u), secs, apts); n += 1
        if icao in ("EFHK", "EFKT", "EFRO"):
            open(f"{OUT}/raw/{icao}.html", "w").write(t)
    return n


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
        open(f"{OUT}/.skip", "w").write("none")
        print("\n".join(errs)); return
    airac = f"{d:%Y-%m-%d}"
    if prev and prev.get("airac") == airac and prev.get("apts") and not FORCE and all(k in (prev.get("regions") or {}) for k in ("EE", "EF")):
        print("eAIP", airac, "already done:", len(prev["apts"]), "aerodromes")
        open(f"{OUT}/.skip", "w").write(airac)
        return
    if os.environ.get("EAIP_PROBE") == "1":  # find each region's menu: save what the site answers
        pr = {"status": []}
        for c in airacs(now):
            for reg, k in (("PAC-P", "NTAA"), ("PAC-P", "NTTB"), ("PAC-N", "NWWW"), ("CAR-SAM-NAM", "TFFR")):
                u = f"{base_for(c, reg)}/eAIP/FR-AD-2.{k}-fr-FR.html"
                try:
                    r = S.get(u, timeout=30, allow_redirects=False); pr["status"].append([u, r.status_code, r.headers.get("Location"), len(r.content)])
                except Exception as e:
                    pr["status"].append([u, str(e)])
        print("\n".join(str(x) for x in pr["status"]))
        for reg in REGIONS:
            P = []; lst = ad_list(base_for(d, reg), P); pr[reg] = {"n": len(lst), "first": lst[:5], "tried": [[u, (t[:3000] if t else None)] for u, t in P]}
        json.dump(pr, open(f"{OUT}/probe.json", "w"), ensure_ascii=False, indent=1)
        print(json.dumps({k: [v["n"], v["first"]] for k, v in pr.items() if k != "status"})); return
    apts, regs, n = {}, {}, 0
    wl = world_icaos()
    for reg in REGIONS:
        # overseas regions publish on their own cycles: take the newest copy on the site (up to a year back).
        # Their menus aren't where France's is, so when no menu answers we try the AD 2 page of each known aerodrome.
        base, lst, rd = base_for(d, reg), [], d
        cand = sorted(x for x in wl if x.startswith(OVR.get(reg, ("~",))))
        for c in [x for x in airacs(now) if x <= d]:
            base = base_for(c, reg); rd = c
            lst = ad_list(base) if reg == "FRANCE" or c == d else []
            if lst:
                break
            if reg != "FRANCE":
                b2 = base_for(c, reg, d)  # current folder, region's own AIRAC
                if get(f"{b2}/index-fr-FR.html", tries=1):
                    base, lst = b2, ad_list(b2)
                    if not lst and cand:
                        lst = cand
                    if lst:
                        break
            if reg != "FRANCE" and cand:
                key = next((k for k in OVR_KEY.get(reg, []) if k in cand), cand[0])
                if get(f"{base}/eAIP/FR-AD-2.{key}-fr-FR.html", tries=1):
                    lst = cand; break
        regs[reg] = [base, f"{rd:%Y-%m-%d}"] if lst else None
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
                if reg == "FRANCE":
                    errs.append(f"{icao}: page not reached")
                continue
            n += 1
            if n <= 2 or icao in ("LFPG", "LFMN", "NTTB", "TFFJ", "LFLB"):
                open(f"{OUT}/raw/{icao}.html", "w").write(t)  # samples for checking the parser
            try:
                name, secs = parse(t)
            except Exception as e:
                errs.append(f"{icao}: {e}"); continue
            if not secs:
                errs.append(f"{icao}: no sections parsed"); continue
            save_ad(icao, reg, name, f"{rd:%Y-%m-%d}", u, secs, apts)
    for nm_, fn in (("EE", run_estonia), ("EF", run_finland)):
        try:
            fn(apts, regs)
        except Exception as e:
            errs.append(f"{nm_}: {e}"); regs.setdefault(nm_, None)
    if not apts:  # keep the last good copy on the branch
        open(f"{OUT}/.skip", "w").write("empty")
        print("no aerodromes read; keeping the last copy"); print("\n".join(errs[:20])); return
    doc = {"made": now.isoformat(timespec="seconds"), "airac": airac, "src": "SIA eAIP, EANS eAIP, Fintraffic eAIP",
           "lic": "Licence Ouverte / Open Licence (Etalab), credit SIA", "srcs": SRCS, "regions": regs, "errs": errs[:200], "apts": apts}
    json.dump(doc, open(f"{OUT}/eaip.json", "w"), ensure_ascii=False, separators=(",", ":"))
    print("eAIP", airac, len(apts), "aerodromes,", len(errs), "problems", flush=True)
    for e in errs[:20]:
        print(" ", e)


if __name__ == "__main__":
    main()
