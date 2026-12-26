#!/usr/bin/env python3
"""Detailed street map for the 3D views (Steven 2026-12-26 picked option 4 and made it the standard 3D map).

Reads Overture Maps (public S3, no key) and writes small vector files the page draws itself, so the map stays
crisp at any zoom. Three levels of detail, picked by the page from how wide the view is:

  d/<LID>.json   airport detail: building outlines, every road down to parking aisles and service roads,
                 rail, water, grass, parks, land use, road and place names. Box = runway ends + 1.5 NM.
                 Buildings: 300 m2 and up across the box, every building on and next to the field.
                 U.S. airports with a runway of 5,000 ft or more, and world airports of 7,000 ft or more.
  a/<lat>_<lon>.json  area cells, 1 degree: motorway to secondary roads, rail, water, parks, forests, towns.
                 North America and the Caribbean (lat 7 to 72, lon -170 to -50).
  r/<lat>_<lon>.json  enroute cells, 4 degrees: motorways, trunk and primary roads, larger water, cities.
                 Same area as the 1 degree cells.

meta.json lists the release and every file written. Overture publishes about once a month, so the daily
workflow (streets.yml) skips the build when the release has not changed.

File format (all coordinates are integers: (lon - o[0]) * q, (lat - o[1]) * q, each point after the first as a
difference from the one before):
  {"v":1, "o":[lon0, lat0], "q":q, "n":[names], "L":{cls:[[nameIdx or -1, x, y, dx, dy, ...]]},
   "P":{cls:[[x, y, dx, dy, ...]]}, "B":[[height m or 0, x, y, dx, dy, ...]], "T":[[nameIdx, x, y, kind, rank]]}
Line classes: m motorway, t trunk, p primary, s secondary, e tertiary, r residential/unclassified/living street,
  v service, a parking aisle/driveway, k track, u unknown road, f footway/path/pedestrian, R rail, S subway/light rail.
Area classes: W water, G grass/park/golf/cemetery/sport, F forest, C commercial/retail, I industrial,
  H residential, E school/hospital/religious, X aerodrome, Z construction/quarry/brownfield.
Point label kinds: c city, t town, v village/suburb, w water, g park.

Env: OVERTURE_RELEASE (default newest), STREETS_OUT (default out_streets), STREETS_ONLY=ATL,KTEB (airport detail
only for these), STREETS_LEVELS=d,a,r (default all), STREETS_CELLS=33_-85 (area cells only for these), STREETS_FORCE=1.
Data: Overture Maps Foundation, CDLA-Permissive-2.0 / ODbL (OpenStreetMap contributors).
"""
import json, math, os, sys, time, urllib.request, concurrent.futures as cf, collections, threading
import numpy as np
import pyarrow as pa
import pyarrow.fs as pafs
import pyarrow.parquet as pq
import shapely

BUCKET = "overturemaps-us-west-2"
OUT = os.environ.get("STREETS_OUT", "out_streets")
SRC = "https://raw.githubusercontent.com/code450com/airport-eval/main/"
NA = (-170.0, 7.0, -50.0, 72.0)  # area and enroute cells cover this box (w, s, e, n)
LEVELS = set((os.environ.get("STREETS_LEVELS") or "d,a,r").split(","))
US_MIN = int(os.environ.get("STREETS_US_MIN", "5000"))        # longest runway, ft, for U.S. airport detail files
WORLD_MIN = int(os.environ.get("STREETS_WORLD_MIN", "7000"))  # same, world airports
MARGIN = 1.5    # NM around the runway ends for airport detail
BIG_M2 = 300    # buildings at least this big everywhere in the airport box (hangars, terminals, warehouses, blocks)
SMALL_M2 = 30   # smaller buildings only on and next to the field (runway ends + 0.5 NM)

ROAD = {"motorway": "m", "trunk": "t", "primary": "p", "secondary": "s", "tertiary": "e", "residential": "r", "unclassified": "r",
        "living_street": "r", "service": "v", "track": "k", "unknown": "u", "footway": "f", "path": "f", "pedestrian": "f", "steps": "f",
        "cycleway": "f", "bridleway": "f", "sidewalk": "f", "crosswalk": "f"}
SERV = {"parking_aisle": "a", "driveway": "a", "alley": "v"}
RAIL = {"standard_gauge": "R", "narrow_gauge": "R", "unknown": "R", "subway": "S", "light_rail": "S", "tram": "S", "monorail": "S", "funicular": "S"}
LU = {"grass": "G", "park": "G", "dog_park": "G", "golf_course": "G", "fairway": "G", "green": "G", "tee": "G", "rough": "G", "driving_range": "G",
      "cemetery": "G", "grave_yard": "G", "pitch": "G", "recreation_ground": "G", "playground": "G", "garden": "G", "village_green": "G",
      "meadow": "G", "nature_reserve": "G", "zoo": "G", "camp_site": "G", "track": "G", "stadium": "G",
      "forest": "F", "wood": "F", "commercial": "C", "retail": "C", "industrial": "I", "works": "I", "port": "I", "military": "I",
      "residential": "H", "school": "E", "university": "E", "college": "E", "hospital": "E", "clinic": "E", "religious": "E",
      "aerodrome": "X", "airfield": "X", "construction": "Z", "quarry": "Z", "brownfield": "Z", "landfill": "Z", "greenfield": "Z", "railway": "I"}
# per level: (q, simplify tolerance in degrees, road classes kept, area classes kept, min area deg^2 for polygons, water min)
LV = {
    "d": (5e4, 0.000015, set("mtpservakuf") | {"R", "S"}, set("WGFCIHEXZ"), 0.0, 0.0),
    "a": (1e4, 0.00025, set("mtps") | {"R"}, set("WGF"), 3e-5, 5e-6),
    "r": (2e3, 0.0016, set("mt"), set("W"), 0.0, 3e-4),
}
NAMED = set("mtpser")  # road classes whose names are kept


def load_js(url):
    for att in range(6):
        try:
            s = urllib.request.urlopen(url, timeout=120).read().decode("utf-8")
            break
        except Exception as e:
            print("retry", url, e); time.sleep(15 * (att + 1))
    else:
        raise SystemExit("could not read " + url)
    return json.loads(s[s.index("=") + 1:].rstrip().rstrip(";"))


def airports():
    """{key: (w, s, e, n)}: runway ends plus 2.5 NM."""
    D = load_js(SRC + "data.js")["apts"]
    try:
        W = load_js(SRC + "world.js")["apts"]
    except Exception as e:
        print("world.js", e); W = {}
    pts = {}
    for lid, a in D.items():
        if max([r[1] or 0 for r in a.get("r", [])] or [0]) < US_MIN:
            continue
        e = [(x[1], x[2]) for r in a["r"] for x in (r[14] if len(r) > 14 and r[14] else []) if isinstance(x, list) and len(x) > 2 and x[1] is not None and x[2] is not None]
        if e:
            pts[lid] = e
    for icao, a in W.items():
        if icao in D or icao in pts:
            continue
        if max([float(r[1] or 0) for r in a.get("r", [])] or [0]) < WORLD_MIN:
            continue
        e = [(x[1], x[2]) for r in a["r"] for x in r[5:7] if isinstance(x, list) and len(x) > 2 and x[1] is not None and x[2] is not None]
        if not e and a.get("la") is not None:
            e = [(float(a["la"]), float(a["lo"]))]
        if e:
            pts[icao] = e
    B = {}
    for k, e in pts.items():
        la = [p[0] for p in e]; lo = [p[1] for p in e]; ck = max(0.15, math.cos(math.radians(sum(la) / len(la))))
        box = lambda nm: (round(min(lo) - nm / 60 / ck, 5), round(min(la) - nm / 60, 5), round(max(lo) + nm / 60 / ck, 5), round(max(la) + nm / 60, 5))
        B[k] = (box(MARGIN), box(0.5))
    only = os.environ.get("STREETS_ONLY")
    if only:
        want = set(only.split(","))
        B = {k: v for k, v in B.items() if k in want}
    return B


def cells(step):
    w, s, e, n = NA
    only = os.environ.get("STREETS_CELLS")
    out = {}
    for la in range(int(math.floor(s / step) * step), int(n), step):
        for lo in range(int(math.floor(w / step) * step), int(e), step):
            out[f"{la}_{lo}"] = (lo, la, lo + step, la + step)
    if only:
        want = set(only.split(","))
        out = {k: v for k, v in out.items() if k in want or any(k == f"{(int(x.split('_')[0]) // step) * step}_{(int(x.split('_')[1]) // step) * step}" for x in want)}
    return out


class Tile:
    def __init__(self, key, box, lv, inner=None):
        self.key, self.box, self.lv, self.inner = key, box, lv, inner
        self.q, self.tol, self.rc, self.ac, self.amin, self.wmin = LV[lv]
        self.o = (box[0], box[1])
        self.names, self.ni = [], {}
        self.L, self.P, self.B, self.T = collections.defaultdict(list), collections.defaultdict(list), [], []
        self.Lg = collections.defaultdict(list)  # (class, name) -> line coordinate arrays, joined end to end when written
        self.lock = threading.Lock()

    def nid(self, s):
        if not s:
            return -1
        s = s.strip()[:48]
        if s not in self.ni:
            self.ni[s] = len(self.names); self.names.append(s)
        return self.ni[s]

    def enc(self, xy):
        q = self.q
        a = np.round((xy - np.array(self.o)) * q).astype(np.int64)
        if len(a) > 1:
            d = np.diff(a, axis=0)
            keep = np.r_[True, np.any(d != 0, axis=1)]
            a = a[keep]
        if len(a) < 2:
            return None
        d = np.vstack([a[:1], np.diff(a, axis=0)])
        return d.ravel().tolist()


def rg_index(th, ty, s3):
    p = f"{BUCKET}/release/{REL}/theme={th}/type={ty}/"
    files = sorted(i.path for i in s3.get_file_info(pafs.FileSelector(p)) if i.path.endswith(".parquet"))

    def one(f):
        for att in range(4):
            try:
                m = pq.ParquetFile(f, filesystem=s3).metadata
                break
            except Exception as e:
                print("meta retry", f, e); time.sleep(5 * (att + 1))
        else:
            return []
        names = [m.schema.column(i).path for i in range(m.num_columns)]
        ix = [names.index("bbox." + k) for k in ("xmin", "ymin", "xmax", "ymax")]
        R = []
        for r in range(m.num_row_groups):
            g = m.row_group(r)
            st = [g.column(i).statistics for i in ix]
            if any(s is None or not s.has_min_max for s in st):
                R.append((f, r, -180, -90, 180, 90)); continue
            R.append((f, r, st[0].min, st[1].min, st[2].max, st[3].max))
        return R
    with cf.ThreadPoolExecutor(16) as ex:
        out = [x for L in ex.map(one, files) for x in L]
    print(f"{th}/{ty}: {len(files)} files, {len(out)} row groups")
    return out


def hits(rgs, tiles):
    """{(file, rg): [tiles]} for row groups whose box touches a tile box."""
    if not tiles:
        return {}
    TB = np.array([t.box for t in tiles])
    H = {}
    for f, r, x0, y0, x1, y1 in rgs:
        m = (TB[:, 0] < x1) & (TB[:, 2] > x0) & (TB[:, 1] < y1) & (TB[:, 3] > y0)
        if m.any():
            H[(f, r)] = [tiles[i] for i in np.nonzero(m)[0]]
    return H


def read_rg(s3, f, r, cols):
    for att in range(5):
        try:
            return pq.ParquetFile(f, filesystem=s3).read_row_group(r, columns=cols)
        except Exception as e:
            print("read retry", f.rsplit("/", 1)[-1][:16], r, e); time.sleep(5 * (att + 1))
    print("SKIP row group", f, r)
    return None


def col(T, name):
    return T.column(name).to_pylist() if name in T.column_names else [None] * T.num_rows


def primary_names(T):
    if "names" not in T.column_names:
        return [None] * T.num_rows
    return [n.get("primary") if n else None for n in T.column("names").to_pylist()]


def bbox_arrays(T):
    b = T.column("bbox").combine_chunks()
    return [np.asarray(b.field(k).to_numpy(zero_copy_only=False)) for k in ("xmin", "ymin", "xmax", "ymax")]


def lines_out(t, geoms, cls, nm):
    """clip, simplify and encode lines into tile t."""
    g = shapely.clip_by_rect(geoms, *t.box)
    g = shapely.simplify(g, t.tol, preserve_topology=False)
    for gi, c, n in zip(g, cls, nm):
        if gi is None or gi.is_empty:
            continue
        key = (c, (n or "").strip()[:48] if (c in NAMED or c == "W") else "")
        for p in shapely.get_parts(gi):
            if p.geom_type == "LineString" and len(p.coords) > 1:
                a = np.asarray(p.coords)[:, :2]
                with t.lock:
                    t.Lg[key].append(a)


def polys_out(t, geoms, cls, nm, heights=None, labels=None):
    g = shapely.clip_by_rect(geoms, *t.box)
    g = shapely.simplify(g, t.tol * (1.6 if heights is not None else 1.5 if t.lv == "a" else 1), preserve_topology=True)
    for i, gi in enumerate(g):
        if gi is None or gi.is_empty:
            continue
        c = cls[i]
        for p in shapely.get_parts(gi):
            if p.geom_type != "Polygon" or p.is_empty:
                continue
            ar = p.area
            if c == "W" and ar < t.wmin:
                continue
            if c != "W" and c != "B" and ar < t.amin:
                continue
            if c == "B" and ar < 2e-9:  # sheds under about 20 m2
                continue
            e = t.enc(np.asarray(p.exterior.coords)[:-1, :2])
            if not e or len(e) < 6:
                continue
            with t.lock:
                if c == "B":
                    t.B.append([int(round(heights[i] or 0))] + e)
                else:
                    t.P[c].append(e)
                    # holes (islands, courtyards) drawn as land again for water and big areas
                    if c == "W":
                        for h in p.interiors:
                            if shapely.Polygon(h).area < max(t.wmin, t.amin):
                                continue
                            eh = t.enc(np.asarray(h.coords)[:-1, :2])
                            if eh and len(eh) >= 6:
                                t.P["w"].append(eh)
            n = nm[i] if nm else None
            if labels and n and c in labels and ar > labels[c]:
                pt = p.representative_point()
                with t.lock:
                    t.T.append([t.nid(n), int(round((pt.x - t.o[0]) * t.q)), int(round((pt.y - t.o[1]) * t.q)), "w" if c == "W" else "g", round(math.log10(ar * 1e8 + 1), 1)])


def do_segments(T, tiles):
    sub, cl, nm = col(T, "subtype"), col(T, "class"), primary_names(T)
    sc = col(T, "subclass") if "subclass" in T.column_names else [None] * T.num_rows
    code = []
    for s, c, k in zip(sub, cl, sc):
        if s == "road":
            x = ROAD.get(c or "unknown")
            if x == "v" and k in SERV:
                x = SERV[k]
        elif s == "rail":
            x = RAIL.get(c or "unknown", "R")
        else:
            x = None
        code.append(x)
    code = np.array([x or "" for x in code])
    x0, y0, x1, y1 = bbox_arrays(T)
    G = None
    for t in tiles:
        m = (x0 < t.box[2]) & (x1 > t.box[0]) & (y0 < t.box[3]) & (y1 > t.box[1]) & np.isin(code, list(t.rc))
        if not m.any():
            continue
        if G is None:
            G = shapely.from_wkb(np.array(T.column("geometry").to_pylist(), dtype=object))
        idx = np.nonzero(m)[0]
        lines_out(t, G[idx], code[idx].tolist(), [nm[i] for i in idx])


def do_areas(T, tiles, kind):
    sub, cl, nm = col(T, "subtype"), col(T, "class"), primary_names(T)
    if kind == "water":
        code = np.array(["W" if (s not in ("human_made",) and c not in ("swimming_pool", "fountain")) else "" for s, c in zip(sub, cl)])
    elif kind == "land_cover":
        code = np.array(["F" if s == "forest" else "" for s in sub])
    else:
        code = np.array([LU.get(c or "", LU.get(s or "", "")) for s, c in zip(sub, cl)])
    x0, y0, x1, y1 = bbox_arrays(T)
    G = None
    for t in tiles:
        m = (x0 < t.box[2]) & (x1 > t.box[0]) & (y0 < t.box[3]) & (y1 > t.box[1]) & np.isin(code, list(t.ac))
        if kind == "land_cover" and t.lv == "d":
            m &= False  # airport detail uses land use (grass, parks) only; land cover is too coarse there
        if not m.any():
            continue
        if G is None:
            G = shapely.from_wkb(np.array(T.column("geometry").to_pylist(), dtype=object))
        idx = np.nonzero(m)[0]
        gi = G[idx]
        poly = np.array([g is not None and g.geom_type in ("Polygon", "MultiPolygon") for g in gi])
        if poly.any():
            ii = idx[poly]
            polys_out(t, G[ii], code[ii].tolist(), [nm[i] for i in ii], labels={"W": t.wmin * 20 + (2e-6 if t.lv == "d" else 1e-4), "G": 4e-6 if t.lv == "d" else 1e9})
        if kind == "water" and (~poly).any():
            ii = idx[~poly]
            ln = np.array([G[i] is not None and G[i].geom_type in ("LineString", "MultiLineString") for i in ii])
            ii = ii[ln]
            # streams only at airport detail; rivers and canals at area level; none for enroute
            keep = [i for i in ii if t.lv == "d" or (t.lv == "a" and cl[i] in ("river", "canal"))]
            if keep:
                lines_out(t, G[keep], ["W"] * len(keep), [nm[i] for i in keep])


def do_buildings(T, tiles):
    x0, y0, x1, y1 = bbox_arrays(T)
    hgt = col(T, "height"); fl = col(T, "num_floors")
    G = None
    for t in tiles:
        m = (x0 < t.box[2]) & (x1 > t.box[0]) & (y0 < t.box[3]) & (y1 > t.box[1])
        if not m.any():
            continue
        if G is None:
            G = shapely.from_wkb(np.array(T.column("geometry").to_pylist(), dtype=object))
        idx = np.nonzero(m)[0]
        ar = shapely.area(G[idx]) * (111320.0 ** 2) * math.cos(math.radians((t.box[1] + t.box[3]) / 2))
        cx, cy = (x0[idx] + x1[idx]) / 2, (y0[idx] + y1[idx]) / 2
        ib = t.inner
        near = (cx > ib[0]) & (cx < ib[2]) & (cy > ib[1]) & (cy < ib[3])
        idx = idx[(ar >= BIG_M2) | (near & (ar >= SMALL_M2))]
        if not len(idx):
            continue
        hh = [hgt[i] if hgt[i] else (fl[i] * 3.2 if fl[i] else 0) for i in idx]
        polys_out(t, G[idx], ["B"] * len(idx), None, heights=hh)


def load_places(s3):
    """towns and cities from divisions (localities, neighbourhoods) as arrays, read once."""
    p = f"{BUCKET}/release/{REL}/theme=divisions/type=division/"
    files = sorted(i.path for i in s3.get_file_info(pafs.FileSelector(p)) if i.path.endswith(".parquet"))
    X, Y, P, S, N = [], [], [], [], []
    for f in files:
        T = pq.ParquetFile(f, filesystem=s3).read(columns=["subtype", "names", "population", "bbox"])
        sub = col(T, "subtype"); pop = col(T, "population"); nm = primary_names(T); x0, y0, _, _ = bbox_arrays(T)
        for i, s_ in enumerate(sub):
            if s_ in ("locality", "neighborhood", "macrohood") and nm[i]:
                X.append(x0[i]); Y.append(y0[i]); P.append(pop[i] or 0); S.append(s_); N.append(nm[i])
    print(len(N), "places")
    return np.array(X), np.array(Y), np.array(P), S, N


def do_places(PL, tiles):
    X, Y, P, S, N = PL
    for t in tiles:
        m = (X >= t.box[0]) & (X < t.box[2]) & (Y >= t.box[1]) & (Y < t.box[3])
        for i in np.nonzero(m)[0]:
            pp = P[i]; s_ = S[i]
            if t.lv == "r" and pp < 25000:
                continue
            if t.lv == "a" and (s_ != "locality" or pp < 1500):
                continue
            kind = "c" if pp >= 100000 else "t" if pp >= 8000 else "v"
            t.T.append([t.nid(N[i]), int(round((X[i] - t.o[0]) * t.q)), int(round((Y[i] - t.o[1]) * t.q)), kind, round(math.log10(pp + 1), 1)])


def join_lines(t):
    """Overture splits roads at every junction: join pieces of one class and name end to end, then simplify once more."""
    for (c, n), L in t.Lg.items():
        if len(L) > 1:
            g = shapely.line_merge(shapely.multilinestrings([shapely.linestrings(a) for a in L]))
            parts = [np.asarray(p.coords)[:, :2] for p in shapely.get_parts(shapely.simplify(g, t.tol, preserve_topology=False)) if p.geom_type == "LineString"]
        else:
            parts = L
        ni = t.nid(n) if n else -1
        for a in parts:
            e = t.enc(a)
            if e:
                t.L[c].append([ni] + e)
    t.Lg.clear()


def write(t, sub):
    join_lines(t)
    os.makedirs(os.path.join(OUT, sub), exist_ok=True)
    o = {"v": 1, "o": [t.o[0], t.o[1]], "q": t.q, "b": list(t.box), "n": t.names,
         "L": {k: v for k, v in t.L.items() if v}, "P": {k: v for k, v in t.P.items() if v}}
    if t.B:
        o["B"] = t.B
    if t.T:
        o["T"] = t.T
    s = json.dumps(o, separators=(",", ":"), ensure_ascii=False)
    with open(os.path.join(OUT, sub, t.key + ".json"), "w", encoding="utf-8") as fh:
        fh.write(s)
    return len(s)


def main():
    global REL
    t0 = time.time()
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    s3 = pafs.S3FileSystem(anonymous=True, region="us-west-2", **({"proxy_options": proxy} if proxy else {}))
    rels = sorted(i.base_name for i in s3.get_file_info(pafs.FileSelector(BUCKET + "/release/", recursive=False)) if i.type == pafs.FileType.Directory)
    REL = os.environ.get("OVERTURE_RELEASE") or rels[-1]
    print("Overture release", REL)
    try:
        old = json.loads(urllib.request.urlopen("https://raw.githubusercontent.com/code450com/airport-eval-layers/streets/meta.json", timeout=30).read())
    except Exception:
        old = {}
    if old.get("rel") == REL and not os.environ.get("STREETS_FORCE") and not os.environ.get("STREETS_ONLY") and not os.environ.get("STREETS_CELLS"):
        print("Release unchanged, nothing to do")
        with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a") as fh:
            fh.write("skip=1\n")
        return
    tiles = []
    if "d" in LEVELS:
        A = airports(); print(len(A), "airport detail boxes")
        tiles += [Tile(k, b[0], "d", b[1]) for k, b in A.items()]
    if "a" in LEVELS:
        tiles += [Tile(k, b, "a") for k, b in cells(1).items()]
    if "r" in LEVELS:
        tiles += [Tile(k, b, "r") for k, b in cells(4).items()]
    print(len(tiles), "tiles")
    jobs = [("transportation", "segment", ["subtype", "class", "subclass", "names", "geometry", "bbox"], do_segments),
            ("base", "water", ["subtype", "class", "names", "geometry", "bbox"], lambda T, ts: do_areas(T, ts, "water")),
            ("base", "land_use", ["subtype", "class", "names", "geometry", "bbox"], lambda T, ts: do_areas(T, ts, "land_use")),
            ("base", "land_cover", ["subtype", "geometry", "bbox"], lambda T, ts: do_areas(T, ts, "land_cover")),
            ("buildings", "building", ["height", "num_floors", "geometry", "bbox"], do_buildings)]
    IX = {ty: rg_index(th, ty, s3) for th, ty, _, _ in jobs}
    PL = load_places(s3)
    os.makedirs(OUT, exist_ok=True)
    meta = {"rel": REL, "built": time.strftime("%Y-%m-%d", time.gmtime()), "src": "Overture Maps Foundation (CDLA-Permissive-2.0, ODbL: OpenStreetMap contributors)",
            "d": {}, "a": [], "r": []}
    # batches of nearby tiles (sorted west to east inside 4 degree bands), written and freed after each batch so memory stays small
    tiles.sort(key=lambda t: (t.lv, math.floor((t.box[1] + t.box[3]) / 8), (t.box[0] + t.box[2]) / 2))
    BS = {"d": 120, "a": 60, "r": 400}
    groups, cur = [], []
    for t in tiles:
        if cur and (cur[0].lv != t.lv or len(cur) >= BS[t.lv]):
            groups.append(cur); cur = []
        cur.append(t)
    if cur:
        groups.append(cur)
    tot = 0
    for gi, grp in enumerate(groups):
        for th, ty, cols, fn in jobs:
            lv = grp[0].lv
            if (ty == "building" and lv != "d") or (ty == "land_cover" and lv == "d"):
                continue
            H = hits(IX[ty], grp)

            def run(item, ty=ty, cols=cols, fn=fn):
                (f, r), tl = item
                T = read_rg(s3, f, r, cols)
                if T is not None and T.num_rows:
                    try:
                        fn(T, tl)
                    except Exception as e:
                        print("  error", ty, f.rsplit("/", 1)[-1][:16], r, repr(e))
            with cf.ThreadPoolExecutor(int(os.environ.get("STREETS_THREADS", "8"))) as ex:
                list(ex.map(run, H.items()))
        do_places(PL, grp)
        for t in grp:
            if not t.Lg and not t.L and not t.P and not t.B:
                continue
            tot += write(t, t.lv)
            if t.lv == "d":
                meta["d"][t.key] = list(t.box)
            else:
                meta[t.lv].append(t.key)
            t.Lg = t.L = t.P = t.B = t.T = None
        print(f"batch {gi + 1}/{len(groups)} ({grp[0].lv}) done, {tot / 1e6:.0f} MB so far, {time.time() - t0:.0f}s", flush=True)
    with open(os.path.join(OUT, "meta.json"), "w") as fh:
        json.dump(meta, fh, separators=(",", ":"))
    print(f"wrote {len(meta['d'])} airport, {len(meta['a'])} area, {len(meta['r'])} enroute files, {tot / 1e6:.0f} MB, {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
