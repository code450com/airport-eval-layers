"""Code450 Airport Eval: severe thunderstorm inputs for the page's blended storm forecast (storms.json).

Runs in the same hourly job after render.py, upper.py and tropics.py and adds to ./out:
  - storms.json
      otlk:  SPC convective outlooks. d1/d2: categorical + tornado/wind/hail probabilities (with significant-severe
             hatching); d3: categorical + severe probability; d4..d8: severe probability. Each area is [value, rings]
             with rings as [lon, lat] lists (holes included; point-in-area is even-odd over all rings of one area).
      ww:    tornado / severe thunderstorm watches in force (NWS county areas, from the NWS GIS watch/warning service).
      md:    SPC mesoscale discussions in force, with the chance of a watch, what it concerns and SPC's summary.
      rpt:   SPC storm reports since 12Z (tornado T, wind W, hail H).
      mrms:  NOAA MRMS cells (0.1 degree) with hail in the last hour (MESH, inches) and the chance of lightning in the
             next 30 minutes (%), only where hail >= 0.5 in or lightning >= 20%.
The page also reads the live NWS warning shapes and (when your Cloudflare helper has /storm) fresher watches, MDs and
reports. Every part is independent: if one source fails, the rest still publish and the failure is listed in "errs".
Sources: NOAA SPC, NWS, MRMS (public). Awareness only, not for flight planning.
"""
import datetime as dt, gzip, html, json, os, re, time, urllib.parse, urllib.request
import numpy as np

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
SPC = "https://www.spc.noaa.gov"
GIS = "https://mapservices.weather.noaa.gov"
MRMS = "https://noaa-mrms-pds.s3.amazonaws.com"
UA = "Mozilla/5.0 (compatible; code450-airport-eval-layers; GitHub Action)"
NOW = dt.datetime.now(dt.timezone.utc)
ERRS = []

def get(url, tries=3, timeout=60):
    last = None
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"}), timeout=timeout) as r:
                return r.read()
        except Exception as e:
            last = e; time.sleep(3 * (k + 1))
    raise last

def jget(url): return json.loads(get(url).decode("utf-8", "replace"))

def rdp(pts, eps):
    """Douglas-Peucker on [x, y] points."""
    if len(pts) < 4: return pts
    keep = [False] * len(pts); keep[0] = keep[-1] = True; st = [(0, len(pts) - 1)]
    while st:
        a, b = st.pop(); ax, ay = pts[a]; bx, by = pts[b]; dx, dy = bx - ax, by - ay; L = (dx * dx + dy * dy) ** .5; m, mi = 0, -1
        for i in range(a + 1, b):
            d = abs(dy * (pts[i][0] - ax) - dx * (pts[i][1] - ay)) / L if L > 1e-6 else ((pts[i][0] - ax) ** 2 + (pts[i][1] - ay) ** 2) ** .5   # closed ring: distance to the start
            if d > m: m, mi = d, i
        if m > eps and mi > 0: keep[mi] = True; st += [(a, mi), (mi, b)]
    return [p for p, k in zip(pts, keep) if k]

def ring(r, eps=0.02):
    out = []
    for x, y in r:
        p = [round(float(x), 2), round(float(y), 2)]
        if not out or out[-1] != p: out.append(p)
    out = rdp(out, eps)
    return out if len(out) >= 4 else None

def rings_of(g, eps=0.02):
    if not g: return []
    t, c = g.get("type"), g.get("coordinates") or []
    if t == "GeometryCollection": return [r for x in g.get("geometries") or [] for r in rings_of(x, eps)]
    polys = [c] if t == "Polygon" else c if t == "MultiPolygon" else []
    return [x for p in polys for r in p for x in [ring(r, eps)] if x]

def iso(s):
    """SPC 'YYYYMMDDHHMM' -> ISO Z."""
    s = re.sub(r"\D", "", str(s or ""))
    if len(s) < 12: return None
    return dt.datetime.strptime(s[:12], "%Y%m%d%H%M").replace(tzinfo=dt.timezone.utc).isoformat().replace("+00:00", "Z")

CAT = {"TSTM": 1, "MRGL": 2, "SLGT": 3, "ENH": 4, "MDT": 5, "HIGH": 6}
CAT_DN = {2: 1, 3: 2, 4: 3, 5: 4, 6: 5, 8: 6}

def outlook(day, kind):
    J = jget(f"{SPC}/products/{'exper/day4-8' if day >= 4 else 'outlook'}/day{day}{'prob' if day >= 4 else 'otlk_' + kind}.nolyr.geojson")
    F = J.get("features") or []
    if F and day == 1 and kind == "cat": print("  SPC sample geometry:", (F[0].get("geometry") or {}).get("type"), [ (f.get("geometry") or {}).get("type") for f in F][:6])
    A, meta = [], {}
    for f in F:
        p = f.get("properties") or {}; lab = str(p.get("LABEL") or "").strip().upper(); R = rings_of(f.get("geometry"))
        if not R: continue
        if not meta: meta = {"valid": iso(p.get("VALID")), "exp": iso(p.get("EXPIRE")), "iss": iso(p.get("ISSUE"))}
        if kind == "cat":
            v = CAT.get(lab) or CAT_DN.get(int(p.get("DN") or 0))
            if v: A.append([v, R])
        elif lab in ("SIGN", "SIGPROB") or "SIG" in lab:
            A.append(["sig", R])
        else:
            try: v = float(lab); v = round(v * 100) if v < 1 else round(v)
            except ValueError: v = int(p.get("DN") or 0)
            if v: A.append([v, R])
    return A, meta

def outlooks():
    O = {}
    for d, kinds in ((1, ("cat", "torn", "wind", "hail")), (2, ("cat", "torn", "wind", "hail")), (3, ("cat", "prob"))):
        o = {}
        for k in kinds:
            try:
                A, m = outlook(d, k); o[k] = A
                if m and "valid" not in o: o.update(m)
            except Exception as e: ERRS.append(f"SPC day {d} {k}: {e}")
        O[f"d{d}"] = o
    for d in range(4, 9):
        try: A, m = outlook(d, "prob"); O[f"d{d}"] = {"prob": A, **m}
        except Exception as e: ERRS.append(f"SPC day {d}: {e}")
    return O

def watches():
    q = urllib.parse.urlencode({"where": "phenom IN ('TO','SV') AND sig='A'", "outFields": "phenom,event,expiration,ends,onset,url",
                                "returnGeometry": "true", "maxAllowableOffset": "0.02", "geometryPrecision": "2", "outSR": "4326", "f": "geojson"})
    J = jget(f"{GIS}/eventdriven/rest/services/WWA/watch_warn_adv/MapServer/1/query?{q}")
    by = {}
    for f in J.get("features") or []:
        p = f.get("properties") or {}; end = p.get("ends") or p.get("expiration"); k = (p.get("phenom"), end)
        w = by.setdefault(k, {"ph": p.get("phenom"), "ev": p.get("event"), "end": end, "on": p.get("onset"), "rings": []})
        w["rings"] += rings_of(f.get("geometry"), 0.01)
        m = re.search(r"(?:WW|watch)\D{0,6}(\d{1,4})", str(p.get("url") or ""), re.I)
        if m and "n" not in w: w["n"] = int(m.group(1))
    if J.get("features"): print("  watch sample properties:", J["features"][0].get("properties"))
    return list(by.values())

def md_text(n):
    t = get(f"{SPC}/products/md/md{n:04d}.html").decode("utf-8", "replace")
    m = re.findall(r"<pre[^>]*>(.*?)</pre>", t, re.S | re.I); t = html.unescape(re.sub(r"<[^>]+>", "", max(m, key=len) if m else t))
    g = lambda rx: (re.search(rx, t, re.S | re.I) or [None, None])[1]
    pct = g(r"Probability of Watch Issuance\.\.\.(\d+)\s*percent")
    v = re.search(r"Valid\s+(\d{2})(\d{2})(\d{2})Z\s*-\s*(\d{2})(\d{2})(\d{2})Z", t, re.I)
    def vt(d, h, mi):
        x = NOW.replace(day=1, hour=int(h), minute=int(mi), second=0, microsecond=0)
        try: x = x.replace(day=int(d))
        except ValueError: pass
        if x - NOW > dt.timedelta(days=15): x = (x.replace(day=1) - dt.timedelta(days=1)).replace(day=int(d))
        return x.isoformat().replace("+00:00", "Z")
    clean = lambda s: re.sub(r"\s+", " ", s or "").strip()
    return {"pct": int(pct) if pct else None, "con": clean(g(r"Concerning\.\.\.(.*?)\n\s*\n")), "sum": clean(g(r"SUMMARY\.\.\.(.*?)\n\s*\n"))[:400],
            "v0": vt(*v.group(1, 2, 3)) if v else None, "v1": vt(*v.group(4, 5, 6)) if v else None}

def mds():
    q = urllib.parse.urlencode({"where": "1=1", "outFields": "name,folderpath,popupinfo", "returnGeometry": "true", "maxAllowableOffset": "0.02",
                                "geometryPrecision": "2", "outSR": "4326", "f": "geojson"})
    J = jget(f"{GIS}/vector/rest/services/outlooks/spc_mesoscale_discussion/MapServer/0/query?{q}")
    out = []
    for f in J.get("features") or []:
        p = f.get("properties") or {}; s = " ".join(str(p.get(k) or "") for k in ("name", "popupinfo", "folderpath"))
        m = re.search(r"md(\d{3,4})\.html", s, re.I) or re.search(r"(\d{3,4})", str(p.get("name") or ""))
        if not m: continue
        d = {"n": int(m.group(1)), "rings": rings_of(f.get("geometry"))}
        try: d.update(md_text(d["n"]))
        except Exception as e: ERRS.append(f"MD {d['n']} text: {e}")
        if d.get("con") and not d.get("pct") and not re.search(r"severe|tornado|thunder|watch", d["con"], re.I): continue   # winter weather, heavy rain, snow squall MDs
        out.append(d)
    if J.get("features"): print("  MD sample properties:", {k: str(v)[:120] for k, v in J["features"][0]["properties"].items()})
    return out

def reports():
    t = get(f"{SPC}/climo/reports/today.csv").decode("utf-8", "replace")
    base = NOW.replace(hour=12, minute=0, second=0, microsecond=0)
    if NOW.hour < 12: base -= dt.timedelta(days=1)
    out, k = [], None
    for ln in t.splitlines():
        c = [x.strip() for x in ln.split(",")]
        if c and c[0].lower() == "time":
            h = (c[1] if len(c) > 1 else "").lower(); k = "T" if "scale" in h else "W" if "speed" in h else "H" if "size" in h else None; continue
        if not k or len(c) < 7 or not re.fullmatch(r"\d{3,4}", c[0]): continue
        try: la, lo = float(c[5]), float(c[6])
        except ValueError: continue
        hh, mm = int(c[0][:-2] or 0), int(c[0][-2:]); at = base.replace(hour=hh, minute=mm)
        if hh < 12: at += dt.timedelta(days=1)
        mag = c[1]
        if k == "H":
            try: mag = round(int(mag) / 100, 2)
            except ValueError: mag = None
        elif k == "W":
            try: mag = int(mag)
            except ValueError: mag = None
        out.append({"k": k, "t": int(at.timestamp() * 1000), "m": mag, "la": la, "lo": lo, "loc": f"{c[2]}, {c[4]}"})
    return out

def mrms_latest(prod):
    for back in (0, 1):
        day = (NOW - dt.timedelta(days=back)).strftime("%Y%m%d")
        xml = get(f"{MRMS}/?list-type=2&prefix=CONUS/{prod}/{day}/").decode(); keys = re.findall(r"<Key>([^<]+)</Key>", xml)
        while "<IsTruncated>true</IsTruncated>" in xml:
            tok = re.search(r"<NextContinuationToken>([^<]+)<", xml).group(1)
            xml = get(f"{MRMS}/?list-type=2&prefix=CONUS/{prod}/{day}/&continuation-token={urllib.parse.quote(tok, safe='')}").decode()
            keys += re.findall(r"<Key>([^<]+)</Key>", xml)
        if keys: return sorted(keys)[-1]
    raise RuntimeError("no MRMS " + prod)

def mrms_grid(prod):
    import pygrib
    key = mrms_latest(prod); tmp = os.path.join(OUT, "_st.grib2"); open(tmp, "wb").write(gzip.decompress(get(f"{MRMS}/{key}")))
    g = pygrib.open(tmp).read(1)[0]; v = np.asarray(g.values, float); lat, lon = g.latlons(); os.remove(tmp)
    la_n, lo_w = float(lat[0, 0]), float(lon[0, 0]) - (360 if lon[0, 0] > 180 else 0)
    if lat[0, 0] < lat[-1, 0]: v = v[::-1]; la_n = float(lat[-1, 0])
    m = re.search(r"_(\d{8})-(\d{6})", key); at = dt.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=dt.timezone.utc)
    v = np.where(np.isfinite(v), v, -1)
    n = 10; ny, nx = v.shape[0] // n, v.shape[1] // n                     # 0.01 degree -> 0.1 degree, max of each block
    G = v[:ny * n, :nx * n].reshape(ny, n, nx, n).max(axis=(1, 3))
    return G, la_n + 0.005 - 0.05, lo_w - 0.005 + 0.05, at

def mrms():
    out = {"cells": []}; cells = {}
    try:
        H, la0, lo0, at = mrms_grid("MESH_Max_60min_00.50"); out["hailAt"] = at.isoformat().replace("+00:00", "Z")
        for i, j in zip(*np.nonzero(H >= 12.7)):                            # MESH in mm; 0.5 in and up
            cells[(int(i), int(j))] = [round(la0 - i * 0.1, 2), round(lo0 + j * 0.1, 2), round(float(H[i, j]) / 25.4, 2), 0]
    except Exception as e: ERRS.append(f"MRMS hail: {e}")
    try:
        P, la0, lo0, at = mrms_grid("LightningProbabilityNext30minGrid_scale_1"); out["ltgAt"] = at.isoformat().replace("+00:00", "Z")
        for i, j in zip(*np.nonzero(P >= 20)):
            c = cells.setdefault((int(i), int(j)), [round(la0 - i * 0.1, 2), round(lo0 + j * 0.1, 2), 0, 0]); c[3] = int(P[i, j])
    except Exception as e: ERRS.append(f"MRMS lightning: {e}")
    out["cells"] = list(cells.values())                                       # [lat, lon, hail in, lightning %]
    return out

def main():
    os.makedirs(OUT, exist_ok=True)
    S = {"made": NOW.isoformat(timespec="minutes").replace("+00:00", "Z"), "src": "NOAA SPC, NWS, MRMS"}
    for k, fn in (("otlk", outlooks), ("ww", watches), ("md", mds), ("rpt", reports), ("mrms", mrms)):
        try: S[k] = fn(); print(f"  {k}:", len(S[k]) if isinstance(S[k], list) else {a: len(b) if isinstance(b, (list, dict)) else b for a, b in S[k].items()})
        except Exception as e: ERRS.append(f"{k}: {e}")
    S["errs"] = ERRS
    json.dump(S, open(os.path.join(OUT, "storms.json"), "w"), separators=(",", ":"))
    print("  storms.json", os.path.getsize(os.path.join(OUT, "storms.json")), "bytes")
    mp = os.path.join(OUT, "manifest.json")
    man = json.load(open(mp)) if os.path.exists(mp) else {"made": S["made"]}
    man["storms"] = {"file": "storms.json", "made": S["made"], "errs": len(ERRS)}
    json.dump(man, open(mp, "w"), indent=1)
    for e in ERRS: print("  !", e)
    print("storms done")

if __name__ == "__main__":
    main()
