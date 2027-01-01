# -*- coding: utf-8 -*-
"""Self-contained Overpass download & water-geometry helpers for the public geo pipeline.

Clean-room public version of the shared helper functions used by 02_fetch_buildings.py and
03_build_dataset.py. No local proxy configuration is used (session.trust_env = False).
Paths are resolved from METSIM_ROOT (default: repository root, two levels above code/geo_pipeline).
All downloads obey the ODbL 1.0 attribution requirement © OpenStreetMap contributors.
"""
import json
import os
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import requests
from pyproj import CRS, Transformer
from shapely.geometry import Polygon
from shapely import polygonize, unary_union

REPO_ROOT = Path(os.environ.get("METSIM_ROOT", str(Path(__file__).resolve().parents[2]))).resolve()
GEO_WORK_DIR = Path(os.environ.get("METSIM_GEO_WORK_DIR", str(REPO_ROOT / "geo_work"))).resolve()
RAW_DIR = Path(os.environ.get("METSIM_GEO_RAW_DIR", str(GEO_WORK_DIR / "raw"))).resolve()
OUT_DIR = Path(os.environ.get("METSIM_GEO_OUT_DIR", str(GEO_WORK_DIR / "output"))).resolve()
RAW_DIR.mkdir(parents=True, exist_ok=True)
OUT_DIR.mkdir(parents=True, exist_ok=True)
LOG_PATH = RAW_DIR / "request_log.json"

MIRRORS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]
MIN_INTERVAL_S = 5.0
MAX_TOTAL_HTTP = int(os.environ.get("METSIM_OVERPASS_MAX_HTTP", "32"))
UA = "WuhanLowAltitudeMetOpenData/1.0 (academic course research; OSM ODbL attribution)"

PROJ4 = "+proj=tmerc +lat_0=30.58 +lon_0=114.3 +datum=WGS84 +units=m +no_defs"
ORIGIN_LONLAT = (114.3, 30.58)
TO_M = Transformer.from_crs(CRS.from_epsg(4326), CRS.from_proj4(PROJ4), always_xy=True)
TO_LL = Transformer.from_crs(CRS.from_proj4(PROJ4), CRS.from_epsg(4326), always_xy=True)

WATER_PROBES = [
    ("water_probe_c1", (114.285, 30.548, 114.350, 30.595)),
    ("water_probe_c2", (114.370, 30.485, 114.435, 30.545)),
]


def now_iso():
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")


def load_log():
    if LOG_PATH.exists():
        return json.loads(LOG_PATH.read_text(encoding="utf-8"))
    return {"http_requests_made": 0, "last_request_ts": 0.0, "records": []}


def save_log(log):
    LOG_PATH.write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")


def post_overpass(query, tag):
    """Download an Overpass query result, save RAW_DIR/<tag>.json, and return (data_dict, record)."""
    if not query.lstrip().startswith("[out:json"):
        query = "[out:json][timeout:90];" + query
    log = load_log()
    if log["http_requests_made"] >= MAX_TOTAL_HTTP:
        raise RuntimeError(
            f"Overpass HTTP budget ({MAX_TOTAL_HTTP}) reached; set METSIM_OVERPASS_MAX_HTTP higher or inspect cached {RAW_DIR}."
        )
    last_err = None
    for mirror in MIRRORS:
        log = load_log()
        if log["http_requests_made"] >= MAX_TOTAL_HTTP:
            break
        wait = MIN_INTERVAL_S - (time.time() - log["last_request_ts"])
        if wait > 0:
            time.sleep(wait + 0.2)
        session = requests.Session()
        session.trust_env = False
        session.headers.update({"User-Agent": UA})
        ts_iso = now_iso()
        t0 = time.time()
        log["last_request_ts"] = t0
        log["http_requests_made"] += 1
        seq = log["http_requests_made"]
        save_log(log)
        status, err_str = None, None
        try:
            resp = session.get(mirror, params={"data": query}, timeout=(15, 180))
            status = resp.status_code
            dt = time.time() - t0
            if status == 200 and resp.content.lstrip()[:1] == b"{":
                fpath = RAW_DIR / f"{tag}.json"
                fpath.write_bytes(resp.content)
                rec = {
                    "seq": seq, "tag": tag, "mirror": mirror, "proxy_used": False,
                    "full_url": resp.url, "timestamp": ts_iso, "status": status,
                    "elapsed_s": round(dt, 2), "bytes": len(resp.content), "saved_to": fpath.name,
                    "ok": True,
                }
                log["records"].append(rec)
                save_log(log)
                return json.loads(resp.content.decode("utf-8")), rec
            err_str = f"HTTP {status}, body head={resp.text[:120]!r}"
        except Exception as e:
            err_str = f"{type(e).__name__}: {e}"
        log = load_log()
        log["records"].append({
            "seq": seq, "tag": tag, "mirror": mirror, "proxy_used": False,
            "timestamp": ts_iso, "status": status, "ok": False, "error": err_str,
        })
        save_log(log)
        last_err = err_str
    raise RuntimeError(f"All Overpass attempts failed for {tag}: {last_err}")


def ensure_water_probes():
    """Fetch missing natural=water Overpass raw JSON files needed by steps 02 and 03."""
    for tag, (w, s, e, n) in WATER_PROBES:
        fp = RAW_DIR / f"{tag}.json"
        if fp.exists() and fp.stat().st_size > 100:
            continue
        q = f'(way["natural"="water"]({s},{w},{n},{e});relation["natural"="water"]({s},{w},{n},{e}););out geom;'
        print(f"[water] downloading missing {tag} from Overpass ...")
        post_overpass(q, tag)


def _stitch_segments(segs):
    """Join list of [(lon,lat), ...] segments into closed rings."""
    lines = [list(s) for s in segs if len(s) >= 2]
    rings = []
    used = [False] * len(lines)
    for i in range(len(lines)):
        if used[i]:
            continue
        chain = list(lines[i])
        used[i] = True
        closed = False
        for _ in range(len(lines) + 5):
            if len(chain) >= 4:
                dx = chain[0][0] - chain[-1][0]
                dy = chain[0][1] - chain[-1][1]
                if dx * dx + dy * dy < 1e-14:
                    closed = True
                    break
            best_j, best_mode, best_d = None, None, 1e-12
            for j in range(len(lines)):
                if used[j]:
                    continue
                s = lines[j]
                d1 = (chain[-1][0] - s[0][0]) ** 2 + (chain[-1][1] - s[0][1]) ** 2
                d2 = (chain[-1][0] - s[-1][0]) ** 2 + (chain[-1][1] - s[-1][1]) ** 2
                d3 = (chain[0][0] - s[-1][0]) ** 2 + (chain[0][1] - s[-1][1]) ** 2
                d4 = (chain[0][0] - s[0][0]) ** 2 + (chain[0][1] - s[0][1]) ** 2
                for d, mode in ((d1, "append"), (d2, "append_rev"), (d3, "prepend"), (d4, "prepend_rev")):
                    if d < best_d:
                        best_d, best_j, best_mode = d, j, mode
            if best_j is None:
                break
            s = lines[best_j]
            if best_mode == "append":
                chain.extend(s[1:])
            elif best_mode == "append_rev":
                chain.extend(list(reversed(s[:-1])))
            elif best_mode == "prepend":
                chain = list(s[:-1]) + chain
            else:
                chain = list(reversed(s[1:])) + chain
            used[best_j] = True
        if len(chain) >= 4:
            dx = chain[0][0] - chain[-1][0]
            dy = chain[0][1] - chain[-1][1]
            if dx * dx + dy * dy < 1e-12:
                rings.append(chain)
    return rings

def parse_water_features(data):
    """Parse way/relation natural=water from `out geom;` into list of (geom_ll, tags, kind, osm_id)."""
    out = []
    for el in data.get("elements", []):
        t = el.get("type")
        tags = el.get("tags", {}) or {}
        if t == "way":
            g = el.get("geometry") or []
            coords = [(p["lon"], p["lat"]) for p in g]
            if len(coords) >= 4:
                if (coords[0][0] - coords[-1][0]) ** 2 + (coords[0][1] - coords[-1][1]) ** 2 > 1e-12:
                    continue  # open water way segment without polygon closure -> skip area fill
                poly = Polygon(coords)
                if not poly.is_valid:
                    poly = poly.buffer(0)
                if not poly.is_empty and poly.area > 0:
                    out.append((poly, tags, "way", el.get("id")))
        elif t == "relation":
            outers, inners = [], []
            for mem in el.get("members", []) or []:
                g = mem.get("geometry") or []
                coords = [(p["lon"], p["lat"]) for p in g]
                if len(coords) < 2:
                    continue
                role = mem.get("role", "outer")
                if role == "inner":
                    inners.append(coords)
                else:
                    outers.append(coords)
            outer_rings = _stitch_segments(outers)
            inner_rings = _stitch_segments(inners)
            if not outer_rings:
                # fallback polygonize on lonlat
                lines = [[(p["lon"], p["lat"]) for p in (m.get("geometry") or [])] for m in el.get("members", []) or []]
                outer_rings = [list(pg.exterior.coords) for pg in polygonize(unary_union([__import__('shapely').LineString(l) for l in lines if len(l) >= 2]))]
            polys = []
            for r in outer_rings:
                p = Polygon(r)
                if not p.is_valid:
                    p = p.buffer(0)
                polys.append(p)
            if not polys:
                continue
            geom = unary_union(polys)
            if inner_rings:
                holes = unary_union([Polygon(r) for r in inner_rings if Polygon(r).is_valid])
                geom = geom.difference(holes)
            if not geom.is_empty and geom.area > 0:
                out.append((geom, tags, "relation", el.get("id")))
    return out

def project_geom(geom_ll):
    from shapely.ops import transform
    return transform(lambda x, y, z=None: TO_M.transform(x, y), geom_ll)


if __name__ == "__main__":
    ensure_water_probes()
