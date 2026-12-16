"""Run FAA CARI-7 over a grid and write cari/dose.json.
Stage 2 probe: copy SOLARMOD files, fetch the FAA heliocentric page, run a small batch LOC test and time it."""
import os, shutil, subprocess, sys, glob, time, urllib.request

SRC = sys.argv[1] if len(sys.argv) > 1 else r"C:\cari\x"
HERE = os.path.dirname(os.path.abspath(__file__))
P = os.path.join(HERE, "cari", "probe")
os.makedirs(P, exist_ok=True)
D = glob.glob(os.path.join(SRC, "**", "cari-7.exe"), recursive=True)[0]
W = os.path.dirname(D)
for f in glob.glob(os.path.join(W, "SOLARMOD", "*")):
    shutil.copy(f, os.path.join(P, os.path.basename(f) + ".txt"))
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
for name, u in [("helio.html", "https://www.faa.gov/data_research/research/med_humanfacs/aeromedical/radiobiology/heliocentric")]:
    try:
        b = urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=60).read()
        open(os.path.join(P, name), "wb").write(b)
    except Exception as e:
        open(os.path.join(P, name + ".err"), "w").write(repr(e))
ini = open(os.path.join(W, "CARI.INI")).read().replace("MENUS     = YES", "MENUS     = NO!").replace("CARI7.RPT = YES", "CARI7.RPT = NO!")
open(os.path.join(W, "CARI.INI"), "w").write(ini)
pts = []
for la in (85, 50, 15):
    for ft in (35000, 41000, 45000):
        for dte in ("2026/11/00", "2025/06/00", "2019/12/00"):
            pts.append(f"N, {la:.4f}, W, {75:.4f}, F, {ft:.1f} , {dte}, H0, D2, P0, C4, S0")
open(os.path.join(W, "T1.LOC"), "w").write("C test\nSTART----\n" + "\n".join(pts) + "\nSTOP----\n")
open(os.path.join(W, "DEFAULT.INP"), "w").write("0000/00/00\n 0 \n 0 \n 2 \nT1.LOC\n")
t = time.time()
r = subprocess.run([D], cwd=W, input="\n" * 5, capture_output=True, text=True, timeout=600)
dt = time.time() - t
out = f"rc={r.returncode} secs={dt:.1f} n={len(pts)}\n{r.stdout[-4000:]}\n-- stderr --\n{r.stderr[-2000:]}\n"
for f in glob.glob(os.path.join(W, "T1.*")):
    out += f"\n===== {f}\n" + open(f, errors="replace").read()[:12000]
open(os.path.join(P, "run2.txt"), "w").write(out)
print(out[:6000])
