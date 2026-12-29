"""FAA IFR Enroute High Altitude charts as map tiles for Code450 Airport Eval (the "IFR High" base map).

Why: the FAA's own IFR_High tile service (tiles.arcgis.com .../IFR_High) has blank tiles over much of the
middle and east of the U.S. (seen 2026-12-17 on an MMSD-KFNL trip: chart stopped at a diagonal line west of KABQ).
So this job makes the same picture from the FAA's own GeoTIFFs and the page uses it first, the FAA tiles second.

Runs from .github/workflows/ifrh.yml once a day; does the work only when a new 56-day enroute cycle is in
effect (or IFRH_FORCE=1). Source: https://aeronav.faa.gov/enroute/MM-DD-YYYY/ENR_H01..H12.zip, ENR_AKH01..02.zip
(FAA Aeronautical Information Services, public domain). Writes out_ifrh/tiles/{z}/{x}/{y}.webp (XYZ, Web
Mercator, zoom 5-10) and out_ifrh/cycle.txt; the workflow publishes them to the "ifrh" branch (replaced each cycle),
read by the page at https://raw.githubusercontent.com/code450com/airport-eval-layers/ifrh/tiles/{z}/{x}/{y}.webp

Each chart sheet is cut to its neatline (the heavy border around the map) so the title and legend panels
don't cover the next chart. Awareness only, not for navigation.
"""
import os, re, subprocess, sys, zipfile
from datetime import datetime, timezone
import numpy as np
import requests
from PIL import Image

Image.MAX_IMAGE_PIXELS = None
UA = {"User-Agent": "Code450-AirportEval-layers/1.0 (github.com/code450com/airport-eval-layers)"}
ROOT = "https://aeronav.faa.gov/enroute/"
OUT = os.environ.get("IFRH_OUT", "out_ifrh")
WORK = os.environ.get("IFRH_WORK", "work_ifrh")
PREV = "https://raw.githubusercontent.com/code450com/airport-eval-layers/ifrh/cycle.txt"
FORCE = os.environ.get("IFRH_FORCE") == "1"
ONLY = [s for s in os.environ.get("IFRH_ONLY", "").split(",") if s]  # test runs: e.g. "H05"
SHEETS = [f"H{n:02d}" for n in range(1, 13)] + ["AKH01", "AKH02"]
ZOOM = os.environ.get("IFRH_ZOOM", "5-10")  # zoom 10 since 2026-12-29 (Steven: sharper chart); the sheets are 400 dpi, about 92 m a pixel
S = requests.Session(); S.headers.update(UA)


def run(*a):
    print("+", " ".join(a), flush=True)
    subprocess.run(a, check=True)


def cycle():
    """Newest enroute folder whose date is today or earlier."""
    html = S.get(ROOT, timeout=60).text
    today = datetime.now(timezone.utc).date()
    ds = []
    for m in set(re.findall(r"/enroute/(\d\d)-(\d\d)-(\d{4})/", html)):
        d = datetime(int(m[2]), int(m[0]), int(m[1])).date()
        if d <= today:
            ds.append(d)
    if not ds:
        sys.exit("no enroute cycle folder found")
    return max(ds).strftime("%m-%d-%Y")


def neatline(tif):
    """Pixel box (x0, y0, w, h) inside the chart's neatline: the widest gap between heavy full-length lines."""
    a = np.asarray(Image.open(tif).convert("L")) < 110
    box = []
    for f, n in ((a.mean(0), a.shape[1]), (a.mean(1), a.shape[0])):
        idx = np.where(f > 0.5)[0]
        if len(idx) < 2:
            box += [0, n]; continue
        runs, s = [], idx[0]
        for p, q in zip(idx[:-1], idx[1:]):
            if q != p + 1:
                runs.append((s, p)); s = q
        runs.append((s, idx[-1]))
        best = max(((r1[1] + 1, r2[0]) for r1, r2 in zip(runs[:-1], runs[1:])), key=lambda g: g[1] - g[0], default=(0, n))
        if best[1] - best[0] < 0.5 * n:  # no clear border: keep the whole sheet
            best = (0, n)
        box += [best[0] + 3, best[1] - best[0] - 6]
    return box[0], box[2], box[1], box[3]


def main():
    cyc = cycle()
    try:
        prev = S.get(PREV, timeout=30).text.strip() if not FORCE else ""
    except Exception:
        prev = ""
    print("cycle", cyc, "published", prev or "(none)")
    if prev == cyc and not ONLY:
        print("already published; nothing to do")
        open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a").write("skip=1\n")
        return
    os.makedirs(WORK, exist_ok=True)
    warped = []
    for sh in (ONLY or SHEETS):
        z = os.path.join(WORK, sh + ".zip")
        r = S.get(f"{ROOT}{cyc}/ENR_{sh}.zip", timeout=300)
        if r.status_code != 200:
            print("missing", sh, r.status_code); continue
        open(z, "wb").write(r.content)
        with zipfile.ZipFile(z) as zf:
            tifs = [n for n in zf.namelist() if n.lower().endswith(".tif")]
            for t in tifs:
                zf.extract(t, WORK)
        os.remove(z)
        for t in tifs:
            src = os.path.join(WORK, t)
            x0, y0, w, h = neatline(src)
            print(sh, t, "neatline box", x0, y0, w, h, flush=True)
            cut = src[:-4] + "_cut.tif"
            run("gdal_translate", "-q", "-srcwin", str(x0), str(y0), str(w), str(h), src, cut)
            wm = src[:-4] + "_3857.tif"
            # 76.44 m = zoom 11 pixel size: keeps the sheets' own ~92 m detail for the zoom 10 tiles we cut
            run("gdalwarp", "-q", "-overwrite", "-t_srs", "EPSG:3857", "-tr", "76.437", "76.437", "-r", "bilinear",
                "-dstalpha", "-co", "COMPRESS=DEFLATE", "-co", "TILED=YES", "-co", "BIGTIFF=IF_SAFER", cut, wm)
            os.remove(src); os.remove(cut)
            warped.append(wm)
    if not warped:
        sys.exit("no charts downloaded")
    vrt = os.path.join(WORK, "all.vrt")
    run("gdalbuildvrt", "-q", vrt, *warped)
    run("gdal2tiles.py", "--xyz", "-q", "-z", ZOOM, "-r", "bilinear", "-w", "none", "--processes=4",
        "--tiledriver=WEBP", "--webp-quality=80", vrt, os.path.join(OUT, "tiles"))
    open(os.path.join(OUT, "cycle.txt"), "w").write(cyc + "\n")
    n = sum(len(f) for _, _, f in os.walk(os.path.join(OUT, "tiles")))
    print("tiles", n)


if __name__ == "__main__":
    main()
