"""FAA CARI-7 over a world grid for this month's sun -> cari/dose.json (read by the page through the layers job as cari-dose.json).

Effective dose rate (ICRP 103, microsieverts per hour, galactic cosmic radiation, monthly average) at
  latitude -88..88 every 4 deg, longitude -180..170 every 10 deg, and the flight levels in FL below.
CARI-7 (FAA Civil Aerospace Medical Institute, free download) runs in batch mode: MENUS = NO! in CARI.INI and a location file
named in DEFAULT.INP; results come back in a .ANS file. Solar modulation: CARI-7's own heliocentric potential table, which the
FAA updates in the download each month (for a month past its table it uses the latest value).
"""
import datetime as dt, glob, json, os, re, subprocess, sys, time

SRC = sys.argv[1] if len(sys.argv) > 1 else r"C:\cari\x"
HERE = os.path.dirname(os.path.abspath(__file__))
EXE = next(x for n in ("CARI-7A.exe", "cari-7.exe", "cari7a420.exe") for x in glob.glob(os.path.join(SRC, "**", n), recursive=True))  # FAA now ships CARI-7A only (2027-01)
W = os.path.dirname(EXE)
NOW = dt.datetime.now(dt.timezone.utc)
MONTH = NOW.strftime("%Y/%m/00")
LATS = list(range(-88, 89, 4))
LONS = list(range(-180, 180, 10))
FL = [0, 50, 100, 150, 200, 250, 300, 350, 390, 430, 470, 510]

ini = open(os.path.join(W, "CARI.INI")).read()
ini = re.sub(r"MENUS     = \S+", "MENUS     = NO!", ini)
ini = re.sub(r"CARI7\.RPT = \S+", "CARI7.RPT = NO!", ini)
open(os.path.join(W, "CARI.INI"), "w").write(ini)

pts = [(la, lo, fl) for fl in FL for la in LATS for lo in LONS]
res = {}
t0 = time.time()
CH = 1500
for c in range(0, len(pts), CH):
    part = pts[c:c + CH]
    lines = [f"{'N' if la >= 0 else 'S'}, {abs(la):.2f}, {'E' if lo >= 0 else 'W'}, {abs(lo):.2f}, F, {max(fl * 100, 0)} , {MONTH}, H0, D2, P0, C4, S0" for la, lo, fl in part]
    nm = f"G{c // CH:03d}.LOC"
    open(os.path.join(W, nm), "w").write("C grid\nSTART----\n" + "\n".join(lines) + "\nSTOP----\n")
    open(os.path.join(W, "DEFAULT.INP"), "w").write(f"0000/00/00\n 0 \n 0 \n 2 \n{nm}\n")
    r = subprocess.run([EXE], cwd=W, input="\n" * 5, capture_output=True, text=True, timeout=3000)
    ans = os.path.join(W, nm[:-4] + ".ANS")
    got = 0
    for ln in open(ans, errors="replace"):
        m = re.match(r"\s*(-?\d+\.\d+),\s*(-?\d+\.\d+),\s*(-?\d+\.\d+),F,\S+,\s*\d+,\s*[\d.]+,TOTAL\s*,\s*([\d.E+-]+)", ln)
        if m:
            la, lo, ft, v = float(m.group(1)), float(m.group(2)), float(m.group(3)), float(m.group(4))
            res[(round(la), round(lo), round(ft / 100))] = v; got += 1
    print(f"chunk {c // CH}: {got}/{len(part)} in {time.time() - t0:.0f}s (rc {r.returncode})", flush=True)

miss = [p for p in pts if p not in res]
if len(miss) > len(pts) * 0.02:
    print(f"too many missing: {len(miss)}"); sys.exit(1)
v = []
for fl in FL:
    for la in LATS:
        for lo in LONS:
            x = res.get((la, lo, fl))
            if x is None:  # fill a rare gap from its neighbor in longitude
                x = res.get((la, lo - 10 if lo > -180 else lo + 10, fl), 0)
            v.append(round(x * 1000))  # nanosieverts per hour
os.makedirs(os.path.join(HERE, "cari"), exist_ok=True)
J = {"made": NOW.strftime("%Y-%m-%dT%H:%MZ"), "month": MONTH[:7], "model": "FAA CARI-7 (ICRP 103 effective dose, galactic cosmic radiation, monthly average)",
     "unit": "nSv/h", "lat": [LATS[0], 4, len(LATS)], "lon": [LONS[0], 10, len(LONS)], "fl": FL, "v": v, "missing": len(miss), "secs": round(time.time() - t0)}
json.dump(J, open(os.path.join(HERE, "cari", "dose.json"), "w"), separators=(",", ":"))
print("ok", len(v), "points", J["secs"], "s; sample 85N FL350", res.get((84, -80, 350)))
