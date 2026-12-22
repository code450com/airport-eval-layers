"""Code450 Airport Eval: upper-air layers (tropopause, jet stream, storm echo tops).

Runs after render.py in the same hourly job and adds to ./out:
  - ua_fNNN.json: 1 degree grids from NOAA GFS for one forecast hour: tropopause flight level, max-wind (jet core)
    flight level, speed and direction. Base64 bytes, 255 = no data.
  - jet_fNNN.png: Web Mercator image of the max-wind speed (jet stream) with direction arrows, for the Route Map.
  - tops.json / tops.png: latest NOAA MRMS radar echo tops (18 dBZ), 0.2 degree max-pooled grid and map image.
  - adds "ua" and "tops" sections to manifest.json (written by render.py, or created here).
GFS only changes every 6 hours, so when the newest cycle is the one already published, the GFS files are copied from
the live site instead of being made again. Sources: NOAA GFS and MRMS on the NOAA Open Data AWS buckets, public domain.
Awareness only, not for flight planning.
"""
import base64, datetime as dt, gzip, json, math, os, re, sys, time, urllib.request
import numpy as np

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
SITE = "https://code450com.github.io/airport-eval-layers"
GFS = "https://noaa-gfs-bdp-pds.s3.amazonaws.com"
MRMS = "https://noaa-mrms-pds.s3.amazonaws.com"
UA = {"User-Agent": "code450-airport-eval-layers (GitHub Action)"}
HOURS = list(range(0, 49, 3))                       # GFS forecast hours kept
GRID = (0.0, -180.0, 80.0, 60.0)                    # lat0, lon0, lat1, lon1 of the 1 degree JSON grid
JB = (10.0, -170.0, 72.0, 40.0)                     # jet image bounds (Web Mercator)
JW = 4000                                           # jet image width, px (sharp enough at route-map zooms)
TB = (20.0, -135.0, 55.0, -60.0)                    # tops image bounds, same as the icing/turbulence images
TW = 1400
TC = 0.2                                            # tops grid cell, degrees
FIELDS = [("PRES", "tropopause"), ("PRES", "max wind"), ("UGRD", "max wind"), ("VGRD", "max wind")]

def get(url, rng=None, tries=4):
    last = None
    for k in range(tries):
        try:
            h = dict(UA)
            if rng: h["Range"] = f"bytes={rng[0]}-{rng[1] if rng[1] is not None else ''}"
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=120) as r:
                return r.read()
        except Exception as e:
            last = e; time.sleep(4 * (k + 1))
    raise last

def exists(url):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA, method="HEAD"), timeout=30) as r: return r.status == 200
    except Exception: return False

def fl_of(p_hpa):
    """Pressure altitude (ft) of a pressure (hPa), ICAO standard atmosphere."""
    p = np.asarray(p_hpa, float)
    with np.errstate(all="ignore"):
        lo = (1 - (p / 1013.25) ** (1 / 5.2559)) / 6.8756e-6
        hi = 36089 + 20806 * np.log(226.32 / p)
    return np.where(p >= 226.32, lo, hi)

def gfs_cycle():
    """Newest GFS cycle whose last needed forecast hour is out."""
    now = dt.datetime.now(dt.timezone.utc)
    for back in range(0, 30, 6):
        t = now - dt.timedelta(hours=back)
        t = t.replace(hour=t.hour // 6 * 6, minute=0, second=0, microsecond=0)
        d, hh = t.strftime("%Y%m%d"), t.strftime("%H")
        if exists(f"{GFS}/gfs.{d}/{hh}/atmos/gfs.t{hh}z.pgrb2.0p50.f{HOURS[-1]:03d}.idx"):
            return t, d, hh
    raise SystemExit("no complete GFS cycle found")

def gfs_fields(d, hh, f):
    url = f"{GFS}/gfs.{d}/{hh}/atmos/gfs.t{hh}z.pgrb2.0p50.f{f:03d}"
    rows = [l.split(":") for l in get(url + ".idx").decode().strip().splitlines()]
    parts = []
    for var, lev in FIELDS:
        i = next(i for i, r in enumerate(rows) if r[3] == var and r[4] == lev)
        end = int(rows[i + 1][1]) - 1 if i + 1 < len(rows) else None
        parts.append(get(url, (int(rows[i][1]), end)))
    import pygrib
    tmp = os.path.join(OUT, "_ua.grib2"); open(tmp, "wb").write(b"".join(parts))
    msgs = list(pygrib.open(tmp)); os.remove(tmp)
    if len(msgs) != 4: raise RuntimeError(f"expected 4 GFS fields, got {len(msgs)}")
    lats, lons = msgs[0].latlons()                  # 0.5 degree, lat 90 -> -90, lon 0 -> 359.5
    v = [np.asarray(m.values, float) for m in msgs]
    return lats[:, 0], lons[0], v                   # tropopause Pa, max-wind Pa, u m/s, v m/s

def regrid(a, lat, lon, la, lo):
    """Bilinear sample of a global 0.5 degree field at target lat/lon arrays."""
    y = (lat[0] - la) / (lat[0] - lat[1]); x = ((lo % 360) - lon[0]) / (lon[1] - lon[0])
    y0 = np.clip(np.floor(y).astype(int), 0, a.shape[0] - 2); x0 = np.floor(x).astype(int) % a.shape[1]; x1 = (x0 + 1) % a.shape[1]
    fy, fx = y - y0, x - np.floor(x)
    return (a[y0, x0] * (1 - fx) * (1 - fy) + a[y0, x1] * fx * (1 - fy) + a[y0 + 1, x0] * (1 - fx) * fy + a[y0 + 1, x1] * fx * fy)

def b64(a): return base64.b64encode(a.astype(np.uint8).tobytes()).decode()

def merc_grid(bounds, width):
    la0, lo0, la1, lo1 = bounds
    my = lambda la: math.log(math.tan(math.pi / 4 + math.radians(la) / 2))
    H = int(round(width * (my(la1) - my(la0)) / math.radians(lo1 - lo0)))
    xs = lo0 + (np.arange(width) + .5) * (lo1 - lo0) / width
    ys = my(la1) - (np.arange(H) + .5) * (my(la1) - my(la0)) / H
    LO, LA = np.meshgrid(xs, np.degrees(2 * np.arctan(np.exp(ys)) - math.pi / 2))
    return LA, LO

JET_COL = [(50, (207, 227, 245, 150)), (70, (156, 198, 234, 175)), (90, (93, 159, 214, 185)), (110, (58, 111, 192, 195)),
           (130, (106, 75, 181, 205)), (150, (155, 47, 143, 215))]
# same green > yellow > orange > red scheme as the Upper Air chart (Steven 2026-12-21); bands start at FL150
TOP_COL = [(15, (60, 170, 75, 190)), (25, (140, 200, 50, 200)), (32, (245, 215, 35, 210)), (38, (240, 140, 30, 220)), (45, (205, 40, 30, 230))]

def colorize(v, cols):
    rgba = np.zeros(v.shape + (4,), np.uint8)
    for thr, c in cols: rgba[v >= thr] = c
    return rgba

def jet_png(path, lat, lon, spd, u, v):
    from PIL import Image, ImageDraw
    LA, LO = merc_grid(JB, JW)
    s = regrid(spd, lat, lon, LA, LO)
    im = Image.fromarray(colorize(np.nan_to_num(s), JET_COL), "RGBA")
    dr = ImageDraw.Draw(im)
    la0, lo0, la1, lo1 = JB
    my = lambda la: math.log(math.tan(math.pi / 4 + math.radians(la) / 2))
    H = im.size[1]
    for la in np.arange(la0 + 2, la1, 3.0):
        for lo in np.arange(lo0 + 2, lo1, 3.0 / max(.35, math.cos(math.radians(la)))):
            sp = float(regrid(spd, lat, lon, np.array([la]), np.array([lo]))[0])
            if not sp >= 70: continue
            uu = float(regrid(u, lat, lon, np.array([la]), np.array([lo]))[0]); vv = float(regrid(v, lat, lon, np.array([la]), np.array([lo]))[0])
            x = (lo - lo0) / (lo1 - lo0) * JW; y = (my(la1) - my(la)) / (my(la1) - my(la0)) * H
            n = math.hypot(uu, vv) or 1; L = 2 * (9 + sp / 12); dx, dy = uu / n * L, -vv / n * L
            dr.line([(x - dx / 2, y - dy / 2), (x + dx / 2, y + dy / 2)], fill=(20, 50, 79, 210), width=3)
            a = math.atan2(dy, dx); hx, hy = x + dx / 2, y + dy / 2
            for s2 in (-.5, .5): dr.line([(hx, hy), (hx - 12 * math.cos(a + s2), hy - 12 * math.sin(a + s2))], fill=(20, 50, 79, 210), width=3)
    im.save(path, optimize=True)

def make_gfs(t0, d, hh):
    la0, lo0, la1, lo1 = GRID
    glat = np.arange(la1, la0 - .5, -1.0); glon = np.arange(lo0, lo1 + .5, 1.0)
    GLO, GLA = np.meshgrid(glon, glat)
    hours = []
    for f in HOURS:
        lat, lon, (tp, mp, u, v) = gfs_fields(d, hh, f)
        spd = np.hypot(u, v) * 1.94384
        def q(a, scale, cap=254):
            a = np.where(np.isfinite(a), np.clip(np.rint(a / scale), 0, cap), 255)
            return a
        tpf = regrid(fl_of(tp / 100), lat, lon, GLA, GLO) / 100        # flight level (hundreds of ft)
        mwf = regrid(fl_of(mp / 100), lat, lon, GLA, GLO) / 100
        gu, gv = regrid(u, lat, lon, GLA, GLO), regrid(v, lat, lon, GLA, GLO)
        gs = np.hypot(gu, gv) * 1.94384
        gd = (np.degrees(np.arctan2(-gu, -gv)) + 360) % 360             # direction wind is FROM
        name = f"ua_f{f:03d}.json"
        json.dump({"lat0": la1, "lon0": lo0, "d": 1.0, "ny": len(glat), "nx": len(glon), "order": "north to south, west to east",
                   "tp": b64(q(tpf, 2)), "mf": b64(q(mwf, 2)), "ms": b64(q(gs, 1)), "md": b64(q(gd, 2, 179)),
                   "scale": {"tp": "FL = value x 2", "mf": "FL = value x 2", "ms": "kt", "md": "degrees from = value x 2"}},
                  open(os.path.join(OUT, name), "w"), separators=(",", ":"))
        png = f"jet_f{f:03d}.png"; jet_png(os.path.join(OUT, png), lat, lon, spd, u, v)
        hours.append({"f": f, "valid": (t0 + dt.timedelta(hours=f)).isoformat().replace("+00:00", "Z"), "grid": name, "png": png})
        print(f"  GFS f{f:03d} done")
    return {"cycle": t0.strftime("%Y%m%d %HZ"), "bounds": [[JB[0], JB[1]], [JB[2], JB[3]]], "hours": hours,
            "source": "NOAA GFS 0.5 degree (tropopause and maximum wind)"}

def copy_gfs(prev):
    for h in prev["hours"]:
        for k in ("grid", "png"):
            open(os.path.join(OUT, h[k]), "wb").write(get(f"{SITE}/{h[k]}"))
    return prev

def make_tops():
    now = dt.datetime.now(dt.timezone.utc)
    key = None
    for back in (0, 1):
        day = (now - dt.timedelta(days=back)).strftime("%Y%m%d")
        xml = get(f"{MRMS}/?list-type=2&prefix=CONUS/EchoTop_18_00.50/{day}/").decode()
        keys = re.findall(r"<Key>([^<]+)</Key>", xml)
        while "<IsTruncated>true</IsTruncated>" in xml:
            tok = re.search(r"<NextContinuationToken>([^<]+)<", xml).group(1)
            xml = get(f"{MRMS}/?list-type=2&prefix=CONUS/EchoTop_18_00.50/{day}/&continuation-token={urllib.request.quote(tok, safe='')}").decode()
            keys += re.findall(r"<Key>([^<]+)</Key>", xml)
        if keys: key = sorted(keys)[-1]; break
    if not key: raise RuntimeError("no MRMS echo tops file")
    import pygrib
    tmp = os.path.join(OUT, "_et.grib2"); open(tmp, "wb").write(gzip.decompress(get(f"{MRMS}/{key}")))
    g = pygrib.open(tmp).read(1)[0]
    v = np.asarray(g.values, float); lat, lon = g.latlons(); os.remove(tmp)
    v = np.where(np.isfinite(v) & (v > 0), v * 3.28084, 0)               # km -> thousands of ft
    la_n, lo_w = float(lat[0, 0]), float(lon[0, 0]) - 360 if lon[0, 0] > 180 else float(lon[0, 0])
    if lat[0, 0] < lat[-1, 0]: v = v[::-1]; la_n = float(lat[-1, 0])
    m = re.search(r"_(\d{8})-(\d{6})", key); at = dt.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=dt.timezone.utc)
    # 0.05 degree cells, each the 3rd-highest of its 25 radar pixels, so single bad pixels don't make a top
    ny5, nx5 = v.shape[0] // 5, v.shape[1] // 5
    blk = v[:ny5 * 5, :nx5 * 5].reshape(ny5, 5, nx5, 5).transpose(0, 2, 1, 3).reshape(ny5, nx5, 25)
    R5 = np.partition(blk, 22, axis=2)[:, :, 22]
    # tops grid, max-pooled to TC degrees
    n = int(round(TC / 0.05)); ny, nx = ny5 // n, nx5 // n
    G = R5[:ny * n, :nx * n].reshape(ny, n, nx, n).max(axis=(1, 3))
    G = np.where(G >= 15, np.clip(np.rint(G), 0, 254), 0)                # below 15,000 ft is dropped
    json.dump({"lat0": la_n - TC / 2, "lon0": lo_w + TC / 2, "d": TC, "ny": ny, "nx": nx, "unit": "thousands of ft MSL, 0 = none below 15,000 ft",
               "v": b64(G)}, open(os.path.join(OUT, "tops.json"), "w"), separators=(",", ":"))
    # map image from the 0.05 degree cells
    from PIL import Image
    LA, LO = merc_grid(TB, TW)
    i = np.floor((la_n - LA) / 0.05).astype(int); j = np.floor((LO - lo_w) / 0.05).astype(int)
    inside = (i >= 0) & (j >= 0) & (i < ny5) & (j < nx5)
    P = np.where(inside, R5[np.clip(i, 0, ny5 - 1), np.clip(j, 0, nx5 - 1)], 0)
    Image.fromarray(colorize(P, TOP_COL), "RGBA").save(os.path.join(OUT, "tops.png"), optimize=True)
    return {"time": at.isoformat().replace("+00:00", "Z"), "grid": "tops.json", "png": "tops.png", "bounds": [[TB[0], TB[1]], [TB[2], TB[3]]],
            "source": "NOAA MRMS echo tops (18 dBZ)"}

def main():
    os.makedirs(OUT, exist_ok=True)
    mp = os.path.join(OUT, "manifest.json")
    man = json.load(open(mp)) if os.path.exists(mp) else {"made": dt.datetime.now(dt.timezone.utc).isoformat(timespec="minutes")}
    ok = True
    try:
        t0, d, hh = gfs_cycle(); cyc = t0.strftime("%Y%m%d %HZ"); print("GFS cycle", cyc)
        prev = None
        try: prev = json.loads(get(f"{SITE}/manifest.json", tries=2)).get("ua")
        except Exception: pass
        if prev and prev.get("cycle") == cyc and prev.get("hours"):
            try: man["ua"] = copy_gfs(prev); print("  same cycle as the live site: copied")
            except Exception as e: print("  copy failed, making again:", e); man["ua"] = make_gfs(t0, d, hh)
        else: man["ua"] = make_gfs(t0, d, hh)
    except Exception as e:
        ok = False; print("GFS upper air failed:", e)
    try:
        man["tops"] = make_tops(); print("tops", man["tops"]["time"])
    except Exception as e:
        ok = False; print("echo tops failed:", e)
    json.dump(man, open(mp, "w"), indent=1)
    print("done" if ok else "done with errors")

if __name__ == "__main__":
    main()
