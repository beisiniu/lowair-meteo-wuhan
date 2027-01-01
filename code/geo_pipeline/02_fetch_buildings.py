# -*- coding: utf-8 -*-
"""Step 2: Download OSM building ways for the two final candidate bboxes and compute quick stats."""
import os
import sys
import re
import json
from pathlib import Path

REPO_ROOT = Path(os.environ.get("METSIM_ROOT", str(Path(__file__).resolve().parents[2]))).resolve()
BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
from importlib import import_module
m01 = import_module("geo_overpass_common")

from shapely.geometry import Polygon, box, Point
from shapely.ops import unary_union

# Final bboxes: (west, south, east, north)
BBOX_C1 = (114.295, 30.555, 114.325, 30.585)
BBOX_C2 = (114.378, 30.510, 114.408, 30.540)

CASES = [
    ("c1", "武昌滨江—沙湖片区", BBOX_C1, "buildings_c1"),
    ("c2", "东湖—光谷核心片区", BBOX_C2, "buildings_c2"),
]


def load_merged_water_m():
    merged = {}
    for tag in ["water_probe_c1", "water_probe_c2"]:
        p = m01.RAW_DIR / f"{tag}.json"
        if not p.exists():
            continue
        data = json.loads(p.read_text(encoding="utf-8"))
        for geom_ll, tags, kind, oid in m01.parse_water_features(data):
            merged[(kind, oid)] = (geom_ll, tags)
    return [m01.project_geom(g) for g, _ in merged.values()], [
        (t.get("name") or f"{t.get('water','water')}", m01.project_geom(g)) for g, t in merged.values()
    ]


def parse_height_tag(v):
    if v is None:
        return None
    s = str(v).strip().lower().replace("米", " m")
    m = re.search(r"[-+]?\d+(?:\.\d+)?", s)
    if not m:
        return None
    try:
        h = float(m.group(0))
    except ValueError:
        return None
    if 2.0 <= h <= 600.0:
        return h
    return None


def parse_levels(v):
    if v is None:
        return None
    m = re.search(r"\d+(?:\.\d+)?", str(v))
    if not m:
        return None
    lv = float(m.group(0))
    if 0.5 <= lv <= 150:
        return lv
    return None


def floor_height_for_type(btype):
    if btype in ("commercial", "office", "retail", "public"):
        return 3.6
    return 3.0  # apartments, residential, yes, missing, etc. -> residential default 3.0 m


def parse_buildings(data, bbox_ll):
    nodes = {}
    for el in data.get("elements", []):
        if el.get("type") == "node" and "lon" in el and "lat" in el:
            nodes[el["id"]] = (el["lon"], el["lat"])
    w_s, s_s, e_s, n_s = bbox_ll
    bbox_m = m01.project_geom(box(w_s, s_s, e_s, n_s))

    raw_ways = 0
    closed_ok = 0
    buildings_all = []
    for el in data.get("elements", []):
        if el.get("type") != "way":
            continue
        tags = el.get("tags") or {}
        if "building" not in tags:
            continue
        raw_ways += 1
        nids = el.get("nodes") or []
        coords_ll = [nodes[nid] for nid in nids if nid in nodes]
        if len(coords_ll) < 4:
            continue
        dx = coords_ll[0][0] - coords_ll[-1][0]
        dy = coords_ll[0][1] - coords_ll[-1][1]
        closed = (nids[0] == nids[-1]) or (dx * dx + dy * dy < 1e-14)
        if not closed:
            # close ring if nearly closed in meters
            xm0, ym0 = m01.TO_M.transform(*coords_ll[0])
            xm1, ym1 = m01.TO_M.transform(*coords_ll[-1])
            if (xm0 - xm1) ** 2 + (ym0 - ym1) ** 2 < 1.0 and len(coords_ll) >= 4:
                coords_ll = coords_ll + [coords_ll[0]]
            else:
                continue
        ring_m = [m01.TO_M.transform(x, y) for x, y in coords_ll]
        poly = Polygon(ring_m)
        if not poly.is_valid:
            poly = poly.buffer(0)
        if poly.is_empty or poly.geom_type != "Polygon" or poly.area <= 1.0:
            continue
        closed_ok += 1
        c = poly.centroid
        in_bbox = bbox_m.contains(c)
        h_tag = parse_height_tag(tags.get("height"))
        lv = parse_levels(tags.get("building:levels"))
        btype = tags.get("building", "yes")
        buildings_all.append({
            "osm_id": el.get("id"), "poly": poly, "area_m2": float(poly.area),
            "in_bbox": bool(in_bbox), "height_tag_m": h_tag, "levels": lv,
            "btype": btype, "tags": tags,
        })
    study = [b for b in buildings_all if b["in_bbox"]]
    known = []
    for b in study:
        if b["height_tag_m"] is not None:
            h, src = b["height_tag_m"], "osm_height_tag"
        elif b["levels"] is not None:
            h, src = b["levels"] * floor_height_for_type(b["btype"]), "levels_estimated"
        else:
            h, src = None, "fallback_assumed"
        b["height_prelim_m"] = h
        b["height_source_prelim"] = src
        if h is not None:
            known.append(h)
    import numpy as np
    fb_val = float(round(float(np.median(known)))) if known else 24.0
    hs = []
    for b in study:
        h = b["height_prelim_m"] if b["height_prelim_m"] is not None else fb_val
        b["height_m"] = float(h)
        hs.append(float(h))
    hs_arr = np.array(hs, dtype=float)
    n = len(study)
    n_htag = sum(1 for b in study if b["height_tag_m"] is not None)
    n_levels = sum(1 for b in study if b["levels"] is not None)
    n_src = {
        "osm_height_tag": sum(1 for b in study if b["height_source_prelim"] == "osm_height_tag"),
        "levels_estimated": sum(1 for b in study if b["height_source_prelim"] == "levels_estimated"),
        "fallback_assumed": sum(1 for b in study if b["height_source_prelim"] == "fallback_assumed"),
    }
    water_m_list, water_named = load_merged_water_m()
    w_union = unary_union(water_m_list).intersection(bbox_m)
    water_km2 = w_union.area / 1e6
    bbox_km2 = bbox_m.area / 1e6
    named_in = []
    for nm, wm in water_named:
        a = wm.intersection(bbox_m).area
        if a > 2e4:
            named_in.append((nm, round(a / 1e6, 4)))
    named_in.sort(key=lambda x: -x[1])
    stats = {
        "bbox_lonlat_wsen": list(bbox_ll),
        "bbox_area_km2": round(bbox_km2, 4),
        "raw_building_ways_returned": raw_ways,
        "closed_valid_polygons_all": closed_ok,
        "study_buildings_centroid_in_bbox": n,
        "dropped_centroid_outside_bbox": len(buildings_all) - n,
        "height_tag_nonempty_count": n_htag,
        "height_tag_nonempty_pct": round(100.0 * n_htag / n, 2) if n else 0.0,
        "levels_nonempty_count": n_levels,
        "levels_nonempty_pct": round(100.0 * n_levels / n, 2) if n else 0.0,
        "area_ge_100m2_count": sum(1 for b in study if b["area_m2"] >= 100.0),
        "area_ge_150m2_count": sum(1 for b in study if b["area_m2"] >= 150.0),
        "water_area_km2": round(water_km2, 4),
        "water_fraction_pct": round(100.0 * water_km2 / bbox_km2, 2),
        "named_water_parts_km2": named_in[:8],
        "height_source_prelim_counts": n_src,
        "height_source_prelim_pct": {k: round(100.0 * v / n, 2) for k, v in n_src.items()} if n else {},
        "fallback_height_m_prelim": fb_val,
        "height_m_stats_prelim": {
            "median": round(float(np.median(hs_arr)), 2),
            "p25": round(float(np.percentile(hs_arr, 25)), 2),
            "p75": round(float(np.percentile(hs_arr, 75)), 2),
            "p90": round(float(np.percentile(hs_arr, 90)), 2),
            "max": round(float(hs_arr.max()), 2),
            "gt50": int((hs_arr > 50).sum()),
            "gt100": int((hs_arr > 100).sum()),
            "gt120": int((hs_arr > 120).sum()),
            "gt300": int((hs_arr > 300).sum()),
        },
    }
    return stats


if __name__ == "__main__":
    m01.ensure_water_probes()
    all_stats = {}
    for key, name, bb, tag in CASES:
        w, s, e, n = bb
        query = f"[out:json][timeout:120];way[\"building\"]({s},{w},{n},{e});out body; >; out skel qt;"
        data, rec = m01.post_overpass(query, tag)
        stats = parse_buildings(data, bb)
        stats["name"] = name
        stats["query"] = query
        stats["record"] = rec
        all_stats[key] = stats
        print(f"\n=== {key} {name} {bb} ===")
        for k, v in stats.items():
            if k not in ("query", "record"):
                print(f"  {k}: {v}")
    (m01.RAW_DIR / "step02_summary.json").write_text(
        json.dumps(all_stats, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    log = m01.load_log()
    print(f"\nTotal Overpass HTTP requests so far: {log['http_requests_made']} / {m01.MAX_TOTAL_HTTP}")
