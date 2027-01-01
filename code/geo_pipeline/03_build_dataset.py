# -*- coding: utf-8 -*-
"""Step 3: Build formal JSON datasets (main + validation), statistics and matplotlib map.
All coordinates projected with pyproj (local tmerc proj4); areas in metric m^2.
No network access in this script. Raw JSON is only parsed via json.loads.
"""
import os
import sys
import json
import math
import random
from pathlib import Path
from collections import defaultdict

REPO_ROOT = Path(os.environ.get("METSIM_ROOT", str(Path(__file__).resolve().parents[2]))).resolve()
BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
from importlib import import_module
m01 = import_module("geo_overpass_common")
m02 = import_module("02_fetch_buildings")

import numpy as np
from shapely.geometry import Polygon, box, Point, MultiPolygon
from shapely.ops import unary_union, polylabel
from shapely.strtree import STRtree
import shapely

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.patheffects as pe
from matplotlib.patches import Patch, Rectangle
from matplotlib.lines import Line2D

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
plt.rcParams["axes.unicode_minus"] = False

TO_M = m01.TO_M
TO_LL = m01.TO_LL
PROJ4 = m01.PROJ4
ORIGIN_LONLAT = m01.ORIGIN_LONLAT
SIMPLIFY_TOL_M = 2.0
GRID_M = 100.0
SEED = 42

CASE_DEFS = [
    {
        "key": "c1",
        "case_role": "main",
        "name": "武昌滨江—沙湖片区",
        "bbox": (114.295, 30.555, 114.325, 30.585),
        "initial_bbox": (114.295, 30.555, 114.325, 30.585),
        "raw_building_tag": "buildings_c1",
        "out_json": "wuhan_main_case.json",
        "water_probe_tags": ["water_probe_c1"],
        "selection_reason": (
            "跨“长江（江）—武昌滨江建成区（城）—沙湖/内沙湖（湖）”三类下垫面，水体占比 35.22%，"
            "下垫面热力/粗糙度对比最鲜明；建筑栋数 565 栋处于建议 400—2500 栋区间且规模适中；"
            "高度/层数标签非缺省比例（12.57%）与高层天际线（最高 138 m、>50 m 建筑 32 栋）均优于第二片区，"
            "更适合与 50—300 m AGL 飞行层结合开展选址选线主实验。"
        ),
    },
    {
        "key": "c2",
        "case_role": "validation",
        "name": "东湖—光谷核心片区",
        "bbox": (114.378, 30.510, 114.408, 30.540),
        "initial_bbox": (114.385, 30.495, 114.415, 30.525),
        "raw_building_tag": "buildings_c2",
        "out_json": "wuhan_validation_case.json",
        "water_probe_tags": ["water_probe_c2"],
        "selection_reason": (
            "作为跨区域稳健性（跨片区参数迁移）验证集：保留“东湖等湖泊水体—密集建成楼群”下垫面对比（水体占比 15.71%），"
            "建筑栋数 1078 栋处于建议 400—2500 栋区间；与主片区水体类型（湖/库湾为主 vs 长江干流+湖）、"
            "高度标签覆盖与建筑密度存在明显差异，可检验选址选线结论跨片区迁移能力。"
        ),
    },
]


def load_raw(tag):
    return json.loads((m01.RAW_DIR / f"{tag}.json").read_text(encoding="utf-8"))


def build_water_geometries(bbox_m):
    """Merge water features from both water probe files (dedup by osm kind+id), clip to bbox_m."""
    merged = {}
    for tag in ["water_probe_c1", "water_probe_c2"]:
        data = load_raw(tag)
        for geom_ll, tags, kind, oid in m01.parse_water_features(data):
            merged[(kind, oid)] = (geom_ll, tags, kind, oid)
    geoms_m = []
    infos = []
    for (kind, oid), (g_ll, tags, k, i) in merged.items():
        gm = m01.project_geom(g_ll).intersection(bbox_m)
        if gm.is_empty or gm.area < 50.0:
            continue
        parts = [gm] if gm.geom_type == "Polygon" else [p for p in getattr(gm, "geoms", []) if p.geom_type == "Polygon"]
        for p in parts:
            if p.area < 50.0:
                continue
            geoms_m.append(p)
            infos.append({"name": tags.get("name") or "", "water": tags.get("water") or "",
                          "kind": k, "osm_id": i, "area_m2": float(p.area), "n_holes": len(p.interiors)})
    union_m = unary_union(geoms_m)
    return geoms_m, infos, union_m


def parse_study_buildings(data, bbox_m):
    nodes = {el["id"]: (el["lon"], el["lat"]) for el in data.get("elements", [])
             if el.get("type") == "node" and "lon" in el and "lat" in el}
    raw_ways = 0
    closed_valid_all = 0
    out = []
    for el in data.get("elements", []):
        if el.get("type") != "way":
            continue
        tags = el.get("tags") or {}
        if "building" not in tags:
            continue
        raw_ways += 1
        nids = el.get("nodes") or []
        coords = [nodes[nid] for nid in nids if nid in nodes]
        if len(coords) < 4:
            continue
        closed = (nids[0] == nids[-1]) or ((coords[0][0] - coords[-1][0]) ** 2 + (coords[0][1] - coords[-1][1]) ** 2 < 1e-14)
        if not closed:
            continue
        ring_m = [TO_M.transform(x, y) for x, y in coords]
        poly = Polygon(ring_m)
        if not poly.is_valid:
            poly = poly.buffer(0)
        if poly.geom_type == "MultiPolygon":
            poly = max(poly.geoms, key=lambda g: g.area)
        if poly.is_empty or poly.geom_type != "Polygon" or poly.area < 1.0:
            continue
        closed_valid_all += 1
        if not bbox_m.contains(poly.centroid):
            continue
        out.append({
            "osm_way_id": int(el.get("id")), "poly": poly, "area_m2": float(poly.area),
            "btype": tags.get("building", "yes"),
            "height_tag_m": m02.parse_height_tag(tags.get("height")),
            "levels": m02.parse_levels(tags.get("building:levels")),
        })
    out.sort(key=lambda b: b["osm_way_id"])
    for idx, b in enumerate(out, start=1):
        b["id"] = f"B{idx:04d}"
    return out, raw_ways, closed_valid_all


def assign_heights(buildings):
    known = []
    for b in buildings:
        if b["height_tag_m"] is not None:
            b["height_m"] = float(b["height_tag_m"])
            b["height_source"] = "osm_height_tag"
            known.append(b["height_m"])
        elif b["levels"] is not None:
            fh = m02.floor_height_for_type(b["btype"])
            b["height_m"] = float(b["levels"] * fh)  # roof extra 0 m
            b["height_source"] = "levels_estimated"
            known.append(b["height_m"])
        else:
            b["height_m"] = None
            b["height_source"] = "fallback_assumed"
    fb = float(round(float(np.median(known)))) if known else 24.0
    for b in buildings:
        if b["height_m"] is None:
            b["height_m"] = fb
    return fb


def ring_coords(poly, tol=SIMPLIFY_TOL_M):
    sp = poly.simplify(tol, preserve_topology=True)
    if sp.is_empty or sp.geom_type != "Polygon":
        sp = poly
    pts = [[round(float(x), 2), round(float(y), 2)] for x, y in sp.exterior.coords[:-1]]
    if len(pts) >= 3:
        pts.append(list(pts[0]))
    return pts


def select_candidates(buildings, water_union, bbox_m):
    """Transparent geometric filters; stratified spatial sampling with seed=42 if >80."""
    def pool_for(area_min, area_max, clear_min, water_dist, bound_dist):
        pool = []
        for b in buildings:
            if b["area_m2"] < area_min or b["area_m2"] > area_max:
                continue
            poly = b["poly"]
            try:
                pt = polylabel(poly, tolerance=1.0)
            except Exception:
                pt = poly.representative_point()
            clear = float(pt.distance(poly.boundary))
            if clear < clear_min:
                continue
            wd = float(water_union.distance(pt))
            if wd < water_dist:
                continue
            bd = float(bbox_m.boundary.distance(pt))
            if bd < bound_dist:
                continue
            pool.append((b, pt, clear, wd, bd))
        return pool

    tiers = [
        ("base", 150.0, 20000.0, 8.0, 60.0, 80.0),
        ("relax_1", 150.0, 30000.0, 5.0, 40.0, 50.0),
        ("relax_2", 120.0, 50000.0, 4.0, 20.0, 30.0),
        ("relax_3", 100.0, 1e9, 3.0, 10.0, 20.0),
    ]
    pool, used_tier = [], tiers[0][0]
    for name, a0, a1, cm, wd, bd in tiers:
        pool = pool_for(a0, a1, cm, wd, bd)
        used_tier = name
        if len(pool) >= 40:
            break

    sampling_rule = f"retained all {len(pool)} qualified points (40<=n<=80 not exceeded)"
    n_before_sample = len(pool)
    if len(pool) > 80:
        target = 50
        rng = random.Random(SEED)
        x0, y0, x1, y1 = bbox_m.bounds
        strata = defaultdict(list)
        for item in pool:
            _, pt, _, _, _ = item
            key = (int((pt.x - x0) // 400), int((pt.y - y0) // 400))
            strata[key].append(item)
        keys = sorted(strata.keys())
        for k in keys:
            strata[k].sort(key=lambda it: it[0]["id"])
            rng.shuffle(strata[k])
        selected = []
        r = 0
        while len(selected) < target:
            added = False
            for k in keys:
                if r < len(strata[k]):
                    selected.append(strata[k][r])
                    added = True
                    if len(selected) >= target:
                        break
            if not added:
                break
            r += 1
        pool = selected
        sampling_rule = (f"initial qualified pool {n_before_sample} > 80; stratified over 400 m x 400 m spatial cells "
                         f"round-robin with random.Random(seed=42) down to {len(pool)} points")
    else:
        pool.sort(key=lambda it: (round(it[1].y, 1), round(it[1].x, 1)))

    cands = []
    for i, (b, pt, clear, wd, bd) in enumerate(pool, start=1):
        xm, ym = float(pt.x), float(pt.y)
        lon, lat = TO_LL.transform(xm, ym)
        cands.append({
            "id": f"C{i:03d}",
            "lon": round(float(lon), 7),
            "lat": round(float(lat), 7),
            "x_m": round(xm, 2),
            "y_m": round(ym, 2),
            "z_roof_m": round(b["height_m"], 2),
            "building_id": b["id"],
            "area_m2": round(b["area_m2"], 2),
            "height_source": b["height_source"],
            "roof_clearance_m": round(clear, 2),
        })
    rule_info = {
        "pool_filter_tier_used": used_tier,
        "pool_size_before_sampling": n_before_sample,
        "sampling_rule": sampling_rule,
        "base_filters": "building footprint area in [150, 20000] m^2; roof point = polylabel (max clearance to roof edge) with clearance >= 8 m; distance to water union >= 60 m; distance to study bbox boundary >= 80 m; relax tiers documented if <40 points",
        "sampling_seed": SEED,
    }
    return cands, rule_info


def build_demand_grid(buildings, water_union, bbox_m):
    minx, miny, maxx, maxy = bbox_m.bounds
    gx0 = math.floor(minx / GRID_M) * GRID_M
    gy0 = math.floor(miny / GRID_M) * GRID_M
    nx = int(math.ceil((maxx - gx0) / GRID_M))
    ny = int(math.ceil((maxy - gy0) / GRID_M))

    b_polys = [b["poly"] for b in buildings]
    b_tree = STRtree(b_polys) if b_polys else None

    cells_geom = []
    b_area_list = []
    vol_list = []
    centers = []
    total_centers_in_bbox = 0
    removed_water = 0

    for i in range(nx):
        for j in range(ny):
            x0 = gx0 + i * GRID_M
            y0 = gy0 + j * GRID_M
            cx, cy = x0 + GRID_M / 2.0, y0 + GRID_M / 2.0
            pt = Point(cx, cy)
            if not bbox_m.contains(pt):
                continue
            total_centers_in_bbox += 1
            if water_union.contains(pt):
                removed_water += 1
                continue
            cell_poly = box(x0, y0, x0 + GRID_M, y0 + GRID_M)
            ba = 0.0
            vol = 0.0
            if b_tree is not None:
                idxs = b_tree.query(cell_poly, predicate="intersects")
                for k in idxs:
                    inter = b_polys[k].intersection(cell_poly)
                    a = inter.area
                    if a > 0:
                        ba += a
                        vol += a * buildings[k]["height_m"]
            cells_geom.append(cell_poly)
            b_area_list.append(ba)
            vol_list.append(vol)
            centers.append((cx, cy))

    n = len(centers)
    ba_arr = np.array(b_area_list, dtype=float)
    mean_ba = float(ba_arr.mean()) if n else 0.0
    rng = np.random.default_rng(SEED)
    perturb = rng.uniform(0.8, 1.2, size=n)
    raw_w = (ba_arr + 0.05 * mean_ba) * perturb
    mean_raw = float(raw_w.mean()) if n else 1.0
    w_norm = raw_w / (mean_raw if mean_raw > 0 else 1.0)

    demand = []
    for idx in range(n):
        cx, cy = centers[idx]
        lon, lat = TO_LL.transform(cx, cy)
        demand.append({
            "id": f"D{idx + 1:04d}",
            "lon": round(float(lon), 7),
            "lat": round(float(lat), 7),
            "x_m": round(float(cx), 2),
            "y_m": round(float(cy), 2),
            "weight": round(float(w_norm[idx]), 6),
            "building_footprint_m2": round(float(ba_arr[idx]), 2),
        })
    info = {
        "grid_size_m": GRID_M,
        "grid_alignment": "aligned to 100 m multiples in local metric CRS; cell center inside study bbox and not inside water union",
        "grid_centers_total_in_bbox": total_centers_in_bbox,
        "grid_centers_removed_water": removed_water,
        "demand_cells_count": n,
        "weight_formula": "raw_w = (building_footprint_area_in_cell_m2 + 0.05 * mean_cell_building_footprint) * U(0.8, 1.2) [np.random.default_rng(42)]; weight = raw_w / mean(raw_w) (mean-normalized dimensionless demand weight, mean = 1.0)",
        "weight_sum": round(float(w_norm.sum()), 4),
    }
    return demand, info


def height_stats(buildings):
    hs = np.array([b["height_m"] for b in buildings], dtype=float)
    n = len(buildings)
    cnt = {k: sum(1 for b in buildings if b["height_source"] == k)
           for k in ("osm_height_tag", "levels_estimated", "fallback_assumed")}
    pct = {k: round(100.0 * v / n, 2) if n else 0.0 for k, v in cnt.items()}
    return cnt, pct, {
        "median": round(float(np.median(hs)), 2),
        "p25": round(float(np.percentile(hs, 25)), 2),
        "p75": round(float(np.percentile(hs, 75)), 2),
        "p90": round(float(np.percentile(hs, 90)), 2),
        "max": round(float(hs.max()), 2),
        "min": round(float(hs.min()), 2),
        "gt50": int((hs > 50).sum()),
        "gt100": int((hs > 100).sum()),
        "gt120": int((hs > 120).sum()),
        "gt300": int((hs > 300).sum()),
    }


def get_osm_provenance(cdef, log):
    recs = {}
    for r in log["records"]:
        if r.get("ok"):
            recs[r["tag"]] = r
    tags = [cdef["raw_building_tag"]] + cdef["water_probe_tags"]
    entries = []
    for t in tags:
        r = recs.get(t, {})
        entries.append({
            "tag": t,
            "full_url": r.get("full_url", ""),
            "downloaded_at": r.get("timestamp", ""),
            "mirror": r.get("mirror", ""),
            "status": r.get("status"),
        })
    # also list the other water probe URL if merged water used both files
    other_wt = "water_probe_c2" if "water_probe_c1" in cdef["water_probe_tags"] else "water_probe_c1"
    if other_wt in recs:
        r = recs[other_wt]
        entries.append({
            "tag": other_wt + " (also merged & deduplicated for water completeness)",
            "full_url": r.get("full_url", ""),
            "downloaded_at": r.get("timestamp", ""),
            "mirror": r.get("mirror", ""),
            "status": r.get("status"),
        })
    return entries


def build_case(cdef, log):
    w, s, e, n = cdef["bbox"]
    bbox_m = m01.project_geom(box(w, s, e, n))
    bdata = load_raw(cdef["raw_building_tag"])
    buildings, raw_ways, closed_valid_all = parse_study_buildings(bdata, bbox_m)
    fb_h = assign_heights(buildings)
    water_geoms, water_infos, water_union = build_water_geometries(bbox_m)

    water_area_km2 = water_union.area / 1e6
    bbox_area_km2 = bbox_m.area / 1e6
    water_frac_pct = round(100.0 * water_area_km2 / bbox_area_km2, 2)
    holes_cnt = sum(i["n_holes"] for i in water_infos)
    holes_area_m2 = 0.0
    for p in water_geoms:
        for hole in p.interiors:
            holes_area_m2 += Polygon(hole).area

    cands, cand_info = select_candidates(buildings, water_union, bbox_m)
    demand, demand_info = build_demand_grid(buildings, water_union, bbox_m)
    hs_cnt, hs_pct, hs_stats = height_stats(buildings)
    n_b = len(buildings)
    n_height_tag = sum(1 for b in buildings if b["height_tag_m"] is not None)
    n_levels_tag = sum(1 for b in buildings if b["levels"] is not None)

    # Named water summaries (clipped pieces union by name)
    named_water = defaultdict(float)
    for pm, info in zip(water_geoms, water_infos):
        nm = info["name"] or (f"{info['water']}(unlabeled river)" if info["water"] == "river" else "其他未命名水体")
        named_water[nm] += pm.area / 1e6

    prov = get_osm_provenance(cdef, log)
    stats = {
        "raw_building_ways_returned": raw_ways,
        "closed_valid_polygons_all_returned": closed_valid_all,
        "buildings_count_study": n_b,
        "dropped_centroid_outside_bbox": closed_valid_all - n_b,
        "building_area_ge_100m2_count": sum(1 for b in buildings if b["area_m2"] >= 100.0),
        "building_area_ge_150m2_count": sum(1 for b in buildings if b["area_m2"] >= 150.0),
        "height_tag_nonempty_count": n_height_tag,
        "height_tag_nonempty_pct": round(100.0 * n_height_tag / n_b, 2),
        "levels_tag_nonempty_count": n_levels_tag,
        "levels_tag_nonempty_pct": round(100.0 * n_levels_tag / n_b, 2),
        "height_source_counts": hs_cnt,
        "height_source_pct": hs_pct,
        "fallback_height_m": fb_h,
        "height_m_stats": hs_stats,
        "water_area_km2": round(water_area_km2, 4),
        "water_fraction_pct": water_frac_pct,
        "water_export_outer_ring_count": len(water_geoms),
        "water_holes_count": holes_cnt,
        "water_holes_area_km2": round(holes_area_m2 / 1e6, 4),
        "named_water_area_km2_unmerged_overlap": {k: round(v, 4) for k, v in sorted(named_water.items(), key=lambda x: -x[1])[:8]},
        "candidate_count": len(cands),
        "demand_cell_count": len(demand),
        "demand_grid_total_centers_in_bbox": demand_info["grid_centers_total_in_bbox"],
        "demand_grid_removed_water": demand_info["grid_centers_removed_water"],
    }

    meta = {
        "case_name": cdef["name"],
        "case_role": cdef["case_role"],
        "selection_reason": cdef["selection_reason"],
        "bbox": {"west": w, "south": s, "east": e, "north": n, "crs": "EPSG:4326"},
        "bbox_wsen": [w, s, e, n],
        "initial_bbox_wsen": list(cdef["initial_bbox"]),
        "download_bbox_wsen": list(cdef["bbox"]),
        "bbox_area_km2": round(bbox_area_km2, 4),
        "study_feature_rule": "建筑按“外环闭合多边形在米制投影下有效、质心落在研究 bbox 内”保留整栋多边形（不切割建筑，保证屋顶几何完整）；边界外跨框建筑不纳入本区以避免跨区域重复计数。",
        "crs_geographic": "EPSG:4326 (lon/lat, degree)",
        "crs_projected": "local transverse Mercator (custom proj4, WGS84 datum)",
        "proj4": PROJ4,
        "origin_lonlat": list(ORIGIN_LONLAT),
        "z_ground_ref": 0.0,
        "terrain_and_altitude_assumption": (
            "教学平底局部地形假设：研究区内地面海拔统一取相对基准 z_ground_ref = 0 m（无地形起伏 DEM）。"
            "屋顶标高 z_roof_m = 建筑 height_m（相对局地地面基准的屋顶高度，单位 m）。"
            "考试/课程飞行高度 50—300 m 指飞行真高 AGL（相对地面高度 z_agl_m ∈ [50, 300] m）；"
            "因此航路相对局地地面基准的标高 = z_ground_ref + z_agl_m = 50—300 m，"
            "航路相对某建筑屋顶的净高 = z_agl_m - z_roof_m（须另加安全裕度，屋顶起降点 z_roof_m 本身不是 AGL）。"
        ),
        "height_rules": {
            "osm_height_tag": "存在合法 height 数值标签（解析如 '25 m'、'30'，合法范围 2—600 m）→ 直接取标签值 height_m，height_source='osm_height_tag'。",
            "levels_estimated": "无 height 但有合法 building:levels → height_m = 层数 × 默认层高 + 屋顶附加 0 m；层高：commercial/office/retail/public 取 3.6 m，apartments/residential/yes/缺省均按住宅取 3.0 m（明确标注的教学换算假设），height_source='levels_estimated'。",
            "fallback_assumed": f"两者皆无 → 取本研究区有 height 或 levels 依据建筑高度（osm_height_tag + levels_estimated）的中位数四舍五入整数 = {fb_h:.0f} m，height_source='fallback_assumed'（明确教学缺省值，非实测）。",
            "fallback_height_m": fb_h,
            "fallback_exceeds_70pct_warning": hs_pct["fallback_assumed"] > 70.0,
            "required_paper_wording_if_warning": "基于 OSM 轮廓与少量高度/层数标签加透明缺省规则的 2.5D 教学高度场（不得称为实测三维建筑高度场或实测三维风场边界）",
        },
        "water_handling": {
            "source_query": "way[\"natural\"=\"water\"] 与 relation[\"natural\"=\"water\"] 的 Overpass `out geom;` 结果（两探针 bbox 合并去重后裁剪到本区米制 bbox）。",
            "area_and_grid_rule": "水体面积占比与需求格剔除均使用含内环（岛屿孔洞）的完整 Shapely 多边形经 unary_union 合并后的真实几何；水体面积由米制多边形面积计算。",
            "export_rule": "features.water_polygons 为简化外环列表（Douglas-Peucker 容差 2 m，米制坐标，每环首尾闭合）。",
            "water_holes_count": holes_cnt,
            "water_holes_area_km2": round(holes_area_m2 / 1e6, 4),
        },
        "population_identity": "synthetic_weight_from_buildings",
        "population_weight_explanation": (
            "需求权重为合成教学权重，绝非真实人口普查或实测订单数据。WorldPop 中国 100 m GeoTIFF 全国分幅体积远大于 50 MB"
            "（本机虽有 tifffile 但无 rasterio），按任务约束未下载重型栅格；改用研究区内非水体建筑占地面积"
            "（按 100 m 格网裁剪累加）加 5% 均值底噪后乘固定种子 U(0.8,1.2) 随机扰动并均值归一化（均值=1.0）。"
            "详见 meta.population_identity 与 stats。"
        ),
        "candidate_rules": cand_info,
        "demand_grid_rules": demand_info,
        "simplify_tolerance_m": SIMPLIFY_TOL_M,
        "osm_attribution": "© OpenStreetMap contributors, ODbL 1.0",
        "osm_license": "ODbL 1.0 (https://opendatacommons.org/licenses/odbl/1.0/)；使用时须署名并保持衍生数据库相同方式共享或遵循 ODbL 条款。",
        "overpass_endpoint_used": "https://overpass-api.de/api/interpreter",
        "overpass_queries_and_downloads": prov,
        "generated_at": m01.now_iso(),
        "random_seed": SEED,
        "features_schema": {
            "buildings": "list of {id, osm_way_id, ring_m: [[x,y],...](米制外环,首尾闭合,已2m简化), area_m2, height_m, height_source, building_type, centroid_lon, centroid_lat}",
            "water_polygons": "list of metric exterior rings [[[x,y],...], ...]（米制，首尾闭合）",
            "candidates": "list of {id, lon, lat, x_m, y_m, z_roof_m, building_id, area_m2, height_source, roof_clearance_m}",
            "demand_cells": "list of {id, lon, lat, x_m, y_m, weight, building_footprint_m2}（weight 为合成需求权重，非真实人口）",
        },
        "stats": stats,
    }

    b_list = []
    for b in buildings:
        cx, cy = b["poly"].centroid.x, b["poly"].centroid.y
        clon, clat = TO_LL.transform(cx, cy)
        b_list.append({
            "id": b["id"],
            "osm_way_id": b["osm_way_id"],
            "ring_m": ring_coords(b["poly"]),
            "area_m2": round(b["area_m2"], 2),
            "height_m": round(b["height_m"], 2),
            "height_source": b["height_source"],
            "building_type": b["btype"],
            "centroid_lon": round(float(clon), 7),
            "centroid_lat": round(float(clat), 7),
        })

    # water_polygons: pure metric exterior ring list
    w_list = [ring_coords(g) for g in water_geoms if len(ring_coords(g)) >= 4]
    w_list = [r for r in w_list if len(r) >= 4]

    payload = {
        "meta": meta,
        "features": {
            "buildings": b_list,
            "water_polygons": w_list,
            "candidates": cands,
            "demand_cells": demand,
        },
    }
    return payload, buildings, water_geoms, water_infos, water_union, bbox_m


def plot_map_with_labels(cdef, buildings, water_geoms, water_infos, bbox_m, cands, demand, out_png):
    from matplotlib.patches import PathPatch
    from matplotlib.path import Path as MplPath

    x0, y0, x1, y1 = bbox_m.bounds
    dx_km = (x1 - x0) / 1000.0
    dy_km = (y1 - y0) / 1000.0

    fig = plt.figure(figsize=(6.22, 6.0))
    ax = fig.add_axes([0.10, 0.17, 0.87, 0.80])
    ax.set_facecolor("#f6f6f0")

    def add_poly_patch_km(poly, facecolor, edgecolor, lw, zorder, alpha=1.0):
        verts, codes = [], []
        for ring in [poly.exterior] + list(poly.interiors):
            coords = [((x - x0) / 1000.0, (y - y0) / 1000.0) for x, y in ring.coords]
            verts.extend(coords)
            codes.extend([MplPath.MOVETO] + [MplPath.LINETO] * (len(coords) - 2) + [MplPath.CLOSEPOLY])
        patch = PathPatch(MplPath(verts, codes), facecolor=facecolor, edgecolor=edgecolor,
                          linewidth=lw, zorder=zorder, alpha=alpha)
        ax.add_patch(patch)

    bins = [(0, 24, "#cdd8e3"), (24, 60, "#8fa7be"), (60, 1e6, "#4f6e8c")]
    for lo, hi, color in bins:
        for b in buildings:
            if lo <= b["height_m"] < hi:
                add_poly_patch_km(b["poly"], color, "#425466", 0.15, 3)
    for g in water_geoms:
        add_poly_patch_km(g, "#a9d8f0", "#5fa8d3", 0.4, 4, alpha=0.96)

    ax.add_patch(Rectangle((0, 0), dx_km, dy_km, fill=False, edgecolor="#222222", linewidth=0.9, zorder=5))

    dxs = [(d["x_m"] - x0) / 1000.0 for d in demand]
    dys = [(d["y_m"] - y0) / 1000.0 for d in demand]
    ax.scatter(dxs, dys, s=2.2, c="#d95f02", alpha=0.55, linewidths=0, zorder=5)

    cxs = [(c["x_m"] - x0) / 1000.0 for c in cands]
    cys = [(c["y_m"] - y0) / 1000.0 for c in cands]
    ax.scatter(cxs, cys, s=26, marker="^", facecolor="#ffe066", edgecolor="#1f1f1f", linewidth=0.7, zorder=7)

    # Water labels on large named pieces (light blue lakes & Yangtze river)
    labeled = []
    for g, info in zip(water_geoms, water_infos):
        if g.area < 8.0e4:  # skip pieces < 0.08 km2 to avoid clutter
            continue
        nm = info["name"]
        if not nm and info["water"] == "river" and g.area > 3.0e5:
            nm = "长江"
        if not nm or len(nm) > 6:
            continue
        try:
            pt = polylabel(g, tolerance=5.0)
        except Exception:
            pt = g.representative_point()
        px, py = (pt.x - x0) / 1000.0, (pt.y - y0) / 1000.0
        if px < 0.25 or px > dx_km - 0.25 or py < 0.25 or py > dy_km - 0.25:
            continue
        # avoid duplicate nearby labels of same name
        skip = False
        for lx, ly, lnm in labeled:
            if lnm == nm and (lx - px) ** 2 + (ly - py) ** 2 < 0.36:
                skip = True
        if skip:
            continue
        labeled.append((px, py, nm))
        ax.text(px, py, nm, ha="center", va="center", fontsize=7.5, color="#0d4f73", zorder=8,
                path_effects=[pe.withStroke(linewidth=2.2, foreground="#eaf6fd")])

    ax.set_xlim(-0.06, dx_km + 0.06)
    ax.set_ylim(-0.06, dy_km + 0.06)
    ax.set_aspect("equal", adjustable="box")
    ax.tick_params(axis="both", labelsize=7.5, length=2.5, width=0.6)
    ax.set_xlabel("相对研究区西南角东向距离 (km)", fontsize=7.5, labelpad=2)
    ax.set_ylabel("相对研究区西南角北向距离 (km)", fontsize=7.5, labelpad=2)
    for sp in ax.spines.values():
        sp.set_linewidth(0.6)

    nx_pos, ny_pos = dx_km - 0.30, dy_km - 0.78
    ax.annotate("", xy=(nx_pos, ny_pos + 0.52), xytext=(nx_pos, ny_pos),
                arrowprops=dict(arrowstyle="-|>", color="#111111", lw=1.2), zorder=9)
    ax.text(nx_pos, ny_pos + 0.56, "N", ha="center", va="bottom", fontsize=8, fontweight="bold",
            color="#111111", zorder=9, path_effects=[pe.withStroke(linewidth=2, foreground="white")])

    sb_x, sb_y, sb_len = 0.22, 0.20, 1.0
    ax.plot([sb_x, sb_x + sb_len], [sb_y, sb_y], color="#111111", lw=2.6, solid_capstyle="butt", zorder=9)
    ax.plot([sb_x, sb_x + sb_len], [sb_y, sb_y], color="white", lw=1.1, solid_capstyle="butt", zorder=10)
    for xx in (sb_x, sb_x + sb_len):
        ax.plot([xx, xx], [sb_y - 0.05, sb_y + 0.05], color="#111111", lw=0.9, zorder=10)
    ax.text(sb_x + sb_len / 2, sb_y + 0.07, "1 km", ha="center", va="bottom", fontsize=7.5,
            color="#111111", zorder=10, path_effects=[pe.withStroke(linewidth=2, foreground="white")])

    w_legend_label = "水体（长江、沙湖等）" if cdef["key"] == "c1" else "水体（东湖、庙湖等）"
    handles = [
        Patch(facecolor="#a9d8f0", edgecolor="#5fa8d3", label=w_legend_label),
        Patch(facecolor="#cdd8e3", edgecolor="#425466", linewidth=0.5, label="建筑 <24 m"),
        Patch(facecolor="#8fa7be", edgecolor="#425466", linewidth=0.5, label="建筑 24–60 m"),
        Patch(facecolor="#4f6e8c", edgecolor="#425466", linewidth=0.5, label="建筑 >60 m"),
        Line2D([0], [0], marker="^", color="none", markerfacecolor="#ffe066", markeredgecolor="#1f1f1f",
               markeredgewidth=0.7, markersize=6, label=f"候选屋顶起降点（{len(cands)}）"),
        Line2D([0], [0], marker="o", color="none", markerfacecolor="#d95f02", markersize=3, alpha=0.7,
               label=f"需求格中心（{len(demand)}）"),
    ]
    fig.legend(handles=handles, loc="lower center", bbox_to_anchor=(0.5, 0.015), ncol=3,
               fontsize=7.5, frameon=False, handlelength=1.4, columnspacing=1.2, labelspacing=0.55)
    fig.savefig(out_png, dpi=300)
    plt.close(fig)


if __name__ == "__main__":
    m01.ensure_water_probes()
    log = m01.load_log()
    summary_all = {}
    for cdef in CASE_DEFS:
        payload, buildings, water_geoms, water_infos, water_union, bbox_m = build_case(cdef, log)
        out_path = m01.OUT_DIR / cdef["out_json"]
        out_path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        size_mb = out_path.stat().st_size / (1024 * 1024)
        print(f"[SAVED] {out_path} ({size_mb:.2f} MB)")
        st = payload["meta"]["stats"]
        print(f"  {cdef['case_role']} {cdef['name']}: buildings={st['buildings_count_study']}, "
              f"water={st['water_area_km2']} km2 ({st['water_fraction_pct']}%), "
              f"candidates={st['candidate_count']}, demand={st['demand_cell_count']} "
              f"(removed water {st['demand_grid_removed_water']}), height_src_pct={st['height_source_pct']}, "
              f"fallback_h={st['fallback_height_m']}, water_holes={st['water_holes_count']} ({st['water_holes_area_km2']} km2)")

        # Map with labels
        png_name = "wuhan_study_area_map.png" if cdef["case_role"] == "main" else "wuhan_validation_area_map.png"
        png_path = m01.OUT_DIR / png_name
        plot_map_with_labels(cdef, buildings, water_geoms, water_infos, bbox_m,
                             payload["features"]["candidates"], payload["features"]["demand_cells"], png_path)
        print(f"[SAVED] {png_path}")
        summary_all[cdef["key"]] = {
            "meta": payload["meta"],
            "candidate_info": cdef,
        }

    (m01.OUT_DIR / "build_stats_summary.json").write_text(
        json.dumps(summary_all, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("ALL DONE OK")
