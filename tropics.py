"""Code450 Airport Eval: hurricanes, typhoons and tropical weather (tropics.json) and offshore seas (seas.json).

Runs in the same hourly job after render.py and upper.py and adds to ./out:
  - tropics.json
      storms: every active storm from the National Hurricane Center (Atlantic, East Pacific) and the Central Pacific
              Hurricane Center (both listed in NHC's CurrentStorms.json), and from the Joint Typhoon Warning Center
              (West Pacific, Indian Ocean, Southern Hemisphere): position, wind, pressure, movement, forecast track with
              34/50/64 kt wind radii by quadrant, and the NHC cone (NHC/CPHC only; JTWC publishes no cone).
      wsp:    NHC wind speed probability areas (5-day, 34/50/64 kt), for "TS winds x% at this airport".
      gtwo:   NHC 7-day tropical weather outlook areas and points (2-day and 7-day chance of formation).
      jtwcAreas: JTWC suspect areas (LOW / MEDIUM / HIGH chance of a significant tropical cyclone within 24 h).
      pod:    NHC reconnaissance plan of the day (Hurricane Hunter flights), raw text and each flight.
  - seas.json: NWS offshore waters zones (outline, latest forecast periods, warnings) for overwater legs.
Every part is independent: if one source fails, the rest still publish and the failure is listed in "errs".
Sources are U.S. government (NOAA/NWS, U.S. Navy/Air Force JTWC), public. Awareness only, not for flight planning.
"""
import datetime as dt, html, io, json, math, os, re, sys, time, urllib.request, zipfile

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
SITE = "https://code450com.github.io/airport-eval-layers"
NHC = "https://www.nhc.noaa.gov"
JTWC = "https://www.metoc.navy.mil/jtwc"
UA = "Mozilla/5.0 (compatible; code450-airport-eval-layers; GitHub Action)"
BUA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
NOW = dt.datetime.now(dt.timezone.utc)
T0 = time.time()
BUDGET = 240          # seconds for the whole step; seas stops early so the hourly job stays quick
ERRS = []

def get(url, tries=3, browser=False, timeout=60):
    last = None
    for k in range(tries):
        try:
            h = {"User-Agent": BUA if browser else UA, "Accept": "*/*"}
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
                return r.read()
        except Exception as e:
            last = e; time.sleep(3 * (k + 1))
    raise last

def text(url, **k):
    return get(url, **k).decode("utf-8", "replace")

def pre(page):
    """Product text out of an NHC .shtml page (inside <pre>), or the page itself if it's plain text."""
    m = re.findall(r"<pre[^>]*>(.*?)</pre>", page, re.S | re.I)
    t = max(m, key=len) if m else page
    return html.unescape(re.sub(r"<[^>]+>", "", t))

def r2(v): return round(float(v), 2)

def simplify(ring, maxn=400):
    """Round to 0.01 degree, drop repeats, keep at most maxn points ([lon, lat] pairs)."""
    out = []
    for x, y in ring:
        p = [r2(x), r2(y)]
        if not out or out[-1] != p: out.append(p)
    if len(out) > maxn:
        s = len(out) / maxn; out = [out[int(i * s)] for i in range(maxn)] + [out[-1]]
    return out

# ---------------- time helpers ----------------
def ddhhmm(s, ref):
    """'081500' or '08/1500' (day, hour, minute UTC) -> datetime nearest to ref (handles month and year ends)."""
    s = s.replace("/", "")
    d, h, m = int(s[0:2]), int(s[2:4]), int(s[4:6]) if len(s) >= 6 else 0
    best = None
    for mo in (-1, 0, 1):
        y, mm = ref.year, ref.month + mo
        if mm < 1: y, mm = y - 1, 12
        if mm > 12: y, mm = y + 1, 1
        try: t = dt.datetime(y, mm, d, h, m, tzinfo=dt.timezone.utc)
        except ValueError: continue
        if best is None or abs((t - ref).total_seconds()) < abs((best - ref).total_seconds()): best = t
    return best

def ms(t): return int(t.timestamp() * 1000)

def latlon(la, ns, lo, ew):
    a = float(la) * (-1 if ns in "Ss" else 1); b = float(lo) * (-1 if ew in "Ww" else 1)
    if b > 180: b -= 360
    return round(a, 2), round(b, 2)

# ---------------- NHC forecast advisory (TCM) ----------------
RAD = re.compile(r"^\s*(64|50|34)\s*KT\.*\s*(\d+)\s*NE\s+(\d+)\s*SE\s+(\d+)\s*SW\s+(\d+)\s*NW", re.M)

def parse_tcm(t, ref):
    """NHC/CPHC forecast advisory -> list of track points {t, la, lo, kt, r34, r50, r64, k}.
    k: 'now', 'fc' (forecast) or 'ol' (outlook, days 4-5); x: post/extratropical, remnant, inland or dissipated."""
    pts = []
    m = re.search(r"CENTER LOCATED NEAR\s+([\d.]+)([NS])\s+([\d.]+)([EW])\s+AT\s+(\d\d/\d{4})Z", t)
    blocks = []
    if m:
        end = re.search(r"\n\s*(?:REPEAT\.\.\.CENTER|FORECAST VALID)", t[m.end():])
        blocks.append(("now", m.group(5), m.groups()[:4], t[m.end(): m.end() + (end.start() if end else 1500)]))
    for f in re.finditer(r"(FORECAST|OUTLOOK) VALID\s+(\d\d/\d{4})Z\s+([\d.]+)([NS])\s+([\d.]+)([EW])(.*?)(?=\n\s*\n|\Z)", t, re.S):
        blocks.append(("fc" if f.group(1) == "FORECAST" else "ol", f.group(2), f.groups()[2:6], f.group(0)))
    for k, tt, ll, body in blocks:
        la, lo = latlon(*ll)
        w = re.search(r"MAX (?:SUSTAINED )?WINDS?\s+(\d+)\s*KT", body)
        p = {"t": ms(ddhhmm(tt, ref)), "la": la, "lo": lo, "kt": int(w.group(1)) if w else None, "k": k}
        for r in RAD.finditer(body):
            p["r" + r.group(1)] = [int(r.group(i)) for i in range(2, 6)]
        x = re.search(r"(POST-TROP/EXTRATROP|POST-TROP/REMNT LOW|POST-TROPICAL|EXTRATROPICAL|REMNANT LOW|INLAND|DISSIPATED)", body)
        if x: p["x"] = x.group(1)
        pts.append(p)
    pr = re.search(r"MINIMUM CENTRAL PRESSURE\s+(\d+)\s*MB", t)
    nx = re.search(r"NEXT ADVISORY AT\s+(\d\d/\d{4})Z", t)
    return pts, (int(pr.group(1)) if pr else None), (ms(ddhhmm(nx.group(1), ref)) if nx else None)

# ---------------- KMZ helpers ----------------
def kml_of(b):
    if b[:2] == b"PK":
        z = zipfile.ZipFile(io.BytesIO(b))
        n = [x for x in z.namelist() if x.lower().endswith(".kml")]
        return z.read(n[0]).decode("utf-8", "replace") if n else ""
    return b.decode("utf-8", "replace")

def coords(s):
    out = []
    for c in s.split():
        v = c.split(",")
        if len(v) >= 2:
            try: out.append([float(v[0]), float(v[1])])
            except ValueError: pass
    return out

def kml_polys(k):
    """[(placemark_text, [outer rings])] for every Placemark with polygons."""
    res = []
    for pm in re.findall(r"<Placemark\b.*?</Placemark>", k, re.S):
        rings = [coords(c) for c in re.findall(r"<outerBoundaryIs>.*?<coordinates>(.*?)</coordinates>", pm, re.S)]
        rings = [r for r in rings if len(r) >= 3]
        if rings: res.append((pm, rings))
    return res

def kml_lines(k):
    return [coords(c) for c in re.findall(r"<LineString>.*?<coordinates>(.*?)</coordinates>", k, re.S)]

def pm_value(pm):
    """Probability band of a wind speed probability placemark, e.g. '<5%', '5-10%', '90%' -> lower bound number."""
    for tag in ("name", "styleUrl", "description", "SimpleData"):
        for v in re.findall(rf"<{tag}[^>]*>(.*?)</{tag}>", pm, re.S):
            v = html.unescape(re.sub(r"<[^>]+>", " ", v))
            m = re.search(r"(<\s*)?(\d{1,3})\s*(?:-\s*\d{1,3})?\s*%", v) or re.search(r"(<\s*)?\b(\d{1,3})\b", v)
            if m:
                n = int(m.group(2))
                if 0 <= n <= 100: return 0 if m.group(1) else n
    return None

# ---------------- NHC / CPHC storms ----------------
def nhc_storms():
    J = json.loads(get(f"{NHC}/CurrentStorms.json"))
    out, wsp_urls = [], {}
    for s in J.get("activeStorms") or []:
        try:
            sid = s.get("id", "")
            iss = (s.get("lastUpdate") or "").replace(".000Z", "Z")
            st = {"id": sid, "src": "CPHC" if sid[:2].lower() == "cp" else "NHC", "basin": sid[:2].upper(), "name": s.get("name"),
                  "cls": s.get("classification"), "kt": num(s.get("intensity")), "mb": num(s.get("pressure")),
                  "la": num(s.get("latitude_numeric")), "lo": num(s.get("longitude_numeric")),
                  "dir": num(s.get("movementDir")), "kts": round(num(s.get("movementSpeed")) * 0.869) if num(s.get("movementSpeed")) is not None else None,
                  "iss": iss, "adv": (s.get("publicAdvisory") or {}).get("advNum")}
            st["url"] = (s.get("forecastGraphics") or {}).get("url") or (s.get("publicAdvisory") or {}).get("url")
            ref = dt.datetime.fromisoformat(iss.replace("Z", "+00:00")) if iss else NOW
            fa = (s.get("forecastAdvisory") or {}).get("url")
            if fa:
                try:
                    trk, mb, nx = parse_tcm(pre(text(fa)), ref)
                    st["trk"] = trk; st["nx"] = nx
                    if mb and not st["mb"]: st["mb"] = mb
                except Exception as e: ERRS.append(f"{sid} forecast advisory: {e}")
            tc = (s.get("trackCone") or {}).get("kmzFile")
            if tc:
                try:
                    P = kml_polys(kml_of(get(tc)))
                    if P: st["cone"] = [simplify(r, 500) for r in max(P, key=lambda p: sum(len(r) for r in p[1]))[1]]
                except Exception as e: ERRS.append(f"{sid} cone: {e}")
            if not st.get("trk"):
                ft = (s.get("forecastTrack") or {}).get("kmzFile")
                if ft:
                    try:
                        L = kml_lines(kml_of(get(ft)))
                        if L: st["line"] = simplify(max(L, key=len), 200)
                    except Exception as e: ERRS.append(f"{sid} track: {e}")
            w = s.get("windSpeedProbabilitiesGIS") or {}
            for kt in ("34", "50", "64"):
                u = w.get(f"kmzFile{kt}kt")
                if u: wsp_urls.setdefault(kt, set()).add(u)
            out.append(st)
        except Exception as e:
            ERRS.append(f"storm {s.get('id')}: {e}")
    wsp = {}
    for kt, us in wsp_urls.items():
        bands = []
        for u in us:
            try:
                for pm, rings in kml_polys(kml_of(get(u))):
                    v = pm_value(pm)
                    if v is None: continue
                    bands.append({"p": v, "rings": [simplify(r, 600) for r in rings]})
            except Exception as e: ERRS.append(f"wind probabilities {kt} kt: {e}")
        if bands: wsp[kt] = sorted(bands, key=lambda b: b["p"])
    return out, wsp

def num(v):
    try: return float(v) if v not in (None, "") else None
    except (TypeError, ValueError): return None

# ---------------- NHC 7-day outlook (shapefile) ----------------
def gtwo():
    import shapefile  # pyshp
    z = zipfile.ZipFile(io.BytesIO(get(f"{NHC}/xgtwo/gtwo_shapefiles.zip")))
    names = z.namelist(); out = []
    for shp in [n for n in names if n.lower().endswith(".shp")]:
        base = shp[:-4]
        def part(ext):
            m = [n for n in names if n.lower() == (base + ext).lower()]
            return io.BytesIO(z.read(m[0])) if m else None
        r = shapefile.Reader(shp=part(".shp"), shx=part(".shx"), dbf=part(".dbf"))
        flds = [f[0] for f in r.fields[1:]]
        kind = "area" if "area" in shp.lower() else "point" if "point" in shp.lower() else "line" if "line" in shp.lower() else ""
        for sr in r.shapeRecords():
            a = {k.upper(): (v.strip() if isinstance(v, str) else v) for k, v in zip(flds, sr.record)}
            def f(*keys):
                for k in a:
                    if all(x in k for x in keys): return a[k]
                return None
            e = {"kind": kind or ("area" if sr.shape.shapeType in (5, 15, 25) else "point" if sr.shape.shapeType in (1, 11, 21) else "line"),
                 "basin": f("BASIN"), "n": f("AREA") or f("NUM") or f("ID"),
                 "p2": f("PROB2"), "r2": f("RISK2"), "p7": f("PROB7"), "r7": f("RISK7")}
            pts = [list(p) for p in sr.shape.points]
            if e["kind"] == "area":
                parts = list(sr.shape.parts) + [len(pts)]
                e["rings"] = [simplify(pts[parts[i]:parts[i + 1]], 200) for i in range(len(parts) - 1)]
            elif e["kind"] == "point" and pts:
                e["pt"] = [r2(pts[0][0]), r2(pts[0][1])]
            else:
                e["line"] = simplify(pts, 100)
            out.append(e)
    return out

# ---------------- NHC recon plan of the day ----------------
POD_KEYS = {"A": "fix", "B": "mission", "C": "dep", "D": "pos", "E": "window", "F": "alt", "G": "profile", "H": "wra"}

def pod():
    raw = pre(text(f"{NHC}/text/MIAREPRPD.shtml")).strip("\n")
    lines = raw.split("\n"); flights = []; i = 0
    while i < len(lines):
        hs = [m for m in re.finditer(r"FLIGHT\s+(ONE|TWO|THREE|FOUR|FIVE|SIX)\s*-+\s*([A-Z]+ ?\d+)?", lines[i])]
        if not hs: i += 1; continue
        cols = [m.start() for m in hs] + [10 ** 6]
        F = [{"flt": hs[k].group(1), "cs": (hs[k].group(2) or "").strip()} for k in range(len(hs))]
        sec = section(lines, i)
        j = i + 1
        while j < len(lines) and not re.search(r"FLIGHT\s+(ONE|TWO|THREE|FOUR|FIVE|SIX)", lines[j]) and not re.match(r"\s*\d\.\s|\s*[A-Z]{2,}.*OUTLOOK|\s*\$\$", lines[j]):
            for k in range(len(hs)):
                seg = lines[j][cols[k]:cols[k + 1]] if len(hs) > 1 else lines[j]
                m = re.match(r"\s*([A-H])\.\s*(.*)", seg)
                if m:
                    key = POD_KEYS.get(m.group(1)); F[k][key] = (F[k].get(key, "") + " " + m.group(2).strip()).strip()
                elif seg.strip() and F[k].get("_last"):
                    F[k][F[k]["_last"]] += " " + seg.strip()
                if m: F[k]["_last"] = POD_KEYS.get(m.group(1))
            j += 1
        for f in F:
            f.pop("_last", None); f["sec"] = sec
            m = re.search(r"([\d.]+)([NS])\s+([\d.]+)([EW])", f.get("pos", ""))
            if m: f["ll"] = list(latlon(*m.groups()))
            m = re.search(r"(?:(SFC)|([\d,]+))\s*(?:FT)?\s*TO\s*([\d,]+)\s*FT", f.get("alt", ""))
            if m: f["lo_ft"] = 0 if m.group(1) else int(m.group(2).replace(",", "")); f["hi_ft"] = int(m.group(3).replace(",", ""))
            m = re.search(r"(\d\d/\d{4})Z\s*TO\s*(\d\d/\d{4})Z", f.get("window", ""))
            if m: f["w"] = [ms(ddhhmm(m.group(1), NOW)), ms(ddhhmm(m.group(2), NOW))]
            m = re.search(r"(\d\d/\d{4})Z", f.get("dep", ""))
            if m: f["t_dep"] = ms(ddhhmm(m.group(1), NOW))
            flights.append(f)
        i = j
    iss = re.search(r"(\d{3,4} (?:AM|PM) [A-Z]{3} \w{3} \w{3} \d+ \d{4})", raw)
    return {"raw": raw[:6000], "iss": iss.group(1) if iss else None, "flights": flights}

def section(lines, i):
    for k in range(i, -1, -1):
        m = re.search(r"(ATLANTIC|CARIBBEAN|GULF|PACIFIC)", lines[k])
        if m and re.match(r"\s*(I+\.|[0-9]+\.|PART)", lines[k]): return m.group(1).title()
    return None

# ---------------- JTWC ----------------
JQ = {"NORTHEAST": 0, "SOUTHEAST": 1, "SOUTHWEST": 2, "NORTHWEST": 3}

def parse_jtwc(t, ref):
    """JTWC tropical cyclone warning text -> storm dict, or None."""
    h = re.search(r"\b(SUPER TYPHOON|TYPHOON|TROPICAL STORM|TROPICAL DEPRESSION|TROPICAL CYCLONE|CYCLONE|HURRICANE|SUBTROPICAL STORM)\s+(\d{2}[A-Z])\s*(?:\(([A-Z-]+)\))?\s*WARNING NR\s*(\d+)", t)
    if not h: return None
    hd = re.search(r"\b(WT[A-Z]{2}\d\d)\s+PGTW\s+(\d{6})", t)
    ref = ddhhmm(hd.group(2), ref) if hd else ref
    cls = {"SUPER TYPHOON": "STY", "TYPHOON": "TY", "TROPICAL STORM": "TS", "TROPICAL DEPRESSION": "TD", "CYCLONE": "TC", "TROPICAL CYCLONE": "TC", "HURRICANE": "HU", "SUBTROPICAL STORM": "SS"}[h.group(1)]
    num = h.group(2)
    bas = {"W": "WP", "A": "IO", "B": "IO", "S": "SH", "P": "SH", "E": "EP", "C": "CP"}.get(num[-1], "WP")
    blocks = re.split(r"\n\s*(?=\d+\s*HRS,?\s*VALID AT:)", t)
    trk = []
    for bi, b in enumerate(blocks):
        m = re.search(r"(\d{6})Z\s*-+\s*(?:NEAR\s*)?([\d.]+)([NS])\s+([\d.]+)([EW])", b)
        if not m: continue
        la, lo = latlon(*m.groups()[1:])
        w = re.search(r"MAX SUSTAINED WINDS\s*-\s*(\d+)\s*KT", b)
        p = {"t": ms(ddhhmm(m.group(1), ref)), "la": la, "lo": lo, "kt": int(w.group(1)) if w else None, "k": "now" if bi == 0 else "fc"}
        for r in re.finditer(r"RADIUS OF\s+0?(34|35|50|64)\s*KT WINDS\s*-\s*(.*?)(?=RADIUS OF|REPEAT POSIT|DISSIPAT|VECTOR|\n\s*\n|\Z)", b, re.S):
            q = [None] * 4
            for nm, qd in re.findall(r"(\d+)\s*NM\s*(NORTHEAST|SOUTHEAST|SOUTHWEST|NORTHWEST)\s*QUADRANT", r.group(2)):
                q[JQ[qd]] = int(nm)
            if all(v is None for v in q):
                c = re.match(r"\s*(\d+)\s*NM", r.group(2))
                if c: q = [int(c.group(1))] * 4
            if any(v is not None for v in q):
                p["r" + ("34" if r.group(1) == "35" else r.group(1))] = [v or 0 for v in q]
        if re.search(r"DISSIPAT|EXTRATROPICAL", b) and bi: p["x"] = "DISSIPATED" if "DISSIPAT" in b else "EXTRATROPICAL"
        trk.append(p)
    if not trk: return None
    mv = re.search(r"MOVEMENT PAST SIX HOURS\s*-\s*(\d+)\s*DEGREES AT\s*(\d+)\s*KTS", t)
    n = trk[0]
    return {"id": num, "src": "JTWC", "basin": bas, "name": (h.group(3) or "").title() or None, "cls": cls, "kt": n.get("kt"), "mb": None,
            "la": n["la"], "lo": n["lo"], "dir": int(mv.group(1)) if mv else None, "kts": int(mv.group(2)) if mv else None,
            "iss": dt.datetime.fromtimestamp(n["t"] / 1000, dt.timezone.utc).isoformat().replace("+00:00", "Z"), "adv": h.group(4).lstrip("0") or "0",
            "trk": trk, "url": f"{JTWC}/jtwc.html"}

def jtwc():
    storms, areas = [], []
    try: rss = text(f"{JTWC}/rss/jtwc.rss", browser=True)
    except Exception as e: ERRS.append(f"JTWC feed: {e}"); rss = ""
    urls = []
    for u in re.findall(r"https?://[^\s\"'<>]+?\.txt", html.unescape(rss)):
        n = u.rsplit("/", 1)[-1].lower()
        if n.startswith(("ab", "wtxs", "wtps")) and "web" not in n: continue
        if n.startswith("ab"): continue
        if re.match(r"[a-z]{2}\d{4}web\.txt", n) and u not in urls: urls.append(u)
    for u in urls:
        try:
            s = parse_jtwc(text(u, browser=True), NOW)
            if s and not any(x["id"] == s["id"] for x in storms): storms.append(s)
        except Exception as e: ERRS.append(f"JTWC warning {u.rsplit('/', 1)[-1]}: {e}")
    for f in ("abpwweb.txt", "abioweb.txt"):
        try: areas += jtwc_areas(text(f"{JTWC}/products/{f}", browser=True), "WP" if "pw" in f else "IO")
        except Exception as e: ERRS.append(f"JTWC {f}: {e}")
    return storms, areas

def jtwc_areas(t, bas):
    out = []
    t = re.sub(r"\s+", " ", t)
    for para in re.split(r"(?=\(\d+\)\s)", t):
        if not re.match(r"\(\d+\)", para): continue
        if re.search(r"NO OTHER SUSPECT AREAS|SEE PARA|WARNING NR", para) and not re.search(r"INVEST|AREA OF CONVECTION", para): continue
        pos = re.findall(r"(?:NOW LOCATED|LOCATED|NEAR)\s+(?:NEAR\s+)?([\d.]+)([NS])\s+([\d.]+)([EW])", para)
        ch = re.findall(r"\b(LOW|MEDIUM|HIGH)\b", para)
        if not pos or not ch: continue
        la, lo = latlon(*pos[-1] if "NOW LOCATED" in para else pos[0])
        inv = re.search(r"INVEST\s+(\d{2}[A-Z])", para)
        out.append({"la": la, "lo": lo, "c": ch[-1].title(), "id": inv.group(1) if inv else None, "basin": "SH" if la < 0 else bas, "txt": para.strip()[:700]})
    return out

# ---------------- NWS offshore waters (seas) ----------------
def seas(prev):
    zones = None
    if prev and prev.get("zones") and prev.get("geo_at") and NOW.timestamp() - prev["geo_at"] < 7 * 86400:
        zones = [{"id": z["id"], "name": z["name"], "rings": z["rings"]} for z in prev["zones"]]; geo_at = prev["geo_at"]
    if not zones:
        J = json.loads(get("https://api.weather.gov/zones?type=offshore&include_geometry=true", tries=2, timeout=60))
        zones = []
        for f in J.get("features") or []:
            p = f.get("properties") or {}; g = f.get("geometry")
            zid = p.get("id") or (f.get("id") or "").rsplit("/", 1)[-1]
            if not zid: continue
            if not g and time.time() - T0 < BUDGET * 0.6:
                try: g = json.loads(get(f"https://api.weather.gov/zones/offshore/{zid}", tries=1, timeout=20)).get("geometry")
                except Exception: g = None
            if not g: continue
            rings = [r[0] for r in g["coordinates"]] if g["type"] == "MultiPolygon" else [g["coordinates"][0]] if g["type"] == "Polygon" else []
            zones.append({"id": zid, "name": p.get("name"), "rings": [simplify(r, 80) for r in rings]})
        geo_at = int(NOW.timestamp())
    ok = 0
    for z in zones:
        if time.time() - T0 > BUDGET: print("  seas: time budget reached"); break
        try:
            t = text(f"https://tgftp.nws.noaa.gov/data/forecasts/marine/offshore/{z['id'][:2].lower()}/{z['id'].lower()}.txt", tries=1, timeout=15)
            z.update(parse_off(t)); ok += 1
        except Exception: pass
    print(f"  offshore zones {len(zones)}, forecasts {ok}")
    return {"made": NOW.isoformat(timespec="minutes"), "geo_at": geo_at, "zones": zones}

def parse_off(t):
    t = t.replace("\r", "")
    iss = re.search(r"^\s*(\d{3,4} (?:AM|PM) [A-Z]{3,4} \w{3} \w{3} \d+ \d{4})", t, re.M)
    warn = sorted(set(w.strip().title() for w in re.findall(r"\.\.\.([A-Z /]*(?:WARNING|WATCH|ADVISORY))\.\.\.", t)))
    per = []
    for m in re.finditer(r"^\.([A-Z][A-Z .]+?)\.\.\.(.*?)(?=^\.[A-Z]|^\$\$|\Z)", t, re.M | re.S):
        per.append([m.group(1).strip().title(), re.sub(r"\s+", " ", m.group(2)).strip()[:400]])
        if len(per) >= 4: break
    return {"iss": iss.group(1) if iss else None, "warn": warn, "per": per}

# ---------------- main ----------------
def main():
    os.makedirs(OUT, exist_ok=True)
    T = {"made": NOW.isoformat(timespec="minutes"), "storms": [], "wsp": {}, "gtwo": [], "jtwcAreas": [], "pod": None,
         "src": "NOAA NHC and CPHC, U.S. Navy/Air Force JTWC"}
    try:
        T["storms"], T["wsp"] = nhc_storms(); print("  NHC/CPHC storms", len(T["storms"]))
    except Exception as e: ERRS.append(f"NHC storms: {e}")
    try:
        s, a = jtwc(); T["storms"] += s; T["jtwcAreas"] = a; print("  JTWC storms", len(s), "areas", len(a))
    except Exception as e: ERRS.append(f"JTWC: {e}")
    try: T["gtwo"] = gtwo(); print("  outlook items", len(T["gtwo"]))
    except Exception as e: ERRS.append(f"NHC outlook: {e}")
    try: T["pod"] = pod(); print("  recon flights", len(T["pod"]["flights"]))
    except Exception as e: ERRS.append(f"NHC recon plan: {e}")
    prev = None
    try: prev = json.loads(get(f"{SITE}/seas.json", tries=1))
    except Exception: pass
    sea = None
    try: sea = seas(prev)
    except Exception as e:
        ERRS.append(f"offshore seas: {e}")
        if prev: sea = prev
    T["errs"] = ERRS
    json.dump(T, open(os.path.join(OUT, "tropics.json"), "w"), separators=(",", ":"))
    if sea: json.dump(sea, open(os.path.join(OUT, "seas.json"), "w"), separators=(",", ":"))
    mp = os.path.join(OUT, "manifest.json")
    man = json.load(open(mp)) if os.path.exists(mp) else {"made": T["made"]}
    man["trop"] = {"file": "tropics.json", "made": T["made"], "storms": len(T["storms"]), "errs": len(ERRS)}
    if sea: man["seas"] = {"file": "seas.json", "made": sea.get("made")}
    json.dump(man, open(mp, "w"), indent=1)
    for e in ERRS: print("  !", e)
    print(f"tropics done in {time.time() - T0:.0f} s")

if __name__ == "__main__":
    main()
