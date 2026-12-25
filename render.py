"""Code450 Airport Eval: icing and turbulence map layers.

Every hour (GitHub Action), downloads NOAA's DAFS 3 km in-flight icing (IFI) and turbulence (GTG) forecasts from NOMADS,
and writes, into ./out:
  - transparent PNG images in Web Mercator for a few altitude bands (for the Route Map), and
  - a small JSON grid (0.5 degree, by altitude) for the route side view,
  - manifest.json describing what's there.
Source: NOAA/NCEP DAFS v1.0 (https://nomads.ncep.noaa.gov/pub/data/nccf/com/dafs/prod), public domain.
Awareness only.
"""
import base64, datetime as dt, json, math, os, re, sys, time, urllib.request
import numpy as np

BASE = "https://nomads.ncep.noaa.gov/pub/data/nccf/com/dafs/prod"
UA = {"User-Agent": "code450-airport-eval-layers (GitHub Action)"}
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
BOUNDS = (20.0, -135.0, 55.0, -60.0)              # lat0, lon0, lat1, lon1 (CONUS)
WIDTH = 1400                                       # PNG width, pixels
CELL = 0.5                                         # side-view grid, degrees
PROD = {
    "ice": {"file": "ifi", "hours": [1, 2, 3, 4, 6, 9, 12], "match": ("ICSEV", "ICESEV", "ICE SEV"), "param": [(0, 19, 37)],
            "levels": list(range(1000, 30001, 2000)), "half": 1000,
            "bands": [("SFC–FL060", 0, 6000), ("FL060–120", 6000, 12000), ("FL120–180", 12000, 18000), ("FL180–300", 18000, 30001)]},
    "turb": {"file": "gtg", "hours": [1, 3, 6], "extra": [9, 12, 15, 18], "match": ("EDPARM", "EDR"), "param": [(0, 19, 30)],
             # GTG reaches 50,000 ft (51 levels). 51000 is the 49,500-52,500 ft band, which holds only the 50,000 ft level (the app labels FL510 "from FL500").
             "levels": list(range(3000, 48001, 3000)) + [51000], "half": 1500,
             "bands": [("SFC–FL100", 0, 10000), ("FL100–180", 10000, 18000), ("FL180–240", 18000, 24000), ("FL240–300", 24000, 30000),
                       ("FL300–360", 30000, 36000), ("FL360–500", 36000, 50001)]},
}

def get(url, rng=None, tries=4):
    for k in range(tries):
        try:
            h = dict(UA)
            if rng: h["Range"] = f"bytes={rng[0]}-{rng[1] if rng[1] is not None else ''}"
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=180) as r:
                return r.read()
        except Exception as e:
            last = e; time.sleep(5 * (k + 1))
    raise last

def listing(url):
    return re.findall(r'href="([^"]+)"', get(url).decode("utf-8", "replace"))

def find_cycle():
    """Newest cycle that has every file we need. Returns (day dir url, HH, {prod: {fhour: url}})."""
    days = sorted({h.strip("/") for h in listing(BASE + "/") if re.match(r"dafs\.\d{8}/?$", h)}, reverse=True)[:2]
    for d in days:
        root = f"{BASE}/{d}"
        names = listing(root + "/")
        files = {n.split("/")[-1]: f"{root}/{n}" for n in names if n.endswith(".grib2")}
        for sub in sorted([n for n in names if re.match(r"^\d{2}/?$", n)], reverse=True):   # files may sit in HH/ folders
            for n in listing(f"{root}/{sub.strip('/')}/"):
                if n.endswith(".grib2"): files[n.split("/")[-1]] = f"{root}/{sub.strip('/')}/{n.split('/')[-1]}"
        for hh in sorted({m.group(1) for m in (re.match(r"dafs\.t(\d{2})z\.", n) for n in files) if m}, reverse=True):
            want = {}
            for k, P in PROD.items():
                want[k] = {f: files.get(f"dafs.t{hh}z.{P['file']}.3km.conus.f{f:03d}.grib2") for f in P["hours"]}
            if all(all(v.values()) for v in want.values()):
                for k, P in PROD.items():                       # later hours (smooth ride finder) only when NOAA has posted them
                    for f in P.get("extra", []):
                        u = files.get(f"dafs.t{hh}z.{P['file']}.3km.conus.f{f:03d}.grib2")
                        if u: want[k][f] = u
                return d[5:], hh, want
    raise SystemExit("no complete DAFS cycle found")

def fetch_grib(url, match, whole=True):
    """Only the messages we need, using the .idx byte ranges when NOMADS has them; else the whole file (unless whole=False)."""
    try:
        idx = get(url + ".idx").decode().strip().splitlines()
        rows = [(int(l.split(":")[1]), l) for l in idx]
        parts = []
        for i, (off, line) in enumerate(rows):
            if any(m in line for m in match):
                end = rows[i + 1][0] - 1 if i + 1 < len(rows) else None
                parts.append(get(url, (off, end)))
        if parts: return b"".join(parts), len(parts)
        if not whole: raise RuntimeError("idx had no matching records")
        print("  idx had no matching records; downloading the whole file")
    except Exception as e:
        if not whole: raise RuntimeError("no idx yet")
        print("  no idx (" + str(e)[:60] + "); downloading the whole file")
    return get(url), None

P_FT = lambda p_hpa: 145366.45 * (1 - (p_hpa / 1013.25) ** 0.190284)

def level_ft(g):
    t, lev = g.typeOfLevel, float(g.level)
    if t in ("heightAboveSea",): return lev * 3.28084
    if t == "isobaricInhPa": return P_FT(lev)
    if t == "isobaricInPa": return P_FT(lev / 100)
    if t in ("flightLevel",): return lev * 100 if lev < 1000 else lev * 3.28084
    return None

MAP = {}
def mapping(g, lat, lon):
    """Nearest grid indexes (j, i) for target lat/lon arrays, for this GRIB grid (Lambert conformal)."""
    from pyproj import Proj
    key = (g["Nx"], g["Ny"], round(float(g["latitudeOfFirstGridPointInDegrees"]), 4), lat.shape)
    if key in MAP: return MAP[key]
    pr = Proj(g.projparams)
    la, lo = g.latlons()
    X, Y = pr(lo, la)
    x0, y0, dx, dy = X[0, 0], Y[0, 0], X[0, 1] - X[0, 0], Y[1, 0] - Y[0, 0]
    x, y = pr(lon, lat)
    i, j = np.rint((x - x0) / dx).astype(int), np.rint((y - y0) / dy).astype(int)
    ok = (i >= 0) & (j >= 0) & (i < X.shape[1]) & (j < X.shape[0])
    MAP[key] = (np.where(ok, j, 0), np.where(ok, i, 0), ok)
    return MAP[key]

def merc_target():
    la0, lo0, la1, lo1 = BOUNDS
    my = lambda la: math.log(math.tan(math.pi / 4 + math.radians(la) / 2))
    H = int(round(WIDTH * (my(la1) - my(la0)) / math.radians(lo1 - lo0)))
    xs = lo0 + (np.arange(WIDTH) + .5) * (lo1 - lo0) / WIDTH
    ys = my(la1) - (np.arange(H) + .5) * (my(la1) - my(la0)) / H
    lats = np.degrees(2 * np.arctan(np.exp(ys)) - math.pi / 2)
    LO, LA = np.meshgrid(xs, lats)
    return LA, LO

def fine_target():
    la0, lo0, la1, lo1 = BOUNDS
    n = 5                                                        # 0.1 degree samples, max-pooled to 0.5 degree
    lats = la0 + (np.arange(int((la1 - la0) / CELL) * n) + .5) * CELL / n
    lons = lo0 + (np.arange(int((lo1 - lo0) / CELL) * n) + .5) * CELL / n
    LO, LA = np.meshgrid(lons, lats)
    return LA, LO, n

COL = {"ice": [(4, (23, 63, 143, 200)), (3, (61, 143, 214, 185)), (1, (169, 212, 245, 160))],
       "turb": [(34, (179, 38, 30, 190)), (22, (224, 138, 43, 175)), (15, (243, 211, 138, 150))]}

def png(path, v, k):
    from PIL import Image
    rgba = np.zeros(v.shape + (4,), np.uint8)
    done = np.zeros(v.shape, bool)
    for thr, c in COL[k]:
        m = (v >= thr) & ~done & (v != 255)
        rgba[m] = c; done |= m
    Image.fromarray(rgba, "RGBA").save(path, optimize=True)

def main():
    import pygrib
    os.makedirs(OUT, exist_ok=True)
    day, hh, want = find_cycle()
    print("cycle", day, hh + "Z")
    base_t = dt.datetime.strptime(day + hh, "%Y%m%d%H").replace(tzinfo=dt.timezone.utc)
    MLA, MLO = merc_target(); FLA, FLO, n = fine_target()
    man = {"made": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes"), "cycle": f"{day} {hh}Z",
           "bounds": [[BOUNDS[0], BOUNDS[1]], [BOUNDS[2], BOUNDS[3]]], "source": "NOAA/NCEP DAFS v1.0 (IFI icing, GTG turbulence)"}
    for k, P in PROD.items():
        man[k] = {"bands": [b[0] for b in P["bands"]], "lims": [[b[1], b[2]] for b in P["bands"]], "levels": P["levels"], "hours": []}
        for f in sorted(want[k]):
            url = want[k][f]
            print(k, f"f{f:03d}", url)
            if f in P.get("extra", []):                          # later hours are a bonus: skip them if NOMADS isn't ready or pushes back (302 rate limit)
                try: blob, nrec = fetch_grib(url, P["match"], whole=False)
                except Exception as e:
                    print("  skipped (" + str(e)[:60] + ")"); continue
            else:
                blob, nrec = fetch_grib(url, P["match"])
            tmp = os.path.join(OUT, "_tmp.grib2"); open(tmp, "wb").write(blob)
            LV = {}                                              # ft -> (fine array, merc array), max of all matching messages
            seen = set()
            for g in pygrib.open(tmp):
                sig = (g["discipline"], g["parameterCategory"], g["parameterNumber"])
                seen.add((sig, g.typeOfLevel))
                if sig not in P["param"]: continue
                ft = level_ft(g)
                if ft is None: continue
                vals = g.values
                vals = np.ma.filled(vals.astype(float), np.nan) if np.ma.isMaskedArray(vals) else vals.astype(float)
                if k == "turb": vals = vals * 100                 # EDR x 100
                fj, fi, fo = mapping(g, FLA, FLO); mj, mi, mo = mapping(g, MLA, MLO)
                a = np.where(fo, vals[fj, fi], np.nan); b = np.where(mo, vals[mj, mi], np.nan)
                if ft in LV: a, b = np.fmax(LV[ft][0], a), np.fmax(LV[ft][1], b)
                LV[ft] = (a, b)
            os.remove(tmp)
            if not LV:
                print("  nothing decoded. Messages seen:", sorted(seen)[:40]); raise SystemExit(1)
            fts = sorted(LV)
            print(f"  {len(fts)} levels, {fts[0]:.0f}-{fts[-1]:.0f} ft")
            def mx(lo, hi, which):
                S = [LV[x][which] for x in fts if lo <= x < hi]
                return np.nanmax(np.stack(S), axis=0) if S else None
            files = []
            for bi, (lab, lo, hi) in enumerate(P["bands"]):
                v = mx(lo, hi, 1)
                name = f"{k}_f{f:03d}_{bi}.png"
                arr = np.full(MLA.shape, 255, np.uint8) if v is None else np.where(np.isnan(v), 255, np.clip(np.rint(v), 0, 254)).astype(np.uint8)
                png(os.path.join(OUT, name), arr, k); files.append(name)
            # side-view grid: per level, max over +-half, max-pooled to CELL degrees
            G = []
            for ft in P["levels"]:
                v = mx(ft - P["half"], ft + P["half"], 0)
                if v is None: v = np.full(FLA.shape, np.nan)
                ny, nx = v.shape[0] // n, v.shape[1] // n
                with np.errstate(all="ignore"):
                    v = np.nanmax(v[:ny * n, :nx * n].reshape(ny, n, nx, n), axis=(1, 3))
                G.append(np.where(np.isnan(v), 255, np.clip(np.rint(v), 0, 254)).astype(np.uint8))
            G = np.stack(G)
            gname = f"{k}_f{f:03d}.json"
            json.dump({"lat0": BOUNDS[0] + CELL / 2, "lon0": BOUNDS[1] + CELL / 2, "d": CELL, "ny": int(G.shape[1]), "nx": int(G.shape[2]), "lv": P["levels"],
                       "unit": "severity 0-4" if k == "ice" else "EDR x 100", "v": base64.b64encode(G.tobytes()).decode()},
                      open(os.path.join(OUT, gname), "w"), separators=(",", ":"))
            man[k]["hours"].append({"f": f, "valid": (base_t + dt.timedelta(hours=f)).isoformat().replace("+00:00", "Z"), "files": files, "grid": gname})
    json.dump(man, open(os.path.join(OUT, "manifest.json"), "w"), indent=1)
    open(os.path.join(OUT, ".nojekyll"), "w").close()
    open(os.path.join(OUT, "index.html"), "w").write("<!doctype html><title>Airport Eval layers</title><p>Icing and turbulence images for Code450 Airport Eval, from NOAA DAFS. Updated hourly. <a href='manifest.json'>manifest.json</a></p>")
    print("done")

if __name__ == "__main__":
    main()
