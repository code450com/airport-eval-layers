"""WPC heavy-snow odds for Airport Eval's blended snow forecast (2026-12-16).

Downloads the NWS Weather Prediction Center winter probability shapefiles (chance of more than
4, 8 and 12 inches of snow, days 1-3, issued Sep 15 - May 15) from ftp.wpc.ncep.noaa.gov/shapefiles/ww/dayN/
and writes out/wpcsnow.json:
  {"at": ms, "c": cycle ms, "d": [{"n": 1, "a": start ms, "b": end ms, "t": {"4": [{"p": 40, "r": [[[lon, lat], ...], ...]}], "8": [...], "12": [...]}}]}
The page checks which polygons hold the airport and uses the highest chance. A zero-size file means under 10% everywhere.
Public domain (NOAA). Awareness only.
"""
import io, json, os, re, tarfile, time, urllib.request
from datetime import datetime, timezone
import shapefile  # pyshp

BASE = "https://ftp.wpc.ncep.noaa.gov/shapefiles/ww/"
UA = {"User-Agent": "Code450-AirportEval-layers/1.0 (aviation awareness tool)"}
os.makedirs("out", exist_ok=True)


def get(url, tries=3):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return r.read()
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(5 * (i + 1))


def num(v):
    m = re.search(r"\d+(?:\.\d+)?", str(v))
    return float(m.group()) if m else None


def prob_of(rec, fields):
    for i, f in enumerate(fields):
        if re.search(r"prob|label|value|contour|pct|percent", f, re.I):
            v = num(rec[i])
            if v is not None:
                return v * 100 if v <= 1 and v > 0 else v
    for v in rec:  # any numeric field
        if isinstance(v, (int, float)) and 0 < v <= 100:
            return float(v)
    return None


def cat_p(outlook, dn=None):
    """WPC OUTLOOK text -> lowest chance of the category: Slight (10-39%) 10, Moderate (40-69%) 40, High (70%+) 70.
    The page lifts the high end of its range at 30%+ and the low end at 60%+, so Moderate and High count, Slight doesn't."""
    t = str(outlook or "").lower()
    if "less than" in t:
        return None
    m = re.search(r"(\d+)\s*(?:-|%|percent)", t)
    if m:
        return int(m.group(1))
    return {1: 10, 2: 40, 3: 70}.get(dn)


def tms(v):
    try:
        return int(datetime.strptime(str(v)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp() * 1000)
    except ValueError:
        return None


def rings(shape):
    pts, parts = shape.points, list(shape.parts) + [len(shape.points)]
    out = []
    for a, b in zip(parts[:-1], parts[1:]):
        r, last = [], None
        for x, y in pts[a:b]:
            q = [round(x, 2), round(y, 2)]
            if q != last:
                r.append(q)
                last = q
        if len(r) >= 4:
            out.append(r)
    return out


def main():
    names = set()
    for dd in (1, 2, 3):  # files sit in day1/, day2/, day3/
        try:
            idx = get(BASE + "day%d/" % dd).decode("utf-8", "replace")
        except Exception as e:
            print("day%d index failed:" % dd, e)
            continue
        found = re.findall(r'href="(day([123])_psnow_gt_(\d\d)_(\d{10})\.tar)"', idx)
        print("day%d:" % dd, len(found), "dated snow files")
        names |= {("day%d/" % dd + n, d, nn, cyc) for n, d, nn, cyc in found}
    best = {}
    for name, d, nn, cyc in names:
        k = (int(d), int(nn))
        if k not in best or cyc > best[k][1]:
            best[k] = (name, cyc)
    if not best:
        json.dump({"at": int(time.time() * 1000), "c": None, "d": [], "note": "no WPC winter files found (off season Sep 15 - May 15, or the folder changed)"}, open("out/wpcsnow.json", "w"))
        print("no files")
        return
    cyc = max(v[1] for v in best.values())
    c_ms = int(datetime.strptime(cyc, "%Y%m%d%H").replace(tzinfo=timezone.utc).timestamp() * 1000)
    days = {}
    for (d, nn), (name, cy) in sorted(best.items()):
        if cy != cyc:
            continue
        c0 = int(datetime.strptime(cy, "%Y%m%d%H").replace(tzinfo=timezone.utc).timestamp() * 1000)
        day = days.setdefault(d, {"n": d, "a": c0 + (d - 1) * 864e5, "b": c0 + d * 864e5, "t": {}})
        polys = []
        try:
            raw = get(BASE + name)
        except Exception as e:  # one bad file (e.g. a 302 loop on the WPC server) must not lose the whole layer
            print(name, "skipped:", repr(e)[:160])
            raw = None
        if raw:
            with tarfile.open(fileobj=io.BytesIO(raw)) as tf:
                mem = {os.path.splitext(m.name)[1].lower(): tf.extractfile(m).read() for m in tf.getmembers() if m.isfile()}
            if ".shp" in mem and ".dbf" in mem:
                sf = shapefile.Reader(shp=io.BytesIO(mem[".shp"]), shx=io.BytesIO(mem[".shx"]) if ".shx" in mem else None, dbf=io.BytesIO(mem[".dbf"]))
                fields = [f[0] for f in sf.fields[1:]]
                for sr in sf.iterShapeRecords():
                    rec = dict(zip(fields, list(sr.record)))
                    if "OUTLOOK" in rec:  # WPC uses categories, not a number
                        p = cat_p(rec["OUTLOOK"], rec.get("dn"))
                        if p is None:
                            continue  # "Less than 10 percent"
                        se = [tms(rec.get(k)) for k in ("START_TIME", "END_TIME")]
                        if se[0] and se[1]:
                            day["a"], day["b"] = se
                    else:
                        p = prob_of(list(sr.record), fields)
                    rr = rings(sr.shape)
                    if p is not None and rr:
                        polys.append({"p": round(p), "r": rr})
        day["t"][str(nn)] = polys
        print(name, len(polys), "polygons")
    for v in days.values():
        v["a"], v["b"] = int(v["a"]), int(v["b"])
    json.dump({"at": int(time.time() * 1000), "c": c_ms, "d": [days[k] for k in sorted(days)]}, open("out/wpcsnow.json", "w"), separators=(",", ":"))


if __name__ == "__main__":
    main()
