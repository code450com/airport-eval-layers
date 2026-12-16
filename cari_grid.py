"""Run FAA CARI-7 over a grid and write cari/dose.json (stage 1: probe the download, copy its text files and
the program's first output into cari/probe/ so the input format can be read)."""
import os, shutil, subprocess, sys, glob

SRC = sys.argv[1] if len(sys.argv) > 1 else r"C:\cari\x"
HERE = os.path.dirname(os.path.abspath(__file__))
P = os.path.join(HERE, "cari", "probe")
os.makedirs(P, exist_ok=True)
lst = []
for root, _, files in os.walk(SRC):
    for f in files:
        fp = os.path.join(root, f); sz = os.path.getsize(fp); rel = os.path.relpath(fp, SRC)
        lst.append(f"{sz:>10}  {rel}")
        ext = f.lower().rsplit(".", 1)[-1] if "." in f else ""
        if sz < 300_000 and ext in ("txt", "ini", "md", "inp", "dat", "csv", "bat", "cfg", "def", "loc", "fli", "out", "log") and len(lst) < 400:
            d = os.path.join(P, "files", os.path.dirname(rel)); os.makedirs(d, exist_ok=True)
            shutil.copy(fp, d)
open(os.path.join(P, "listing.txt"), "w").write("\n".join(lst))
exes = [x for x in glob.glob(os.path.join(SRC, "**", "*.exe"), recursive=True)]
log = []
for e in exes[:3]:
    try:
        r = subprocess.run([e], cwd=os.path.dirname(e), input="\n\n\n", capture_output=True, text=True, timeout=60)
        log.append(f"== {e} rc={r.returncode}\n{r.stdout[-6000:]}\n-- stderr --\n{r.stderr[-3000:]}")
    except Exception as ex:
        log.append(f"== {e} failed: {ex}")
open(os.path.join(P, "run.txt"), "w").write("\n\n".join(log))
print("\n".join(lst[:200])); print("\n\n".join(log)[:8000])
