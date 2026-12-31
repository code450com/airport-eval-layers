"""Code450 Airport Eval: lightning layer from the GOES satellites' lightning mappers (GLM). Runs every 10 minutes (glm.yml).

Writes ./out_glm/glm.json (published to the `glm` branch, read by the page through raw.githubusercontent.com):
  {"t": newest data time (ISO, UTC), "win": minutes covered, "sats": ["G19", "G18"],
   "c": [[lat, lon, flashes, age_min], ...]}   one row per 0.1 degree box that had lightning; age_min = minutes since its newest flash.
Source: NOAA GOES-East (G19) and GOES-West (G18) GLM Level 2 flashes on the NOAA Open Data AWS buckets, public domain.
Covers the Americas, most of the Atlantic and the eastern and central Pacific (about 54N to 54S). Nothing over Europe, Africa or Asia.
The mapper sees cloud flashes and ground strikes alike and misses some, more by day. Awareness only, not for flight planning.
"""
import datetime as dt, json, os, re, sys, urllib.request
from concurrent.futures import ThreadPoolExecutor
import numpy as np

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out_glm")
WIN = 20  # minutes of flashes kept
SATS = ["19", "18"]

def get(u, tries=3):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "airport-eval-layers"}), timeout=40) as r: return r.read()
        except Exception as e:
            if i == tries - 1: raise

def start(k):
    m = re.search(r"_s(\d{4})(\d{3})(\d{2})(\d{2})(\d{2})", k)
    return dt.datetime(int(m.group(1)), 1, 1, int(m.group(3)), int(m.group(4)), int(m.group(5)), tzinfo=dt.timezone.utc) + dt.timedelta(days=int(m.group(2)) - 1)

def keys(sat, now):
    ks = []
    for h in (now - dt.timedelta(hours=1), now):
        pre = f"GLM-L2-LCFA/{h:%Y/%j/%H}/"
        xml = get(f"https://noaa-goes{sat}.s3.amazonaws.com/?list-type=2&prefix={pre}").decode()
        ks += re.findall(r"<Key>([^<]+)</Key>", xml)
    return [k for k in sorted(ks) if (now - start(k)).total_seconds() <= WIN * 60]

def fetch(sat, k):
    try: return get(f"https://noaa-goes{sat}.s3.amazonaws.com/{k}")
    except Exception as e: print("skip", k, e, file=sys.stderr); return None

def flashes(raw, k):  # netCDF/HDF5 is not thread safe: files download in threads, but are read one at a time
    import netCDF4
    try:
        if raw is None: raise ValueError("no file")
        ds = netCDF4.Dataset("m", memory=raw)
        la = np.ma.filled(ds["flash_lat"][:].astype(float), np.nan); lo = np.ma.filled(ds["flash_lon"][:].astype(float), np.nan)
        q = np.ma.filled(ds["flash_quality_flag"][:], 1) if "flash_quality_flag" in ds.variables else np.zeros(len(la))
        ds.close(); ok = np.isfinite(la) & np.isfinite(lo) & (q == 0)
        return la[ok], lo[ok], start(k)
    except Exception as e:
        print("skip", k, e, file=sys.stderr); return np.array([]), np.array([]), start(k)

def main():
    os.makedirs(OUT, exist_ok=True); now = dt.datetime.now(dt.timezone.utc); cells = {}; newest = None; used = []
    for sat in SATS:
        try: ks = keys(sat, now)
        except Exception as e: print("no list for G" + sat, e, file=sys.stderr); continue
        if not ks: continue
        used.append("G" + sat)
        with ThreadPoolExecutor(8) as ex: raws = list(ex.map(lambda k: fetch(sat, k), ks))
        got = [flashes(r, k) for r, k in zip(raws, ks)]
        for la, lo, t in got:
            newest = t if newest is None or t > newest else newest
            for a, o in zip(np.round(la, 1), np.round(lo, 1)):
                key = (float(a), float(o)); c = cells.get(key)
                # the two satellites overlap over the Americas: count each box once, from whichever satellite saw more
                if c is None: cells[key] = {sat: 1, "t": t}
                else: c[sat] = c.get(sat, 0) + 1; c["t"] = max(c["t"], t)
    if newest is None: print("no GLM data", file=sys.stderr); sys.exit(1)
    rows = [[k[0], k[1], max(v.get(s, 0) for s in SATS), max(0, round((newest - v["t"]).total_seconds() / 60))] for k, v in cells.items()]
    rows.sort(key=lambda r: -r[3])  # oldest first, so the newest draw on top
    json.dump({"t": (newest + dt.timedelta(seconds=20)).strftime("%Y-%m-%dT%H:%M:%SZ"), "win": WIN, "sats": used, "c": rows}, open(os.path.join(OUT, "glm.json"), "w"), separators=(",", ":"))
    print(len(rows), "boxes with lightning,", sum(r[2] for r in rows), "flashes, newest", newest, used)

if __name__ == "__main__": main()
