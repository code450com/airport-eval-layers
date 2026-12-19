#!/usr/bin/env python3
"""U.S. State Department travel advisories for Airport Eval (Steven 2026-12-18: country level chip on international airports and the
BORDER row, link to the full advisory, Watch List alert when a level changes). Kept apart from the aviation CONFLICT ZONE row (FAA/EASA).

Writes out/advisories.json:
  { made, src, n, err, unk: [titles not matched to a country],
    c: { ISO2: { lv: 1-4, n: country name as State writes it, w: level words, y: State's one-line summary, u: travel.state.gov link, d: date State last changed it (YYYY-MM-DD),
                 was: previous level when the level changed in the last 30 days, at: when this job first saw the change, via: "CN" when covered by
                 another country's advisory (Hong Kong, Macau under China) } } }

Sources: travel.state.gov's public advisory feed (RSS https://travel.state.gov/_res/rss/TAsTWs.xml), with the State Department's consular
data API (https://cadataapi.state.gov/api/TravelAdvisories) as a fallback. U.S. government work, public domain.
Country names are matched to ISO codes with Natural Earth (public domain) plus the aliases below; anything unmatched is listed in "unk".
If both sources fail, the last published file is kept (with err set), so the app never loses the levels.
"""
import html, json, os, re, sys, time, unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
import requests

OUT = "out"
PAGES = "https://code450com.github.io/airport-eval-layers"
RSS = "https://travel.state.gov/_res/rss/TAsTWs.xml"
API = "https://cadataapi.state.gov/api/TravelAdvisories"
NE = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_50m_admin_0_countries.geojson"
UA = {"User-Agent": "Mozilla/5.0 (compatible; Code450-AirportEval-layers/1.0; +https://github.com/code450com/airport-eval-layers)"}
log = lambda *a: print(*a, file=sys.stderr, flush=True)
errs = []

ALIAS = {
    "burma": "MM", "myanmar": "MM", "cote d ivoire": "CI", "ivory coast": "CI", "democratic republic of the congo": "CD", "congo democratic republic of the": "CD",
    "congo democratic republic": "CD", "drc": "CD", "republic of the congo": "CG", "congo republic of the": "CG", "congo": "CG", "bahamas": "BS", "gambia": "GM",
    "north korea": "KP", "democratic people s republic of korea": "KP", "korea north": "KP", "south korea": "KR", "korea south": "KR", "republic of korea": "KR",
    "micronesia": "FM", "federated states of micronesia": "FM", "macau": "MO", "macao": "MO", "hong kong": "HK", "mainland china": "CN", "china": "CN",
    "israel": "IL", "west bank": "PS", "gaza": "PS", "turks and caicos": "TC", "turks and caicos islands": "TC", "curacao": "CW", "sint maarten": "SX",
    "saint martin": "MF", "st martin": "MF", "saint barthelemy": "BL", "st barthelemy": "BL", "st barts": "BL", "saint vincent and the grenadines": "VC",
    "st vincent and the grenadines": "VC", "saint kitts and nevis": "KN", "st kitts and nevis": "KN", "saint lucia": "LC", "st lucia": "LC",
    "timor leste": "TL", "east timor": "TL", "eswatini": "SZ", "swaziland": "SZ", "cabo verde": "CV", "cape verde": "CV", "czechia": "CZ", "czech republic": "CZ",
    "turkiye": "TR", "turkey": "TR", "north macedonia": "MK", "macedonia": "MK", "laos": "LA", "russia": "RU", "syria": "SY", "iran": "IR", "vietnam": "VN",
    "venezuela": "VE", "bolivia": "BO", "tanzania": "TZ", "moldova": "MD", "brunei": "BN", "kosovo": "XK", "vatican city": "VA", "holy see": "VA",
    "british virgin islands": "VG", "cayman islands": "KY", "bermuda": "BM", "anguilla": "AI", "montserrat": "MS", "aruba": "AW", "bonaire": "BQ",
    "bonaire sint eustatius and saba": "BQ", "saba": "BQ", "sint eustatius": "BQ", "french polynesia": "PF", "new caledonia": "NC", "french guiana": "GF",
    "guadeloupe": "GP", "martinique": "MQ", "reunion": "RE", "mayotte": "YT", "greenland": "GL", "faroe islands": "FO", "gibraltar": "GI",
    "falkland islands": "FK", "cook islands": "CK", "niue": "NU", "sao tome and principe": "ST", "palestinian territories": "PS", "taiwan": "TW",
    "united kingdom": "GB", "great britain": "GB", "netherlands": "NL", "kyrgyz republic": "KG", "kyrgyzstan": "KG", "slovak republic": "SK",
    "south sudan": "SS", "central african republic": "CF", "dominican republic": "DO", "dominica": "DM", "equatorial guinea": "GQ", "guinea bissau": "GW",
    "papua new guinea": "PG", "solomon islands": "SB", "marshall islands": "MH", "united arab emirates": "AE", "saudi arabia": "SA", "bosnia and herzegovina": "BA",
    "antigua and barbuda": "AG", "trinidad and tobago": "TT", "heard island and mcdonald islands": "HM", "norfolk island": "NF", "christmas island": "CX",
    "wallis and futuna": "WF", "saint pierre and miquelon": "PM", "pitcairn islands": "PN", "saint helena": "SH", "tristan da cunha": "SH", "ascension": "SH",
    "french saint martin": "MF", "cote divoire": "CI", "naoero": "NR", "nauru": "NR", "republic of congo": "CG", "svalbard": "SJ", "jersey": "JE", "guernsey": "GG", "isle of man": "IM", "andorra": "AD", "monaco": "MC", "san marino": "SM", "liechtenstein": "LI",
}
# a country advisory that also covers these places (State's China advisory covers Hong Kong and Macau; Israel's covers the West Bank and Gaza)
COVERS = {"CN": ["HK", "MO"], "IL": ["PS"], "FR": [], "NL": []}
# State's "French West Indies" advisory covers these (Saint Martin has its own)
GROUPS = {"french west indies": ["GP", "MQ", "BL", "MF"]}
WORDS = {1: "Exercise Normal Precautions", 2: "Exercise Increased Caution", 3: "Reconsider Travel", 4: "Do Not Travel"}


def norm(s):
    s = unicodedata.normalize("NFKD", html.unescape(s or "")).encode("ascii", "ignore").decode().lower()
    s = s.replace("&", " and ").replace("saint ", "saint ").replace("st. ", "st ")
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    s = re.sub(r"^the ", "", s)
    return re.sub(r"\s+", " ", s)


def get(url, **kw):
    r = requests.get(url, headers={**UA, **kw.pop("headers", {})}, timeout=kw.pop("timeout", 60), **kw)
    r.raise_for_status()
    return r


def names():
    M = {}
    try:
        J = get(NE, timeout=120).json()
        for f in J["features"]:
            p = f["properties"]
            iso = p.get("ISO_A2_EH") if p.get("ISO_A2_EH") not in (None, "-99") else p.get("ISO_A2")
            if not iso or iso == "-99":
                continue
            for k in ("NAME", "NAME_LONG", "ADMIN", "FORMAL_EN", "NAME_SORT", "NAME_ALT", "BRK_NAME", "GEOUNIT", "NAME_EN"):
                v = p.get(k)
                if v:
                    M.setdefault(norm(v), iso)
    except Exception as e:
        errs.append(f"Natural Earth: {e}")
    M.update(ALIAS)
    return M


def level(s):
    m = re.search(r"Level\s*([1-4])", s or "", re.I)
    if m:
        return int(m[1])
    for k, w in WORDS.items():
        if w.lower() in (s or "").lower():
            return k
    return None


def place(title):
    """'Mexico - Level 2: Exercise Increased Caution' -> 'Mexico'; 'Mexico Travel Advisory' -> 'Mexico'."""
    t = html.unescape(title or "").strip()
    t = re.split(r"\s+[-\u2013\u2014|:]\s+Level\s*\d|\s*Level\s*\d", t, maxsplit=1, flags=re.I)[0]
    t = re.sub(r"\s*travel advisory\s*$", "", t, flags=re.I)
    t = re.sub(r"\s*[-\u2013\u2014]\s*see summaries\s*$", "", t, flags=re.I)
    t = re.sub(r"\s*[-\u2013\u2014:|]\s*$", "", t)
    return t.strip()


def isos(pl, M):
    """Country codes a place name names: whole name first; else each part of 'A, B & C' / 'A and B' / 'A (B)'."""
    n = norm(pl)
    if n in GROUPS:
        return GROUPS[n], False
    if n in M:
        return [M[n]], True
    alt = norm(re.sub(r"\(.*?\)", "", pl))
    if alt in M:
        return [M[alt]], True
    parts = [norm(x) for x in re.split(r",|&|\band\b|\(|\)|/| - |\bsee summaries\b|\bincluding\b", pl, flags=re.I)]
    out = [M[p] for p in parts if p in M]
    return list(dict.fromkeys(out)), False


def ymd(s):
    if not s:
        return ""
    try:
        return parsedate_to_datetime(s).astimezone(timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        pass
    try:
        return datetime.strptime(s.strip(), "%a, %d %b %Y").strftime("%Y-%m-%d")
    except Exception:
        pass
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s)
    return f"{m[1]}-{m[2]}-{m[3]}" if m else ""


def why(h):
    """First paragraph of the advisory, e.g. 'Exercise increased caution in Trinidad and Tobago due to crime and terrorism. Some areas have increased risk.'"""
    P = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", x))).strip() for x in re.split(r"</p>", h or "")[:4]]
    P = [x for x in P if x and not re.match(r"(reissued|updated|this advisory)\b", x, re.I)]
    t = P[0] if P else ""
    t = re.sub(r"\s+([.,])", r"\1", t)
    t = re.sub(r"\s*Read the entire Travel Advisory\.?", "", t, flags=re.I).strip()
    return t[:240]


def from_rss():
    r = get(RSS, headers={"Accept": "application/rss+xml,application/xml,text/xml,*/*"})
    open(f"{OUT}/ta-raw.txt", "w").write(r.text[:6000])
    root = ET.fromstring(r.content)
    R = []
    for it in root.iter("item"):
        g = lambda k: (it.findtext(k) or "").strip()
        cats = [(c.get("domain") or "", (c.text or "").strip()) for c in it.findall("category")]
        lv = level(g("title")) or next((level(t) for d, t in cats if "level" in d.lower() or "threat" in d.lower()), None)
        R.append({"t": g("title"), "u": g("link"), "d": ymd(g("pubDate")), "lv": lv, "why": why(g("description")), "tag": [t for d, t in cats if "country" in d.lower()]})
    log("RSS items", len(R), "sample", R[:3])
    return R


def from_api():
    r = get(API, headers={"Accept": "application/json"})
    J = r.json()
    open(f"{OUT}/ta-raw.txt", "a").write("\n\nAPI\n" + json.dumps(J[:3] if isinstance(J, list) else J)[:6000])
    L = J if isinstance(J, list) else J.get("data") or J.get("items") or []
    R = []
    for x in L:
        k = {a.lower(): b for a, b in x.items()}
        t = k.get("title") or ""
        R.append({"t": t, "u": k.get("link") or "", "d": ymd(k.get("updated") or k.get("published") or ""), "lv": level(t) or level(k.get("summary") or ""), "tag": k.get("category") or []})
    log("API items", len(R), "sample", R[:3])
    return R


def main():
    os.makedirs(OUT, exist_ok=True)
    now = datetime.now(timezone.utc)
    prev = {}
    try:
        prev = get(f"{PAGES}/advisories.json", timeout=30).json()
    except Exception as e:
        log("no previous advisories.json:", e)
    R, src = [], ""
    for name, fn in (("travel.state.gov RSS", from_rss), ("State Department consular data API", from_api)):
        try:
            R = [x for x in fn() if x["lv"]]
            if len(R) >= 50:
                src = name
                break
            errs.append(f"{name}: only {len(R)} items with a level")
        except Exception as e:
            errs.append(f"{name}: {str(e)[:200]}")
            log(name, "failed:", e)
    if not src:
        if prev.get("c"):
            prev["err"] = "; ".join(errs)[:400]
            prev["stale"] = prev.get("stale") or now.strftime("%Y-%m-%dT%H:%MZ")
            json.dump(prev, open(f"{OUT}/advisories.json", "w"), separators=(",", ":"))
            log("kept last advisories.json:", errs)
        else:
            log("no advisories:", errs)
        return
    M = names()
    C, unk = {}, []
    for x in R:
        pl = place(x["t"])
        L, whole = isos(pl, M)
        if not L:
            unk.append(x["t"])
            continue
        for i, iso in enumerate(L):
            o = {"lv": x["lv"], "n": pl, "w": WORDS[x["lv"]], "u": x["u"], "d": x["d"]}
            if x.get("why"):
                o["y"] = x["why"]
            if not whole and i:
                o["via"] = L[0]
            old = C.get(iso)
            if old and not old.get("via") and o.get("via"):
                continue
            C[iso] = o
    for a, L in COVERS.items():
        if a in C:
            for b in L:
                if b not in C:
                    C[b] = {**C[a], "via": a}
    # level changes: keep the level it was for 30 days after this job first sees a change
    P = prev.get("c") or {}
    for iso, o in C.items():
        p = P.get(iso)
        if not p:
            continue
        if p.get("lv") != o["lv"]:
            o["was"], o["at"] = p["lv"], now.strftime("%Y-%m-%dT%H:%MZ")
        elif p.get("was") and p.get("at") and datetime.strptime(p["at"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc) > now - timedelta(days=30):
            o["was"], o["at"] = p["was"], p["at"]
    J = {"made": now.strftime("%Y-%m-%dT%H:%MZ"), "src": src, "n": len(C), "unk": unk, "err": "; ".join(errs)[:400], "c": dict(sorted(C.items()))}
    json.dump(J, open(f"{OUT}/advisories.json", "w"), separators=(",", ":"))
    log("advisories:", len(C), "countries;", "levels", {k: sum(1 for o in C.values() if o["lv"] == k) for k in (1, 2, 3, 4)}, "unmatched", unk, "errs", errs)


if __name__ == "__main__":
    main()
