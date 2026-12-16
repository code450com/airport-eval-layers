"""Code450 Airport Eval: space weather inputs for the page's blended SPACE WX answer (swx.json).

Runs in the hourly layers job and adds to ./out:
  - swx.json
      scales: NOAA R (radio blackout), S (solar radiation), G (geomagnetic) now and the 3-day forecast
      adv:    ICAO space weather advisories in force (SWPC, PECASUS, ACFJ): effect (HF COM, GNSS, RADIATION),
              severity (MOD/SEV), and per forecast time the areas (latitude bands + longitude range) and flight levels
      drap:   NOAA D-RAP highest affected HF frequency (MHz, 1 dB absorption) on its lat/lon grid
      kp:     planetary K index forecast (3-hour steps)
      ssn:    latest monthly sunspot number (solar cycle phase for the cosmic-ray dose model)
      alerts: the latest few SWPC alerts/warnings (product id + first line)
  - swx-raw.txt: the first lines of each feed (for checking formats)
Every part is independent: a failed feed is listed in "errs" and the rest still publish.
Sources: NOAA Space Weather Prediction Center (public). Awareness only.
"""
import datetime as dt, json, os, re, time, urllib.request

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
S = "https://services.swpc.noaa.gov"
UA = "Mozilla/5.0 (compatible; code450-airport-eval-layers; GitHub Action)"
NOW = dt.datetime.now(dt.timezone.utc)
ERRS, RAW = [], []


def get(url, tries=3, timeout=40):
    last = None
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"}), timeout=timeout) as r:
                b = r.read()
                RAW.append(f"===== {url}  [{r.status}] ACAO={r.headers.get('Access-Control-Allow-Origin')}\n" + b[:2500].decode("utf-8", "replace"))
                return b
        except Exception as e:
            last = e; time.sleep(3 * (k + 1))
    raise last


def jget(url): return json.loads(get(url).decode("utf-8", "replace"))


def part(name, fn, J):
    try:
        J[name] = fn()
    except Exception as e:
        ERRS.append(f"{name}: {type(e).__name__}: {e}"[:300])


def scales():
    j = jget(f"{S}/products/noaa-scales.json")
    out = {}
    for k, v in j.items():  # "-1" = past 24 h max, "0" = now, "1".."3" = forecast days
        if not isinstance(v, dict): continue
        d = {"date": v.get("DateStamp"), "time": v.get("TimeStamp")}
        for sc in ("R", "S", "G"):
            x = v.get(sc) or {}
            d[sc] = {"n": int(x.get("Scale") or 0) if str(x.get("Scale") or "").isdigit() else None, "txt": x.get("Text")}
            if sc == "R":
                d["pMinor"] = x.get("MinorProb"); d["pMajor"] = x.get("MajorProb")
            if sc == "S":
                d["pS1"] = x.get("Prob")
        out[k] = d
    return out


LATB = {"HNH": (60, 90), "MNH": (30, 60), "EQN": (0, 30), "EQS": (-30, 0), "MSH": (-60, -30), "HSH": (-90, -60)}


def parse_area(txt):
    """An ICAO advisory area line: 'HNH MNH W180 - E180 ABV FL340', 'DAYLIGHT SIDE', 'NOT AVBL', 'NO SWX EXP' ..."""
    t = re.sub(r"\s+", " ", (txt or "").strip().upper())
    a = {"txt": t}
    if not t or "NO SWX EXP" in t or "NOT AVBL" in t:
        a["none"] = True; return a
    if "DAYLIGHT SIDE" in t: a["day"] = True
    a["bands"] = [b for b in LATB if re.search(r"\b" + b + r"\b", t)]
    lon = re.findall(r"\b([EW])(\d{3}(?:\.\d+)?)\b", t)
    if len(lon) >= 2:
        f = lambda h, v: (-1 if h == "W" else 1) * float(v)
        a["lon"] = [f(*lon[0]), f(*lon[1])]
    m = re.search(r"ABV FL\s*(\d{3})", t)
    if m: a["flLo"] = int(m.group(1))
    m = re.search(r"FL\s*(\d{3})\s*-\s*(?:FL\s*)?(\d{3})", t)
    if m: a["flLo"], a["flHi"] = int(m.group(1)), int(m.group(2))
    # explicit polygon N2000 W07000 - ...
    pts = re.findall(r"\b([NS])(\d{2})(\d{2})?\s+([EW])(\d{3})(\d{2})?\b", t)
    if len(pts) >= 3:
        a["poly"] = [[(1 if p[0] == "N" else -1) * (int(p[1]) + int(p[2] or 0) / 60), (1 if p[3] == "E" else -1) * (int(p[4]) + int(p[5] or 0) / 60)] for p in pts]
    return a


def parse_adv(msg):
    t = msg.replace("\r", "")
    g = lambda k: (re.search(r"^\s*" + k + r":\s*(.*?)\s*$", t, re.M) or [None, None])[1]
    eff = g("SWX EFFECT") or ""
    o = {"id": (g("ADVISORY NR") or "").strip(), "ctr": (g("SWXC") or "").strip(), "dtg": (g("DTG") or "").strip(),
         "eff": eff.strip(), "nxt": (g("NXT ADVISORY") or "").strip(), "rmk": (g("RMK") or "").strip()[:400]}
    m = re.match(r"(HF COM|GNSS|RADIATION|SATCOM)\s+(MOD|SEV)", eff.strip().upper())
    o["kind"], o["sev"] = (m.group(1), m.group(2)) if m else (eff.strip().upper()[:20], "")
    # observed + forecast blocks: "OBS SWX: 08/1200Z HNH HSH E180 - W180" ; "FCST SWX +6 HR: 08/1800Z ..."
    o["at"] = []
    for lab, rest in re.findall(r"^\s*(OBS SWX|FCST SWX(?: \+\s*\d+\s*HR)?):\s*(.*?)\s*$", t, re.M):
        m2 = re.match(r"(\d{2})/(\d{4})Z\s*(.*)", rest)
        a = parse_area(m2.group(3) if m2 else rest)
        a["lab"] = lab
        if m2:
            a["dz"] = m2.group(1) + "/" + m2.group(2) + "Z"
        o["at"].append(a)
    o["raw"] = t.strip()[:1500]
    return o


def advisories():
    j = jget(f"{S}/json/icao-space-weather-advisories.json")
    rows = j if isinstance(j, list) else j.get("advisories") or j.get("data") or []
    out = []
    for r in rows[:60]:
        msg = r if isinstance(r, str) else (r.get("message") or r.get("text") or r.get("advisory") or next((v for v in r.values() if isinstance(v, str) and "SWX" in v.upper()), "")) if isinstance(r, dict) else ""
        if not isinstance(msg, str) or "SWX" not in msg.upper(): continue
        a = parse_adv(msg)
        a["issued"] = (r.get("issue_datetime") or r.get("issued") or r.get("issue_time")) if isinstance(r, dict) else None
        out.append(a)
    return {"n": len(rows), "keys": sorted(rows[0].keys()) if rows and isinstance(rows[0], dict) else None, "list": out}


def drap():
    t = get(f"{S}/text/drap_global_frequencies.txt").decode("utf-8", "replace")
    lines = t.splitlines()
    lons, lats, rows, hdr = None, [], [], []
    for ln in lines:
        s = ln.strip()
        if not s: continue
        if s.startswith("#"):
            hdr.append(s); continue
        if "|" in s:
            a, b = s.split("|", 1)
            try:
                lats.append(float(a)); rows.append([round(float(x), 1) for x in b.split()])
            except ValueError:
                pass
        elif lons is None and re.match(r"^-?\d", s):
            try: lons = [float(x) for x in s.split()]
            except ValueError: pass
    if not rows: raise ValueError("no D-RAP rows")
    return {"hdr": hdr[:12], "lons": lons, "lats": lats, "v": rows}


def kp():
    j = jget(f"{S}/products/noaa-planetary-k-index-forecast.json")
    if isinstance(j, list) and j and isinstance(j[0], list):
        h = j[0]; return [dict(zip(h, r)) for r in j[1:]][-40:]
    return j[-40:] if isinstance(j, list) else j


def ssn():
    j = jget(f"{S}/json/solar-cycle/observed-solar-cycle-indices.json")
    j = [r for r in j if r.get("ssn") is not None][-13:]
    return {"month": j[-1].get("time-tag"), "ssn": j[-1].get("ssn"), "ssn13": round(sum(r["ssn"] for r in j) / len(j), 1)}


def alerts():
    j = jget(f"{S}/products/alerts.json")
    out = []
    for r in j[:25]:
        m = r.get("message") or ""
        first = next((l.strip() for l in m.splitlines() if re.match(r"\s*(ALERT|WARNING|WATCH|SUMMARY|EXTENDED WARNING|CANCEL)", l)), "")
        out.append({"pid": r.get("product_id"), "t": r.get("issue_datetime"), "s": first[:160]})
    return out


def protons():
    j = jget(f"{S}/json/goes/primary/integral-protons-6-hour.json")
    p10 = [r for r in j if str(r.get("energy", "")).startswith(">=10 ")]
    p100 = [r for r in j if str(r.get("energy", "")).startswith(">=100 ")]
    return {"p10": p10[-1]["flux"] if p10 else None, "p100": p100[-1]["flux"] if p100 else None, "t": (p10 or [{}])[-1].get("time_tag")}


def main():
    os.makedirs(OUT, exist_ok=True)
    J = {"made": NOW.strftime("%Y-%m-%dT%H:%MZ")}
    part("scales", scales, J)
    part("adv", advisories, J)
    part("drap", drap, J)
    part("kp", kp, J)
    part("ssn", ssn, J)
    part("alerts", alerts, J)
    part("protons", protons, J)
    J["errs"] = ERRS
    with open(os.path.join(OUT, "swx.json"), "w") as f:
        json.dump(J, f, separators=(",", ":"))
    with open(os.path.join(OUT, "swx-raw.txt"), "w") as f:
        f.write("\n\n".join(RAW))
    print("swx.json", {k: (len(v) if hasattr(v, "__len__") else v) for k, v in J.items()}, ERRS)


if __name__ == "__main__":
    main()
