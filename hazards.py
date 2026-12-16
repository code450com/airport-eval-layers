"""Code450 Airport Eval: volcanic ash, wildfire smoke and wildlife strike inputs (Steven picked A1/D1/M1/S1/S2/W1/WL1, 2026-12-16).

Runs in the hourly layers job and adds to ./out:
  - ash.json
      adv:  volcanic ash advisories (VAA) from the VAACs, parsed from the ICAO text format: volcano, position, aviation
            colour code, issue time, next advisory, and the ash clouds now (+0) and forecast (+6, +12, +18 h), each with
            base/top (ft) and polygon rings [[lat, lon], ...]
      volc: U.S. volcanoes with elevated status (USGS): name, lat, lon, aviation colour code, alert level
  - smoke.json
      g:    the grid (la0, lo0, d, nr, nc); cell k = row * nc + col, row from la0 northward
      h:    NOAA HRRR-Smoke every 3 h to +48 h: [{t, c: [[k, near-surface smoke ug/m3, HRRR visibility in 0.1 SM]]}] (cells >= 12 ug/m3)
      hms:  NOAA satellite smoke analysis (HMS) for today/yesterday: [{d: Light|Medium|Heavy, s, e, r: [[lat, lon], ...]}]
  - wildlife.json (rebuilt monthly, copied the rest of the time)
      a:    per airport (FAA ID as reported): {n: strikes in the last 5 full years, m: by month[12], h: where (ground, <500,
            500-1500, 1500-3500, >3500 ft AGL)[5], sp: [[species, n]] top 3, dm: strikes with damage, pc: percentile 0-100}
  - hz-raw.txt: the first lines of each feed (for checking formats)
Every part is independent: a failed feed is listed in "errs" and the rest still publish.
Sources: NOAA/NWS (VAAC text via tgftp), USGS Volcano Hazards Program, NOAA HRRR on AWS (public domain), NOAA NESDIS HMS,
FAA National Wildlife Strike Database. Awareness only, not for flight planning.
"""
import csv, datetime as dt, glob, html, io, json, math, os, re, shutil, subprocess, sys, time, urllib.request, zipfile

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
UA = "Mozilla/5.0 (compatible; code450-airport-eval-layers; GitHub Action)"
NOW = dt.datetime.now(dt.timezone.utc)
ERRS, RAW = [], []
T0 = time.time()


def get(url, tries=3, timeout=60, hdr=None, keep=2500):
    last = None
    for k in range(tries):
        try:
            h = {"User-Agent": UA, "Accept": "*/*"}
            h.update(hdr or {})
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
                b = r.read()
                if keep: RAW.append(f"===== {url}  [{r.status}] {r.headers.get('Content-Type')} ACAO={r.headers.get('Access-Control-Allow-Origin')}\n" + b[:keep].decode("utf-8", "replace"))
                return b
        except Exception as e:
            last = e
            if getattr(e, "code", 0) in (403, 404): break
            time.sleep(3 * (k + 1))
    RAW.append(f"===== {url}  FAILED {type(last).__name__}: {last}")
    raise last


def part(name, fn, J):
    try:
        J[name] = fn()
    except Exception as e:
        ERRS.append(f"{name}: {type(e).__name__}: {e}"[:300])


def iso(d): return d.strftime("%Y-%m-%dT%H:%MZ")


# ------------------------------------------------------------------ volcanic ash
TG = "https://tgftp.nws.noaa.gov/data/raw/fv/"
LAYER = re.compile(r"\b(SFC|FL\d{3})\s*/\s*(FL\d{3})\b")
PT = re.compile(r"\b([NS])(\d{2})(\d{2})?\s*([EW])(\d{3})(\d{2})?\b")


def fl(s): return 0 if s == "SFC" else int(s[2:]) * 100


def ddt(s, ref):
    """'16/1408Z' -> datetime in ref's month (handles month roll)."""
    m = re.search(r"(\d{2})/(\d{2})(\d{2})Z", s or "")
    if not m: return None
    d, H, M = map(int, m.groups())
    for mo in (0, -1, 1):
        y, mm = ref.year, ref.month + mo
        if mm < 1: y, mm = y - 1, 12
        if mm > 12: y, mm = y + 1, 1
        try:
            x = dt.datetime(y, mm, d, H, M, tzinfo=dt.timezone.utc)
        except ValueError:
            continue
        if abs((x - ref).total_seconds()) < 20 * 86400: return x
    return None


def pts(s):
    out = []
    for h, a, b, e, c, d in PT.findall(s):
        la = int(a) + int(b or 0) / 60; lo = int(c) + int(d or 0) / 60
        out.append([round(-la if h == "S" else la, 3), round(-lo if e == "W" else lo, 3)])
    return out


def clouds(txt, h, t):
    """One cloud field (OBS VA CLD or FCST VA CLD +nn HR) -> list of layers."""
    out = []
    if not txt or re.search(r"NOT IDENTIFIABLE|NO VA EXP|NOT AVBL|NOT PROVIDED", txt) and not LAYER.search(txt): return out
    ms = list(LAYER.finditer(txt))
    for i, m in enumerate(ms):
        seg = txt[m.end(): ms[i + 1].start() if i + 1 < len(ms) else len(txt)]
        mv = re.search(r"MOV\s+([NSEW]{1,3})\s+(\d+)\s*KT", seg)
        r = pts(seg.split("MOV")[0])
        if len(r) >= 3:
            out.append({"h": h, "t": iso(t) if t else None, "b": fl(m.group(1)), "tp": fl(m.group(2)), "r": r,
                        "mv": f"{mv.group(1)} {mv.group(2)} kt" if mv else None})
        elif len(r) == 2 and "WID LINE" in seg:  # line of given width: make a thin box
            w = re.search(r"WID LINE BTN\s+(\d+)\s*NM", seg)
            out.append({"h": h, "t": iso(t) if t else None, "b": fl(m.group(1)), "tp": fl(m.group(2)), "line": r,
                        "wid": int(w.group(1)) if w else 20, "mv": None})
    return out


def parse_vaa(raw):
    txt = raw.replace("\r", "")
    if "VA ADVISORY" not in txt and "VOLCANIC ASH ADVISORY" not in txt: return None
    F, key = {}, None
    for ln in txt.split("\n"):
        m = re.match(r"^\s*([A-Z][A-Z0-9 +\.]{1,30}?):\s*(.*)$", ln)
        if m and not re.match(r"^\s*[NS]\d", ln):
            key = re.sub(r"\s+", " ", m.group(1).strip()); F[key] = m.group(2).strip()
        elif key:
            F[key] = (F[key] + " " + ln.strip()).strip()
    dtg = F.get("DTG", "")
    m = re.match(r"(\d{4})(\d{2})(\d{2})/(\d{2})(\d{2})Z", dtg)
    iss = dt.datetime(*map(int, m.groups()), tzinfo=dt.timezone.utc) if m else None
    ref = iss or NOW
    psn = pts(F.get("PSN") or F.get("VOLCANO POSITION") or "")
    obs_t = ddt(F.get("OBS VA DTG", ""), ref) or iss
    cl = clouds(F.get("OBS VA CLD") or F.get("EST VA CLD") or "", 0, obs_t)
    for hh in (6, 12, 18):
        v = next((F[k] for k in F if re.match(rf"FCST VA CLD \+\s*{hh}\s*HR", k)), "")
        cl += clouds(v, hh, ddt(v, ref) or (obs_t + dt.timedelta(hours=hh) if obs_t else None))
    vol = F.get("VOLCANO", "")
    vol = re.sub(r"\s+\d{6}\s*$", "", vol).strip()
    return {"vaac": F.get("VAAC"), "volc": vol.title() if vol.isupper() else vol, "psn": psn[0] if psn else None,
            "area": F.get("AREA"), "elev": F.get("SUMMIT ELEV"), "nr": F.get("ADVISORY NR"),
            "code": (re.search(r"RED|ORANGE|YELLOW|GREEN|UNKNOWN|NIL", F.get("AVIATION COLOUR CODE", "") or "") or [None])[0],
            "erupt": F.get("ERUPTION DETAILS"), "iss": iso(iss) if iss else None, "nx": F.get("NXT ADVISORY"),
            "rmk": (F.get("RMK") or "")[:400], "cl": cl, "raw": txt.strip()[:2500]}


def ash_adv():
    idx = get(TG, keep=3000).decode("utf-8", "replace")
    names = sorted(set(re.findall(r'href="([^"?/][^"]*)"', idx)))
    names = [n for n in names if re.match(r"fv", n, re.I)]
    out, seen = [], set()
    for n in names[:80]:
        if time.time() - T0 > 240: break
        try:
            b = get(TG + n, tries=2, keep=600).decode("utf-8", "replace")
        except Exception:
            continue
        for blk in re.split(r"\n(?=\s*(?:FV\w{4}\d\d \w{4} \d{6}|VA ADVISORY))", b):
            if re.search(r"STATUS:\s*(TEST|EXER)", blk): continue  # VAAC test or exercise advisories (Montreal sends tests)
            v = parse_vaa(blk)
            if not v or not v["iss"]: continue
            if (NOW - dt.datetime.strptime(v["iss"], "%Y-%m-%dT%H:%MZ").replace(tzinfo=dt.timezone.utc)).total_seconds() > 30 * 3600: continue
            k = (v["volc"], v["vaac"])
            if k in seen:
                old = next(x for x in out if (x["volc"], x["vaac"]) == k)
                if old["iss"] >= v["iss"]: continue
                out.remove(old)
            seen.add(k); out.append(v)
    try:  # second source, logged for format checks only (IWXXM VAA from AWC's WIFS EDR API)
        get("https://aviationweather.gov/wifs/api/collections/iwxxm_advisory_reports/locations?f=json", tries=1, keep=2500)
    except Exception:
        pass
    return out


def usgs():
    j = json.loads(get("https://volcanoes.usgs.gov/vsc/api/volcanoApi/elevated", keep=3000).decode("utf-8", "replace"))
    L = j if isinstance(j, list) else (j.get("features") or j.get("volcanoes") or j.get("data") or [])
    out = []
    for v in L:
        p = v.get("properties", v) if isinstance(v, dict) else {}
        g = v.get("geometry") if isinstance(v, dict) else None
        def pick(*ks):
            for k in ks:
                for kk in p:
                    if kk.lower() == k: return p[kk]
            return None
        la, lo = pick("lat", "latitude"), pick("long", "lon", "longitude")
        if (la is None or lo is None) and g and g.get("coordinates"): lo, la = g["coordinates"][:2]
        try:
            la, lo = float(la), float(lo)
        except (TypeError, ValueError):
            continue
        out.append({"n": pick("volcano_name", "vname", "name", "volcanoname"), "la": round(la, 3), "lo": round(lo, 3),
                    "code": (str(pick("color_code", "colorcode", "aviation_color_code", "avcode") or "").upper() or None),
                    "lvl": (str(pick("alert_level", "alertlevel", "alert") or "").upper() or None),
                    "t": pick("sent_utc", "sent_unixtime", "date", "time")})
    return out


# ------------------------------------------------------------------ smoke
HR = "https://noaa-hrrr-bdp-pds.s3.amazonaws.com"
GLA0, GLO0, GD, GNR, GNC = 21.0, -134.0, 0.2, 165, 375   # 21N-54N, 134W-59W at 0.2 deg


def hrrr_cycle():
    for back in range(0, 30):
        c = NOW - dt.timedelta(hours=back + 2)
        if c.hour % 6: continue
        u = f"{HR}/hrrr.{c:%Y%m%d}/conus/hrrr.t{c:%H}z.wrfsfcf48.grib2.idx"
        try:
            get(u, tries=1, keep=0); return c.replace(minute=0, second=0, microsecond=0)
        except Exception:
            continue
    raise RuntimeError("no HRRR 48 h cycle in the last day")


def rng(c, f, pats):
    base = f"{HR}/hrrr.{c:%Y%m%d}/conus/hrrr.t{c:%H}z.wrfsfcf{f:02d}.grib2"
    L = get(base + ".idx", keep=0).decode().strip().split("\n")
    parts = []
    for i, ln in enumerate(L):
        if any(p in ln for p in pats):
            a = int(ln.split(":")[1]); b = int(L[i + 1].split(":")[1]) - 1 if i + 1 < len(L) else ""
            parts.append(get(base, hdr={"Range": f"bytes={a}-{b}"}, keep=0))
    return b"".join(parts)


def smoke_hrrr():
    import numpy as np, pygrib
    from pyproj import Proj
    c = hrrr_cycle(); start = max(0, int((NOW - c).total_seconds() // 3600)); start -= start % 3
    hours, MAP = [], None
    for f in range(start, 49, 3):
        if time.time() - T0 > 420: ERRS.append("smoke: time budget, stopped at f%02d" % f); break
        blob = rng(c, f, [":MASSDEN:8 m above ground:", ":VIS:surface:"])
        tmp = os.path.join(OUT, "_hz.grib2"); open(tmp, "wb").write(blob)
        sm = vis = None
        for g in pygrib.open(tmp):
            if g.shortName in ("massden", "MASSDEN") or "MASSDEN" in str(g) or g.parameterName.lower().startswith("mass density"):
                sm = g
            elif g.shortName == "vis" or "Visibility" in g.name:
                vis = g
        if sm is None: ERRS.append(f"smoke: f{f:02d} no MASSDEN"); os.remove(tmp); continue
        if MAP is None:
            P = Proj(sm.projparams); lats, lons = sm.latlons(); x0, y0 = P(lons[0, 0], lats[0, 0])
            dx, dy = sm["DxInMetres"], sm["DyInMetres"]; ny, nx = lats.shape
            GL, GO = np.meshgrid(GLA0 + GD * np.arange(GNR), GLO0 + GD * np.arange(GNC), indexing="ij")
            X, Y = P(GO, GL); I = np.rint((X - x0) / dx).astype(int); J = np.rint((Y - y0) / dy).astype(int)
            ok = (I >= 0) & (I < nx) & (J >= 0) & (J < ny); MAP = (ok, np.clip(J, 0, ny - 1), np.clip(I, 0, nx - 1))
        ok, J, I = MAP
        s = np.asarray(sm.values, float)[J, I] * 1e9   # kg/m3 -> ug/m3
        v = np.asarray(vis.values, float)[J, I] / 1609.34 * 10 if vis is not None else np.full(s.shape, 999)
        s[~ok] = 0
        k = np.flatnonzero(s.ravel() >= 12)
        hours.append({"t": iso(c + dt.timedelta(hours=f)), "c": [[int(i), int(round(s.ravel()[i])), int(min(999, round(v.ravel()[i])))] for i in k]})
        os.remove(tmp)
    return {"cyc": iso(c), "hrs": hours}


def hms():
    import shapefile
    out = []
    for back in (0, 1):
        d = NOW - dt.timedelta(days=back)
        u = f"https://satepsanone.nesdis.noaa.gov/pub/FIRE/web/HMS/Smoke_Polygons/Shapefile/{d:%Y}/{d:%m}/hms_smoke{d:%Y%m%d}.zip"
        try:
            z = zipfile.ZipFile(io.BytesIO(get(u, tries=2, keep=200)))
        except Exception:
            continue
        nm = {n.rsplit(".", 1)[-1].lower(): n for n in z.namelist()}
        R = shapefile.Reader(shp=io.BytesIO(z.read(nm["shp"])), dbf=io.BytesIO(z.read(nm["dbf"])), shx=io.BytesIO(z.read(nm["shx"])))
        fn = [f[0] for f in R.fields[1:]]
        RAW.append(f"===== HMS fields {fn}")
        for sr in R.iterShapeRecords():
            rec = dict(zip(fn, sr.record)); P = sr.shape.points
            if len(P) < 3: continue
            step = max(1, len(P) // 60)
            out.append({"d": str(rec.get("Density") or rec.get("DENSITY") or ""), "s": str(rec.get("Start") or ""), "e": str(rec.get("End") or ""),
                        "r": [[round(la, 2), round(lo, 2)] for lo, la in P[::step]]})
        if out: return {"day": f"{d:%Y-%m-%d}", "p": out}
    return {"day": None, "p": []}


# ------------------------------------------------------------------ wildlife (monthly)
WL_PREV = "https://raw.githubusercontent.com/code450com/airport-eval-layers/gh-pages/wildlife.json"


def wildlife():
    try:
        prev = json.loads(get(WL_PREV, tries=2, keep=300))
        at = dt.datetime.strptime(prev.get("at", "2000-01-01T00:00Z"), "%Y-%m-%dT%H:%MZ").replace(tzinfo=dt.timezone.utc)
        if prev.get("a") and (NOW - at).days < 30 and os.environ.get("WL_FORCE") != "1": return prev, False
    except Exception:
        prev = None
    if time.time() - T0 > 300: return prev, False
    # find the download in the site's script bundle, then try the known paths
    home = get("https://wildlife.faa.gov/", keep=2000).decode("utf-8", "replace")
    cand = []
    for js in re.findall(r'(?:src|href)="([^"]+\.js)"', home)[:6]:
        try:
            b = get("https://wildlife.faa.gov/" + js.lstrip("/"), keep=0).decode("utf-8", "replace")
        except Exception:
            continue
        hits = sorted(set(re.findall(r'["\'`]((?:https?://[^"\'`]*|/)[^"\'`]{0,120}(?:download|\.zip|\.accdb|\.mdb|\.csv|/api/)[^"\'`]{0,80})["\'`]', b, re.I)))
        RAW.append(f"===== wildlife bundle {js}: " + " | ".join(hits[:60]))
        cand += [h if h.startswith("http") else "https://wildlife.faa.gov" + h for h in hits if re.search(r"\.zip|\.accdb|\.mdb|\.csv", h, re.I)]
    cand += ["https://wildlife.faa.gov/assets/database.zip", "https://wildlife.faa.gov/assets/wildlife.zip"]
    blob = None
    for u in dict.fromkeys(cand):
        try:
            blob = get(u, tries=2, timeout=300, keep=0); RAW.append(f"===== wildlife download {u}: {len(blob)} bytes"); break
        except Exception:
            continue
    if not blob: raise RuntimeError("no wildlife download found (see hz-raw.txt)")
    rows = read_strikes(blob)
    return agg(rows), True


def read_strikes(blob):
    work = os.path.join(OUT, "_wl"); os.makedirs(work, exist_ok=True)
    if blob[:2] == b"PK":
        zipfile.ZipFile(io.BytesIO(blob)).extractall(work)
    else:
        open(os.path.join(work, "db.bin"), "wb").write(blob)
    files = [f for f in glob.glob(work + "/**/*", recursive=True) if os.path.isfile(f)]
    RAW.append("===== wildlife files " + ", ".join(f"{os.path.basename(f)} {os.path.getsize(f)}" for f in files))
    rows = []
    for f in files:
        low = f.lower()
        if low.endswith(".csv"):
            rows += list(csv.DictReader(open(f, encoding="utf-8", errors="replace")))
        elif low.endswith((".accdb", ".mdb")) or open(f, "rb").read(20)[4:19] == b"Standard ACE DB" or open(f, "rb").read(20)[4:19] == b"Standard Jet DB":
            if not shutil.which("mdb-export"):
                subprocess.run("sudo apt-get -qq update && sudo apt-get -qq install -y mdbtools", shell=True, check=False, timeout=240)
            tabs = subprocess.run(["mdb-tables", "-1", f], capture_output=True, text=True).stdout.split()
            RAW.append(f"===== wildlife tables {tabs}")
            for t in tabs:
                out = subprocess.run(["mdb-export", f, t], capture_output=True, text=True, errors="replace").stdout
                R = list(csv.DictReader(io.StringIO(out)))
                if R and any(k.upper() in ("AIRPORT_ID", "AIRPORT") for k in R[0]):
                    RAW.append(f"===== wildlife table {t}: {len(R)} rows, columns {list(R[0])[:60]}")
                    rows += R
    shutil.rmtree(work, ignore_errors=True)
    if not rows: raise RuntimeError("wildlife: no strike rows")
    return rows


def agg(rows):
    U = lambda r, *ks: next((r[k] for k in r if k and k.upper() in ks and r[k] not in (None, "")), "")
    y1 = NOW.year - 1; y0 = y1 - 4
    A = {}
    for r in rows:
        try:
            y = int(float(U(r, "INCIDENT_YEAR") or str(U(r, "INCIDENT_DATE"))[:4] or 0))
        except ValueError:
            continue
        if not (y0 <= y <= y1): continue
        ap = str(U(r, "AIRPORT_ID")).strip().upper()
        if not ap or ap in ("ZZZZ", "UNKN", "UNKNOWN"): continue
        a = A.setdefault(ap, {"n": 0, "m": [0] * 12, "h": [0] * 5, "sp": {}, "dm": 0})
        a["n"] += 1
        try:
            mo = int(float(U(r, "INCIDENT_MONTH") or 0))
        except ValueError:
            mo = 0
        if not mo:
            m = re.match(r"\d{4}-(\d{2})|(\d{1,2})/\d{1,2}/\d{4}", str(U(r, "INCIDENT_DATE")))
            mo = int(m.group(1) or m.group(2)) if m else 0
        if 1 <= mo <= 12: a["m"][mo - 1] += 1
        ph = str(U(r, "PHASE_OF_FLIGHT", "PHASE_OF_FLT")).upper()
        try:
            ht = float(U(r, "HEIGHT") or "nan")
        except ValueError:
            ht = float("nan")
        if re.search(r"TAKE.?OFF RUN|LANDING ROLL|TAXI|PARKED", ph) or ht == 0: a["h"][0] += 1
        elif ht == ht:
            a["h"][1 if ht < 500 else 2 if ht < 1500 else 3 if ht < 3500 else 4] += 1
        sp = str(U(r, "SPECIES")).strip()
        if sp and not re.match(r"UNKNOWN", sp, re.I): a["sp"][sp] = a["sp"].get(sp, 0) + 1
        dmg = str(U(r, "INDICATED_DAMAGE", "DAMAGE_LEVEL", "DAMAGE")).upper()
        if dmg in ("1", "TRUE", "YES", "M", "M?", "S", "D"): a["dm"] += 1
    ns = sorted(a["n"] for a in A.values())
    for a in A.values():
        lo = sum(1 for x in ns if x < a["n"]); a["pc"] = round(100 * lo / max(1, len(ns)))
        a["sp"] = [[k.title() if k.isupper() else k, v] for k, v in sorted(a["sp"].items(), key=lambda kv: -kv[1])[:3]]
    return {"at": iso(NOW), "yrs": [y0, y1], "a": {k: v for k, v in A.items() if v["n"] >= 3}}


def main():
    os.makedirs(OUT, exist_ok=True)
    A = {"at": iso(NOW)}
    part("adv", ash_adv, A)
    part("volc", usgs, A)
    A["errs"] = [e for e in ERRS]
    json.dump(A, open(os.path.join(OUT, "ash.json"), "w"), separators=(",", ":"))
    n0 = len(ERRS)
    S = {"at": iso(NOW), "g": {"la0": GLA0, "lo0": GLO0, "d": GD, "nr": GNR, "nc": GNC}}
    part("hrrr", smoke_hrrr, S)
    part("hms", hms, S)
    S["errs"] = ERRS[n0:]
    json.dump(S, open(os.path.join(OUT, "smoke.json"), "w"), separators=(",", ":"))
    n1 = len(ERRS)
    try:
        W, new = wildlife()
        if W:
            W["errs"] = ERRS[n1:]
            json.dump(W, open(os.path.join(OUT, "wildlife.json"), "w"), separators=(",", ":"))
    except Exception as e:
        ERRS.append(f"wildlife: {type(e).__name__}: {e}"[:300])
        try:  # keep last month's file
            open(os.path.join(OUT, "wildlife.json"), "wb").write(get(WL_PREV, tries=2, keep=0))
        except Exception:
            pass
    open(os.path.join(OUT, "hz-raw.txt"), "w").write("\n\n".join(RAW + ["ERRS:"] + ERRS))
    print(f"hazards: {len(A.get('adv') or [])} ash advisories, {len(A.get('volc') or [])} USGS, "
          f"{len((S.get('hrrr') or {}).get('hrs') or [])} smoke hours, {len((S.get('hms') or {}).get('p') or [])} HMS polygons; errs {ERRS}")


if __name__ == "__main__":
    main()
