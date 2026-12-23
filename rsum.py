"""Code450 Airport Eval: radar summary layer (echo strength, storm tops, storm movement). Runs every 10 minutes (rsum.yml).

Writes to ./out_rsum (published to the `rsum` branch, read by the page through raw.githubusercontent.com):
  - rsum.json: storm cells (>= 40 dBZ, top FL200 and up) with position, highest echo top (hundreds of ft), max dBZ, area,
    and movement (knots, direction it is moving toward). Movement is found by comparing the newest NOAA MRMS radar picture with
    the one 30 minutes earlier (optical flow), then averaged over each storm and blended with the storms around it.
  - rsum.png: Web Mercator picture of echo strength (20/30/40/50 dBZ), same bounds as tops.png.
  - rtops.json: echo tops grid (0.2 degree, thousands of ft MSL, 0 = below 15,000 ft), same layout as tops.json.
Sources: NOAA MRMS (MergedReflectivityQCComposite, EchoTop_18) on the NOAA Open Data AWS bucket, public domain.
Echo tops are a minimum (18 dBZ), not cloud tops. Motion is an estimate. Awareness only, not for flight planning.
"""
import datetime as dt, gzip, json, math, os, re, urllib.request
import numpy as np
from upper import get, merc_grid, colorize, b64, TB, TW, MRMS

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out_rsum")
ECHO_COL = [(20, (72, 170, 90, 120)), (30, (250, 204, 21, 150)), (40, (249, 128, 0, 175)), (50, (225, 29, 29, 195))]

def keys(prod, back):
    now = dt.datetime.now(dt.timezone.utc); out = []
    for b in range(back + 1):
        day = (now - dt.timedelta(days=b)).strftime("%Y%m%d")
        xml = get(f"{MRMS}/?list-type=2&prefix=CONUS/{prod}/{day}/").decode(); ks = re.findall(r"<Key>([^<]+)</Key>", xml)
        while "<IsTruncated>true</IsTruncated>" in xml:
            tok = re.search(r"<NextContinuationToken>([^<]+)<", xml).group(1)
            xml = get(f"{MRMS}/?list-type=2&prefix=CONUS/{prod}/{day}/&continuation-token={urllib.request.quote(tok, safe='')}").decode(); ks += re.findall(r"<Key>([^<]+)</Key>", xml)
        out = sorted(ks) + out
    return out

def when(k):
    m = re.search(r"_(\d{8})-(\d{6})", k); return dt.datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=dt.timezone.utc)

def grid(k):
    import pygrib
    tmp = os.path.join(OUT, "_g.grib2"); open(tmp, "wb").write(gzip.decompress(get(f"{MRMS}/{k}")))
    g = pygrib.open(tmp).read(1)[0]; v = np.asarray(np.ma.filled(g.values, np.nan), float); lat, lon = g.latlons(); os.remove(tmp)
    la_n, lo_w = float(lat[0, 0]), float(lon[0, 0]) - (360 if lon[0, 0] > 180 else 0)
    if lat[0, 0] < lat[-1, 0]: v = v[::-1]; la_n = float(lat[-1, 0])
    return v, la_n, lo_w

def pool(v, n=5):
    ny, nx = v.shape[0] // n * n, v.shape[1] // n * n; b = v[:ny, :nx].reshape(ny // n, n, nx // n, n)
    return np.where(np.isnan(b), -99, b).max(axis=(1, 3))

def main():
    import cv2
    from scipy import ndimage as ndi
    from PIL import Image
    os.makedirs(OUT, exist_ok=True)
    R = keys("MergedReflectivityQCComposite_00.50", 1); E = keys("EchoTop_18_00.50", 1)
    if not R or not E: raise RuntimeError("no MRMS files")
    k0 = R[-1]; t0 = when(k0)
    k30 = min(R, key=lambda k: abs((when(k) - (t0 - dt.timedelta(minutes=30))).total_seconds()))
    ke = min(E, key=lambda k: abs((when(k) - t0).total_seconds()))
    dtm = (t0 - when(k30)).total_seconds() / 60
    if dtm < 20: raise RuntimeError("no radar picture 30 min earlier")
    v0, la_n, lo_w = grid(k0); v30, _, _ = grid(k30); ve, ela, elo = grid(ke)
    R0 = pool(np.where(np.isfinite(v0) & (v0 > -90), v0, np.nan)); R30 = pool(np.where(np.isfinite(v30) & (v30 > -90), v30, np.nan))
    ET = pool(np.where(np.isfinite(ve) & (ve > 0), ve * 3.28084, 0))          # km -> thousands of ft
    la0, lo0 = la_n - 0.025, lo_w + 0.025                                       # centre of the first 0.05 degree cell
    # echo picture
    LA, LO = merc_grid(TB, TW)
    i = np.floor((la_n - LA) / 0.05).astype(int); j = np.floor((LO - lo_w) / 0.05).astype(int)
    ins = (i >= 0) & (j >= 0) & (i < R0.shape[0]) & (j < R0.shape[1])
    P = np.where(ins, R0[np.clip(i, 0, R0.shape[0] - 1), np.clip(j, 0, R0.shape[1] - 1)], -99)
    Image.fromarray(colorize(P, ECHO_COL), "RGBA").save(os.path.join(OUT, "rsum.png"))
    # tops grid for the altitude comparison
    n = 4; ny, nx = ET.shape[0] // n, ET.shape[1] // n
    G = ET[:ny * n, :nx * n].reshape(ny, n, nx, n).max(axis=(1, 3)); G = np.where(G >= 15, np.clip(np.rint(G), 0, 254), 0)
    json.dump({"lat0": la_n - 0.1, "lon0": lo_w + 0.1, "d": 0.2, "ny": ny, "nx": nx, "unit": "thousands of ft MSL, 0 = none below 15,000 ft", "v": b64(G),
               "time": when(ke).isoformat().replace("+00:00", "Z")}, open(os.path.join(OUT, "rtops.json"), "w"), separators=(",", ":"))
    # motion by optical flow on 0.05 degree pictures
    u8 = lambda a: np.clip((a + 10) * 3.4, 0, 255).astype(np.uint8)
    fl = cv2.calcOpticalFlowFarneback(u8(R30), u8(R0), None, 0.5, 4, 25, 4, 7, 1.5, 0)
    mask = R0 >= 40
    lab, nl = ndi.label(ndi.binary_dilation(mask, iterations=2) & (R0 >= 30) | mask)
    cells = []
    for q in range(1, nl + 1):
        m = (lab == q) & mask; a = int(m.sum())
        if a < 8: continue
        ys, xs = np.nonzero(m); cy, cx = ys.mean(), xs.mean(); top = float(ET[m].max())
        if top < 20 or top > 75: continue
        f = fl[m].mean(axis=0); lat = la0 - cy * 0.05; lon = lo0 + cx * 0.05
        dx = f[0] * 0.05 * math.cos(math.radians(lat)) * 60 / (dtm / 60); dy = -f[1] * 0.05 * 60 / (dtm / 60)
        cells.append({"lat": round(lat, 2), "lon": round(lon, 2), "tp": int(round(top * 10)), "dbz": int(round(float(R0[m].max()))), "area": a,
                      "spd": float(math.hypot(dx, dy)), "dir": float((math.degrees(math.atan2(dx, dy)) + 360) % 360)})
    # blend each storm's motion with the larger storms within 240 NM (moves as a system; single small cells are rough)
    nm = lambda a, b: math.hypot((b["lat"] - a["lat"]) * 60, (b["lon"] - a["lon"]) * 60 * math.cos(math.radians((a["lat"] + b["lat"]) / 2)))
    comp = lambda c: (c["spd"] * math.sin(math.radians(c["dir"])), c["spd"] * math.cos(math.radians(c["dir"])))
    new = []
    for c in cells:
        nb = [o for o in cells if o["area"] >= 20 and nm(c, o) < 240]
        ux, uy = comp(c)
        if len(nb) >= 2:
            mx = float(np.median([comp(o)[0] for o in nb])); my = float(np.median([comp(o)[1] for o in nb])); ux, uy = .3 * ux + .7 * mx, .3 * uy + .7 * my
        new.append((ux, uy))
    for c, (ux, uy) in zip(cells, new):
        c["spd"] = int(round(math.hypot(ux, uy))); c["dir"] = int(round((math.degrees(math.atan2(ux, uy)) + 360) % 360))
    cells.sort(key=lambda c: (-c["tp"], -c["area"])); cells = cells[:300]
    json.dump({"time": t0.isoformat().replace("+00:00", "Z"), "tops": when(ke).isoformat().replace("+00:00", "Z"), "dt": round(dtm), "png": "rsum.png",
               "bounds": [[TB[0], TB[1]], [TB[2], TB[3]]], "cells": cells, "src": "NOAA MRMS composite reflectivity and 18 dBZ echo tops"},
              open(os.path.join(OUT, "rsum.json"), "w"), separators=(",", ":"))
    print("cells", len(cells), "radar", t0, "tops", when(ke), "dt", round(dtm))

if __name__ == "__main__":
    main()
