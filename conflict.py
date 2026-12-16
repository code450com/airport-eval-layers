#!/usr/bin/env python3
"""Conflict zones for Airport Eval (Steven 2026-12-16, mockups/conflict-mandates "as recommended": A1 C1 F1 M1 D1 P1 E1 WL1).

Writes out/conflict.json and out/countries.json:
  conflict.json = { made, chk, src, faa: {upd, seen, new, err}, easa: {rows, err},
                    z: [{k, lv, below, n, rule, ref, exp, url, by, easa, note, rings: [[[lat, lon], ...], ...]}] }
     lv: "p" prohibited for U.S. operators at all altitudes, "b" prohibited below FL `below`, "c" caution (FAA advisory or EASA bulletin)
  countries.json = { made, src, c: [[name, iso2, rings]] }  (Natural Earth 1:50m, simplified, for the overflight permit list)

The FAA rules below were read by hand from faa.gov (Prohibitions, Restrictions and Notices, updated 9 Dec 2026) and eCFR 14 CFR 91
subpart M on 16 Dec 2026 (CHK). Every run reads the FAA page again and lists any NOTAM or SFAR number that isn't in KNOWN, so the app
can say "the FAA list changed, check faa.gov" instead of silently going stale. EASA's own CSV export of its conflict zone list is read
each run (reference, area, valid until); its advice text isn't parsed, so EASA-only areas show as caution with a link.

Shapes: FIR outlines from the VATSpy data project (CC BY-SA 4.0, approximate), countries and land from Natural Earth (public domain).
"""
import csv, io, json, math, os, re, sys, time
import requests
from shapely.geometry import shape, Polygon, MultiPolygon, mapping, box
import warnings
from shapely.ops import unary_union, transform
warnings.filterwarnings("ignore", category=DeprecationWarning)

OUT = "out"
CHK = "2026-12-16"
UA = {"User-Agent": "Code450-AirportEval-layers/1.0 (github.com/code450com/airport-eval-layers)"}
FIR_URL = "https://raw.githubusercontent.com/vatsimnetwork/vatspy-data-project/master/Boundaries.geojson"
NE_C = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_110m_admin_0_countries.geojson"
NE_L = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_50m_land.geojson"
FAA = "https://www.faa.gov/air_traffic/publications/us_restrictions/"
EASA_CSV = "https://www.easa.europa.eu/en/domains/air-operations/czibs/export?_format=csv"
EASA = "https://www.easa.europa.eu/en/domains/air-operations/czibs"
errs = []
log = lambda *a: print(*a, file=sys.stderr, flush=True)

# shape kinds: ("fir", [ids]) whole FIRs; ("ctry", [names]) country land + 12 NM; ("water", [fir ids], clip) FIR water only;
# ("band", [fir ids], [ukraine fir ids], nm) the part of the FIRs within nm of the other FIRs
PAC = Polygon([(-135, 33), (-110, 33), (-94, 18), (-91.5, 15.5), (-88.5, 14.2), (-85.5, 12.5), (-84, 10), (-80, 8.6), (-77.5, 7.5), (-76.5, 4), (-79, -10), (-135, -30)])
GULF = box(47, 22, 61.8, 31)
FAA_Z = [
    # k, name, lv, below, shape, rule, ref, expires, note
    ("UA", "Ukraine", "p", None, ("fir", ["UKLV", "UKBV", "UKDV", "UKOV", "UKFV"]), "All altitudes", "KICZ A0004/22", "", ""),
    ("RU", "Russia", "p", None, ("band", ["UUWV", "UWWW", "URRV"], ["UKDV", "UKFV", "UKBV"], 160), "All altitudes within 160 NM of Ukraine's Dnipro, Simferopol and Kyiv FIRs", "KICZ A0005/22", "", "Moscow, Samara and Rostov FIRs"),
    ("BY", "Belarus", "p", None, ("fir", ["UMMV"]), "Minsk FIR", "KICZ A0003/22", "", ""),
    ("IR", "Iran", "p", None, ("fir", ["OIIX"]), "Tehran FIR, any altitude", "SFAR 117 (14 CFR 91.1617)", "2027-10-31", ""),
    ("IQ", "Iraq", "b", 320, ("fir", ["ORBB"]), "Baghdad FIR below FL320", "SFAR 77 (14 CFR 91.1605)", "2027-10-26", ""),
    ("AF", "Afghanistan", "b", 320, ("fir", ["OAKX"]), "Kabul FIR below FL320 (P500-G500 open at FL300 and above)", "SFAR 119 (14 CFR 91.1619)", "2028-07-25", ""),
    ("SY", "Syria", "p", None, ("fir", ["OSTT"]), "Damascus FIR", "SFAR 114", "", ""),
    ("YE", "Yemen", "p", None, ("fir", ["OYSC"]), "Sanaa FIR", "SFAR 115", "", ""),
    ("KP", "North Korea", "p", None, ("fir", ["ZKKP"]), "Pyongyang FIR", "SFAR 79", "", ""),
    ("LY", "Libya", "p", None, ("ctry", ["Libya"]), "Libya's territory and airspace", "SFAR 112", "", ""),
    ("SO", "Somalia", "p", None, ("ctry", ["Somalia", "Somaliland"]), "Somalia's territory and airspace", "SFAR 107", "", "FAA page summary; read SFAR 107 for any altitude limits"),
    ("HT", "Haiti", "p", None, ("ctry", ["Haiti"]), "Haiti's territory and airspace", "KICZ A0046/26", "", ""),
    ("SA", "Saudi Arabia", "c", None, ("fir", ["OEJD"]), "Advisory: Jeddah FIR", "KICZ A0057/26", "", ""),
    ("PG", "Persian Gulf", "c", None, ("water", ["OBBB", "OKAC", "OTDF", "OMAE", "OOMM", "OIIX", "OEJD"], GULF), "Advisory: overwater Persian Gulf and Gulf of Oman", "KICZ A0016/20", "", ""),
    ("ML", "Mali", "c", None, ("ctry", ["Mali"]), "Advisory", "KICZ A0023/26", "", ""),
    ("MX", "Mexico", "c", None, ("water", ["MMFR"], PAC), "Advisory: overwater Pacific and Gulf of California", "KICZ A0053/26", "", "Mazatlan Oceanic FIR also has advisory KICZ A0047/26"),
    ("CA2", "Central America", "c", None, ("water", ["MHCC"], PAC), "Advisory: overwater Pacific", "KICZ A0054/26", "", ""),
    ("PA", "Panama", "c", None, ("water", ["MPZL"], PAC), "Advisory: overwater Pacific", "KICZ A0048/26", "", ""),
    ("CO", "Colombia", "c", None, ("water", ["SKED"], PAC), "Advisory: overwater Pacific", "KICZ A0050/26", "", ""),
    ("EC", "Ecuador", "c", None, ("water", ["SEFG"], None), "Advisory: overwater Guayaquil FIR", "KICZ A0051/26", "", ""),
]
# every NOTAM / SFAR number on the FAA page on CHK (the prohibitions and advisories above, plus pointers and notices that aren't areas)
KNOWN = {"A0004/22", "A0005/22", "A0003/22", "A0011/24", "A0013/24", "A0007/25", "A0012/23", "A0009/18", "A0022/24", "A0003/24", "A0005/25", "A0020/22",
         "A0046/26", "A0057/26", "A0016/20", "A0023/26", "A0053/26", "A0047/26", "A0054/26", "A0048/26", "A0050/26", "A0051/26", "A0052/26",
         "SFAR 77", "SFAR 79", "SFAR 107", "SFAR 112", "SFAR 114", "SFAR 115", "SFAR 117", "SFAR 119"}
# EASA areas named by country when the CSV has no FIR code
EASA_C = {"iran": ["OIIX"], "iraq": ["ORBB"], "lebanon": ["OLBB"], "jordan": ["OJAC"], "israel": ["LLLL"], "saudi": ["OEJD"], "syria": ["OSTT"],
          "yemen": ["OYSC"], "libya": ["HLLL"], "sudan": ["HSSS"], "mali": ["GOOO"], "afghanistan": ["OAKX"], "pakistan": ["OPKR", "OPLR"],
          "ukraine": ["UKLV", "UKBV", "UKDV", "UKOV", "UKFV"], "russia": ["UUWV", "UWWW", "URRV"], "somalia": ["HCSM"], "belarus": ["UMMV"],
          "niger": ["DRRR"], "congo": ["FZZA"], "myanmar": ["VYYF"], "ethiopia": ["HAAA"], "bahrain": ["OBBB"], "kuwait": ["OKAC"], "qatar": ["OTDF"],
          "emirates": ["OMAE"], "oman": ["OOMM"], "persian gulf": ["OBBB", "OKAC", "OTDF", "OMAE", "OOMM"]}


def get(url, **kw):
    r = requests.get(url, headers={**UA, **kw.pop("headers", {})}, timeout=kw.pop("timeout", 120), **kw)
    r.raise_for_status()
    return r


K = 60 * math.cos(math.radians(48))
to_nm = lambda x, y, z=None: ((x - 35) * K, (y - 48) * 60)
from_nm = lambda x, y, z=None: (x / K + 35, y / 60 + 48)


def rings(g, tol=0.04, nd=2):
    g = g.simplify(tol, preserve_topology=True)
    P = [g] if isinstance(g, Polygon) else list(getattr(g, "geoms", []))
    out = []
    for p in P:
        if not isinstance(p, Polygon) or p.area < 0.004:
            continue
        out.append([[round(y, nd), round(x, nd)] for x, y in p.exterior.coords])
    return out


def faa_page():
    try:
        h = get(FAA, headers={"Accept": "text/html"}).text
        t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h))
        m = re.search(r"(?:Last updated|Page last updated)[^A-Za-z0-9]{0,8}(?:[A-Za-z]+day,\s*)?([A-Z][a-z]+ \d{1,2}, \d{4})", t)
        seen = sorted(set(re.findall(r"\bA\d{4}/\d{2}\b", t)) | {f"SFAR {n}" for n in re.findall(r"SFAR\s*(?:No\.?\s*)?(\d{2,3})", t)})
        new = [x for x in seen if x not in KNOWN]
        log("FAA page:", m[1] if m else "no date", len(seen), "ids, new:", new)
        return {"upd": m[1] if m else "", "seen": seen, "new": new}
    except Exception as e:
        errs.append(f"FAA page: {e}")
        return {"err": str(e)[:200]}


def easa_rows(firs):
    try:
        t = get(EASA_CSV, headers={"Accept": "text/csv,*/*"}).content.decode("utf-8-sig", "replace")
        R = list(csv.reader(io.StringIO(t)))
        if not R:
            raise RuntimeError("empty CSV")
        hdr = [h.strip().lower() for h in R[0]]
        log("EASA CSV header:", R[0], "rows", len(R) - 1)
        for r in R[1:3]:
            log("EASA CSV row:", r)
        col = lambda *ks: next((i for i, h in enumerate(hdr) if any(k in h for k in ks)), None)
        iref, iun, ist, iar = col("reference", "number", "czib"), col("valid until", "valid", "expir"), col("status"), col("affected", "airspace", "area", "title")
        out = []
        for r in R[1:]:
            if not any(c.strip() for c in r):
                continue
            g = lambda i: r[i].strip() if i is not None and i < len(r) else ""
            row = " ".join(r)
            st = g(ist).lower()
            if st and not re.search(r"activ|valid|in force|current", st):
                continue
            ref = g(iref) or (re.search(r"CZIB[- ]?\d{4}-\d{2}\S*|\b20\d{2}-\d{2}\s*R?\d*", row) or [""])[0]
            area = g(iar) or row[:120]
            fl = sorted({c for c in re.findall(r"\b[A-Z]{4}\b", row) if c in firs})
            if not fl:
                low = row.lower()
                for k, v in EASA_C.items():
                    if k in low:
                        fl += [x for x in v if x not in fl]
            out.append({"ref": ref[:40], "area": re.sub(r"\s+", " ", area)[:140], "until": g(iun)[:20], "firs": fl})
        log("EASA rows:", len(out), [(x["ref"], x["firs"]) for x in out][:20])
        return {"rows": out}
    except Exception as e:
        errs.append(f"EASA CSV: {e}")
        return {"rows": [], "err": str(e)[:200]}


PAGES = "https://code450com.github.io/airport-eval-layers"


def reuse():
    """The hourly job republishes gh-pages from scratch: copy the last files when they're under 6 hours old (FAA and EASA change rarely)."""
    try:
        J = get(f"{PAGES}/conflict.json", timeout=30).json()
        t = time.mktime(time.strptime(J["made"], "%Y-%m-%dT%H:%MZ")) - time.timezone
        if time.time() - t > 6 * 3600 or J.get("errs") or J.get("chk") != CHK or os.environ.get("CZ_FORCE"):
            return False
        c = get(f"{PAGES}/countries.json", timeout=30).content
        json.dump(J, open(f"{OUT}/conflict.json", "w"), separators=(",", ":"))
        open(f"{OUT}/countries.json", "wb").write(c)
        log("conflict: reused", J["made"])
        return True
    except Exception as e:
        log("conflict: no reuse:", e)
        return False


def main():
    os.makedirs(OUT, exist_ok=True)
    if reuse():
        return
    F = {}
    for f in get(FIR_URL).json()["features"]:
        try:
            g = shape(f["geometry"]).buffer(0)
            i = f["properties"]["id"]
            F[i] = unary_union([F[i], g]) if i in F else g
        except Exception:
            pass
    C = get(NE_C).json()["features"]
    land = unary_union([shape(f["geometry"]).buffer(0) for f in get(NE_L).json()["features"]])
    cty = {}
    for f in C:
        p = f["properties"]
        cty[p.get("NAME") or p.get("ADMIN")] = (shape(f["geometry"]).buffer(0), p.get("ISO_A2_EH") or p.get("ISO_A2") or "")
    log("FIRs", len(F), "countries", len(cty))

    def geom(sp):
        k = sp[0]
        if k == "fir":
            return unary_union([F[i] for i in sp[1] if i in F])
        if k == "ctry":
            return unary_union([cty[n][0] for n in sp[1] if n in cty]).buffer(0.2)  # land + about 12 NM
        if k == "water":
            g = unary_union([F[i] for i in sp[1] if i in F]).difference(land)
            return g.intersection(sp[2]) if sp[2] is not None else g
        if k == "band":
            a = transform(to_nm, unary_union([F[i] for i in sp[1] if i in F]))
            u = transform(to_nm, unary_union([F[i] for i in sp[2] if i in F])).buffer(sp[3])
            return transform(from_nm, a.intersection(u))
        return None

    fa = faa_page()
    ea = easa_rows(set(F))
    Z, used = [], set()
    for k, n, lv, below, sp, rule, ref, exp, note in FAA_Z:
        g = geom(sp)
        if g is None or g.is_empty:
            errs.append(f"no shape for {k}")
            continue
        fl = sp[1] if sp[0] in ("fir", "band", "water") else []
        used.update(fl if sp[0] != "water" else [])
        ez = [r for r in ea["rows"] if set(r["firs"]) & set(fl)] if sp[0] in ("fir", "band") else [r for r in ea["rows"] if n.lower() in r["area"].lower()]
        Z.append({"k": k, "n": n, "lv": lv, "below": below, "rule": rule, "ref": ref, "exp": exp, "note": note, "by": "faa", "url": FAA,
                  "easa": [{"ref": r["ref"], "until": r["until"]} for r in ez][:2], "rings": rings(g)})
    # EASA-only areas: caution with a link (its advice isn't parsed)
    for r in ea["rows"]:
        fl = [f for f in r["firs"] if f not in used and f in F]
        if not fl:
            continue
        used.update(fl)
        Z.append({"k": "E" + "".join(fl)[:12], "n": r["area"][:60], "lv": "c", "below": None, "rule": "EASA conflict zone bulletin: read its advice", "ref": r["ref"],
                  "exp": r["until"], "note": "", "by": "easa", "url": EASA, "easa": [{"ref": r["ref"], "until": r["until"]}], "rings": rings(unary_union([F[f] for f in fl]))})
    J = {"made": time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime()), "chk": CHK, "faa": fa, "easa": ea,
         "src": "FAA Prohibitions, Restrictions and Notices + eCFR 14 CFR 91 subpart M (read by hand " + CHK + "); EASA conflict zone list (CSV); FIR outlines VATSpy (CC BY-SA 4.0, approximate); land Natural Earth",
         "z": Z, "errs": errs}
    json.dump(J, open(f"{OUT}/conflict.json", "w"), separators=(",", ":"))
    CC = [[n, iso, rings(g, 0.08, 1)] for n, (g, iso) in sorted(cty.items())]
    json.dump({"made": J["made"], "src": "Natural Earth 1:110m countries (public domain), simplified", "c": [c for c in CC if c[2]]}, open(f"{OUT}/countries.json", "w"), separators=(",", ":"))
    log("zones", len(Z), "conflict.json", os.path.getsize(f"{OUT}/conflict.json"), "countries.json", os.path.getsize(f"{OUT}/countries.json"), "errs", errs)


if __name__ == "__main__":
    main()
