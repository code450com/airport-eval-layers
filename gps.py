"""GPS interference for Code450 Airport Eval: where airplanes lost GPS accuracy yesterday, plus EASA's FIR list.

Runs once a day from .github/workflows/gps.yml (about 03:10Z) and writes gps.json to the "gps" branch; the hourly
layers job copies it into gh-pages so the page reads it at https://code450com.github.io/airport-eval-layers/gps.json.

1. Observed (ADS-B): adsb.lol publishes every day's whole-sky history as a GitHub release (globe_history_YYYY,
   Open Database License 1.0). Each aircraft trace carries the ADS-B navigation accuracy it broadcast (NACp).
   For every 0.5 degree cell we count the aircraft that flew through it airborne, and the ones whose NACp was
   mostly under 8 (worse than 93 m) there or that readsb marked "GPS lost" (gpsOkBefore). Same idea as GPSJam.org.
   Aircraft that report bad accuracy everywhere all day (old or broken equipment) are left out, and one bad
   aircraft is subtracted per cell to keep single odd airplanes from coloring a cell.
2. EASA SIB 2022-02 page: the "impacted FIRs in the last 7 days / 30 days" tables (ICAO id, spoofing yes/no).

gps.json:
  { made, day, d: 0.5, src, cells: [[lat, lon, n, bad, m2, m10], ...], easa: {at7, at30, d7: [[icao, spoof]], d30: [...]}, errs }
  lat/lon = the cell's south-west corner; n = aircraft seen, bad = aircraft that lost GPS (after the -1);
  m2 / m10 = 7-day bit masks (bit 0 = this day) of days the cell had 2% / 10% or more aircraft losing GPS.
Data: adsb.lol (ODbL 1.0, https://www.adsb.lol/docs/open-data/historical/) and EASA. Awareness only.
"""
import gzip, json, os, re, subprocess, sys, tarfile, time
from datetime import datetime, timedelta, timezone
from multiprocessing import Pool
import requests

try:
    import orjson
    loads = orjson.loads
except ImportError:  # slower, still works
    loads = json.loads

D = 0.5
UA = {"User-Agent": "Code450-AirportEval-layers/1.0 (github.com/code450com/airport-eval-layers)"}
OUT = os.environ.get("GPS_OUT", "out_gps")
PREV = os.environ.get("GPS_PREV", "https://raw.githubusercontent.com/code450com/airport-eval-layers/gps/gps.json")
EASA = "https://www.easa.europa.eu/en/domains/air-operations/global-navigation-satellite-system-outages-and-alterations"
LIMIT = int(os.environ.get("GPS_LIMIT", "0"))  # test runs: stop after this many traces
FORCE = os.environ.get("GPS_FORCE") == "1"
errs = []


def log(*a):
    print(*a, flush=True)


def day_urls():
    """Newest day with a full (prod or staging) release, and its part URLs."""
    now = datetime.now(timezone.utc)
    for y in (now.year, now.year - 1):
        try:
            r = requests.get(f"https://raw.githubusercontent.com/adsblol/globe_history_{y}/main/PREFERRED_RELEASES.txt", headers=UA, timeout=60)
            if not r.ok:
                continue
            for line in r.text.splitlines():
                if "mlatonly" in line or not line.strip():
                    continue
                m = re.search(r"/v(\d{4})\.(\d\d)\.(\d\d)-", line)
                if not m:
                    continue
                day = f"{m[1]}-{m[2]}-{m[3]}"
                if now - datetime.fromisoformat(day + "T00:00:00+00:00") > timedelta(days=4):
                    return None, None
                return day, [u.strip() for u in line.split(",") if u.strip()]
        except Exception as e:
            errs.append(f"release list {y}: {e}")
    return None, None


def one(raw):
    """One aircraft trace -> (cells {key: [good, bad]}, good readings, bad readings) or None."""
    try:
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        if b"nac_p" not in raw and b"gpsOk" not in raw:
            return None
        j = loads(raw)
    except Exception:
        return None
    nac, lt, C, g, b = None, -1e9, {}, 0, 0
    for p in j.get("trace") or ():
        if len(p) < 9:
            continue
        t, det = p[0], p[8]
        if det:
            if "gpsOkBefore" in det:
                nac, lt = 0, t
            elif det.get("nac_p") is not None:
                nac, lt = det["nac_p"], t
        alt = p[3]
        if nac is None or t - lt > 600 or alt == "ground" or alt is None or p[1] is None:
            continue
        k = (int(p[1] // D), int(p[2] // D))
        c = C.get(k)
        if c is None:
            c = C[k] = [0, 0]
        if nac < 8:
            c[1] += 1; b += 1
        else:
            c[0] += 1; g += 1
    return (C, g, b) if C else None


def members(urls):
    cmd = ["curl", "-sSfL", "--retry", "3", "--retry-delay", "10", "-A", UA["User-Agent"]] + urls
    pr = subprocess.Popen(cmd, stdout=subprocess.PIPE, bufsize=1 << 20)
    n = 0
    with tarfile.open(fileobj=pr.stdout, mode="r|") as tf:
        for m in tf:
            if not m.isfile() or not m.name.lstrip("./").startswith("traces/"):
                continue
            f = tf.extractfile(m)
            if f:
                yield f.read()
                n += 1
                if LIMIT and n >= LIMIT:
                    break
    pr.kill()


def observed(urls):
    N, B, seen, skipped = {}, {}, 0, 0
    t0 = time.time()
    with Pool(max(1, (os.cpu_count() or 2))) as pool:
        for res in pool.imap_unordered(one, members(urls), chunksize=64):
            seen += 1
            if seen % 50000 == 0:
                log(f"  {seen} traces, {time.time() - t0:.0f} s")
            if not res:
                continue
            C, g, b = res
            if g == 0 and len(C) >= 20:  # bad all day over a wide area: the airplane's own equipment
                skipped += 1
                continue
            for k, (cg, cb) in C.items():
                N[k] = N.get(k, 0) + 1
                if cb > cg:
                    B[k] = B.get(k, 0) + 1
    log(f"observed: {seen} traces, {len(N)} cells, {sum(1 for k in B if B[k] > 1)} cells with 2+ aircraft losing GPS, {skipped} always-bad aircraft left out, {time.time() - t0:.0f} s")
    if seen < 1000:
        raise RuntimeError(f"only {seen} traces read")
    return N, B


def easa():
    r = requests.get(EASA, headers={**UA, "Accept": "text/html"}, timeout=90)
    r.raise_for_status()
    h = r.text
    out = {}
    for m in re.finditer(r"impacted\s+FIRs\s+in\s+the\s+last\s+(\d+)\s+days?(?:\s+on\s+([0-9/.\-]+))?", h, re.I):
        nd, at = m[1], m[2] or ""
        tb = re.search(r"<table.*?</table>", h[m.end():m.end() + 400000], re.S | re.I)
        if not tb:
            continue
        rows = re.findall(r"<tr.*?</tr>", tb.group(0), re.S | re.I)
        txt = lambda c: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c)).strip()
        hdr, L = None, []
        for row in rows:
            cells = [txt(c) for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row, re.S | re.I)]
            low = [c.lower() for c in cells]
            if hdr is None and any("spoof" in c for c in low):
                hdr = low
                log(f"EASA {nd}-day header:", cells)
                continue
            if len(L) < 3:
                log(f"EASA {nd}-day row:", cells)
            # columns by header (rank, region, ICAO, name, spoofing, reported): the region can also be four letters ("ASIA")
            ii = next((i for i, c in enumerate(hdr or []) if "icao" in c), None)
            si = next((i for i, c in enumerate(hdr or []) if "spoof" in c), None)
            off = len(cells) - len(hdr) if hdr else 0  # a row without the rank cell shifts left
            ic = cells[ii + off] if ii is not None and 0 <= ii + off < len(cells) and re.fullmatch(r"[A-Z]{4}", cells[ii + off]) else None
            if not ic:
                ic = next((c for c in cells if re.fullmatch(r"[A-Z]{4}", c) and c not in ("ASIA", "EURO", "AFRI", "MIDE")), None)
            if not ic:
                continue
            sp = 1 if si is not None and 0 <= si + off < len(cells) and "*" in cells[si + off] else 0
            L.append([ic, sp])
        if L and f"d{nd}" not in out:
            out[f"d{nd}"] = L
            out[f"at{nd}"] = at
    if not out:
        raise RuntimeError("EASA page: no FIR tables found")
    log("EASA:", {k: (len(v) if isinstance(v, list) else v) for k, v in out.items()})
    return out


def main():
    os.makedirs(OUT, exist_ok=True)
    prev = {}
    try:
        r = requests.get(PREV, headers=UA, timeout=60)
        if r.ok:
            prev = r.json()
    except Exception as e:
        errs.append(f"previous gps.json: {e}")
    J = dict(prev) if prev else {"cells": []}
    J["d"] = D
    J["src"] = "adsb.lol globe_history (ODbL 1.0) and EASA SIB 2022-02 FIR tables"
    day, urls = day_urls()
    if not day:
        errs.append("no adsb.lol release in the last 4 days")
    elif day == prev.get("day") and not FORCE:
        log(f"{day} already done; only refreshing EASA")
    else:
        log(f"adsb.lol day {day}: {len(urls)} parts")
        try:
            N, B = observed(urls)
            old = {(round(c[0] / D), round(c[1] / D)): c for c in prev.get("cells", [])}
            # days since the previous run (normally 1) shift the 7-day masks
            sh = 1
            if prev.get("day"):  # same day again (forced): redo today's bit, no shift
                sh = max(0, (datetime.fromisoformat(day) - datetime.fromisoformat(prev["day"])).days)
            cells = []
            for k in set(N) | set(old):
                n, b = N.get(k, 0), max(0, B.get(k, 0) - 1)
                pct = b / n if n >= 3 else 0
                o = old.get(k)
                b2, b10 = ((o[4] << sh) & ~(0 if sh else 1), (o[5] << sh) & ~(0 if sh else 1)) if o else (0, 0)
                m2 = (b2 | (1 if pct >= .02 else 0)) & 127
                m10 = (b10 | (1 if pct >= .10 else 0)) & 127
                if m2 or m10:
                    cells.append([round(k[0] * D, 1), round(k[1] * D, 1), n, b, m2, m10])
            cells.sort()
            J["cells"], J["day"] = cells, day
            log(f"{len(cells)} cells kept")
        except Exception as e:
            errs.append(f"observed: {e}")
            log("observed failed:", e)
    try:
        J["easa"] = easa()
    except Exception as e:
        errs.append(f"EASA: {e}")
        log("EASA failed:", e)
    J["made"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    J["errs"] = errs
    with open(os.path.join(OUT, "gps.json"), "w") as f:
        json.dump(J, f, separators=(",", ":"))
    log("wrote gps.json", os.path.getsize(os.path.join(OUT, "gps.json")), "bytes; errors:", errs)


if __name__ == "__main__":
    main()
