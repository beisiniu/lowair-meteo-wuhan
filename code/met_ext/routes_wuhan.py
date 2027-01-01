# -*- coding: utf-8 -*-
"""Convert B's OSM Wuhan study-area bundles into platform schemas and precompute native route options.

Route geometries are computed by platform lowair's own build_spatial_model / build_graph / plan_route.
Building heights are 2.5D teaching heights (height_source explicit); demand weights are synthetic
relative weights derived from building footprints (NOT census population).
"""
import json
import time
import pickle
from pathlib import Path

import numpy as np
import pyproj
from shapely.geometry import Polygon, LineString

from lowair.schemas import (
    Building, DemandCell, RdGeometry, Site, RouteConfig, RoutePolicy,
    GeometryScreenStatus, PermissionStatus, EvidenceStatus,
)
from lowair.receivers.service import match_receivers_with_report, RoofFace
from lowair.routing.grid import build_spatial_model
from lowair.routing.graph import build_graph
from lowair.routing.planner import Endpoint, plan_route


VARIANTS = [
    # (name, cruise_nap_m AGL, policy, risk_lambda)
    ('z80_short', 80.0, RoutePolicy.SHORTEST, 0.0),
    ('z120_short', 120.0, RoutePolicy.SHORTEST, 0.0),
    ('z120_lowpop', 120.0, RoutePolicy.LOW_EXPOSURE, 8.0),
    ('z180_lowpop', 180.0, RoutePolicy.LOW_EXPOSURE, 5.0),
]


def build_wuhan_bundle(case_json_path: str | Path, max_receiver_dist_m: float = 150.0, grid_step_m: float = 25.0,
                       receiver_cruise_nap_m: float = 120.0):
    case = json.loads(Path(case_json_path).read_text(encoding='utf-8'))
    meta = case['meta']
    feats = case['features']
    tr = pyproj.Transformer.from_crs('EPSG:4326', meta['proj4'], always_xy=True)
    w, s, e, n = meta['bbox_wsen']
    corners = [tr.transform(x, y) for x, y in [(w, s), (e, s), (e, n), (w, n)]]
    xs = [c[0] for c in corners]; ys = [c[1] for c in corners]
    bbox = [float(min(xs)), float(min(ys)), float(max(xs)), float(max(ys))]

    cand_bld_ids = {c['building_id'] for c in feats['candidates']}
    blds = []
    for b in feats['buildings']:
        ring = b['ring_m']
        blds.append(Building(
            building_id=b['id'], footprint_rd=RdGeometry(type='Polygon', coordinates=[ring]),
            ground_nap_m=0.0, roof_max_nap_m=float(b['height_m']), source_year=2024,
            quality_flags=[b['height_source']], source_feature_id=str(b['osm_way_id']),
        ))

    weight_sum = sum(float(x['weight']) for x in feats['demand_cells'])
    scale = 100000.0 / weight_sum if weight_sum > 0 else 1.0
    cells_raw = []
    for dc in feats['demand_cells']:
        x, y, hw = float(dc['x_m']), float(dc['y_m']), 50.0
        wgt = float(dc['weight']) * scale
        cells_raw.append(DemandCell(
            cell_id=dc['id'],
            polygon_rd=RdGeometry(type='Polygon', coordinates=[[[x - hw, y - hw], [x + hw, y - hw], [x + hw, y + hw], [x - hw, y + hw], [x - hw, y - hw]]]),
            year=2024, population_count=wgt, housing_count=wgt * 0.4, demand_weight=wgt, receiver_id=None,
        ))

    rc = RouteConfig(grid_step_m=grid_step_m, cruise_nap_m=receiver_cruise_nap_m, vertical_clearance_m=8.0,
                     buffer_m=8.0, policy=RoutePolicy.SHORTEST, risk_lambda=0.0)
    faces = []
    for b in feats['buildings']:
        if b['id'] in cand_bld_ids:
            continue
        poly = Polygon(b['ring_m'])
        if not poly.is_valid or poly.area < 60.0:
            continue
        ring = b['ring_m']
        faces.append(RoofFace(
            roof_id='RROOF-' + b['id'], building_id=b['id'], polygon_xy_rd=RdGeometry(type='Polygon', coordinates=[ring]),
            vertices_xyz_nap=[[x, y, float(b['height_m'])] for x, y in ring],
            normal=[0.0, 0.0, 1.0], tilt_deg=0.0, usable_area_m2=float(b['area_m2']), source_geometry_lod='osm_2p5d_teaching',
        ))

    recs, mcells, rep = match_receivers_with_report(cells_raw, faces, max_distance_m=max_receiver_dist_m,
                                                   buildings=blds, route_config=rc)
    cands = []
    for c in feats['candidates']:
        cands.append(Site(
            site_id=c['id'], roof_id='ROOF-' + c['id'], building_id=c['building_id'],
            position_rd=[float(c['x_m']), float(c['y_m'])], roof_nap_m=float(c['z_roof_m']),
            usable_area_m2=float(c['area_m2']), geometry_screen_status=GeometryScreenStatus.PASSED,
            rejection_reasons=[], permission_status=PermissionStatus.UNKNOWN,
            capacity_assumed=None, cost_assumed=1000.0,
        ))

    water_polys = [Polygon(wp) for wp in feats['water_polygons'] if len(wp) >= 4 and Polygon(wp).is_valid]
    cell_polys = {dc.cell_id: __import__('shapely').geometry.shape({'type': 'Polygon', 'coordinates': dc.polygon_rd.coordinates}) for dc in mcells}

    return {
        'meta': meta, 'bbox_rd': bbox, 'buildings': blds, 'cells_raw': cells_raw,
        'cells': mcells, 'receivers': recs, 'candidates': cands,
        'water_polys': water_polys, 'cell_polys': cell_polys,
        'match_report_summary': {k: v for k, v in rep.items() if isinstance(v, (int, float, str))} if isinstance(rep, dict) else {},
        'proj4': meta['proj4'],
    }


def _build_pop_index(cell_polys, cells):
    import shapely
    polys = [cell_polys[c.cell_id] for c in cells]
    areas = np.array([max(p.area, 1e-9) for p in polys], dtype=float)
    w = np.array([float(c.demand_weight) for c in cells], dtype=float)
    tree = shapely.STRtree(polys)
    return (tree, polys, areas, w)

def _corridor_pop_proxy(poly_xy, index):
    ls = LineString(poly_xy)
    if ls.length < 1e-6:
        return 0.0
    corridor = ls.buffer(50.0, cap_style=2)
    tree, polys, areas, w = index
    idx = tree.query(corridor)
    tot = 0.0
    for i in idx:
        cp = polys[int(i)]
        inter = corridor.intersection(cp).area
        if inter > 0:
            tot += float(w[int(i)]) * (inter / areas[int(i)])
    return float(tot)


def build_route_library(bundle: dict, cache_path: str | Path, grid_step_m: float = 25.0,
                        variants=None, buffer_m: float = 8.0, clearance_m: float = 8.0):
    cache_path = Path(cache_path)
    if cache_path.exists():
        with open(cache_path, 'rb') as f:
            return pickle.load(f)

    variants = variants or VARIANTS
    blds, cells, cands, recs, bbox = bundle['buildings'], bundle['cells'], bundle['candidates'], bundle['receivers'], bundle['bbox_rd']
    cell_polys = bundle['cell_polys']
    recv_by_id = {r.receiver_id: r for r in recs}
    # Only matched receivers (receivers list already only contains matched roofs)
    pairs = [(s, r) for s in cands for r in recs]

    models_graphs = []
    for name, zc, policy, lam in variants:
        rc = RouteConfig(grid_step_m=grid_step_m, cruise_nap_m=zc, vertical_clearance_m=clearance_m,
                         buffer_m=buffer_m, policy=policy, risk_lambda=lam)
        model = build_spatial_model(blds, cells, bbox, rc, margin_m=10.0)
        graph = build_graph(model, policy, lam)
        models_graphs.append((name, zc, rc, model, graph))

    pop_index = _build_pop_index(cell_polys, cells)
    from shapely.ops import unary_union
    water_union = unary_union(bundle['water_polys']) if bundle['water_polys'] else Polygon()
    t0 = time.perf_counter()
    lib = {}
    n_ok_paths = 0
    for pi, (s, r) in enumerate(pairs):
        options = []
        seen_sig = set()
        for (name, zc, rc, model, graph) in models_graphs:
            src = Endpoint(s.site_id, s.position_rd[0], s.position_rd[1], s.roof_nap_m, s.building_id, 'site')
            sup = model.geometry.supporting_building(r.position_rd[0], r.position_rd[1], r.roof_nap_m, 0.5)
            tgt = Endpoint(r.receiver_id, r.position_rd[0], r.position_rd[1], r.roof_nap_m, sup, 'receiver')
            p = plan_route(model, graph, src, tgt)
            if not p.ok or not p.cruise_points or p.horizontal_m < 30.0:
                continue
            # cruise_points are horizontal cruise XY at cruise_nap_m
            poly = [(round(float(pt[0]), 1), round(float(pt[1]), 1)) for pt in p.cruise_points]
            # deduplicate near-identical geometry by signature of rounded midpoints + length
            sig = (round(p.horizontal_m / 15.0), tuple((round(x / 30.0), round(y / 30.0)) for x, y in poly[::max(1, len(poly)//6)]))
            if sig in seen_sig:
                continue
            seen_sig.add(sig)
            pop_proxy = _corridor_pop_proxy(poly, pop_index)
            ls = LineString(poly)
            over_w = ls.intersection(water_union).length if (ls.length > 0 and not water_union.is_empty) else 0.0
            over_w_frac = min(1.0, max(0.0, over_w / ls.length)) if ls.length > 0 else 0.0
            options.append({
                'variant': name, 'z_c': float(zc), 'poly_xy': poly,
                'horizontal_m': float(p.horizontal_m),
                'climb_m': float(p.climb_m), 'descent_m': float(p.descent_m),
                'pop_proxy': float(pop_proxy), 'over_water_frac': float(over_w_frac),
            })
            n_ok_paths += 1
        # Put z120_short option first as default shortest reference at 120m, fallback to shortest available
        if not options:
            # fallback to a direct 2-point line at 120 m only if unobstructed? Do NOT invent unverified obstacle-free line:
            lib[(s.site_id, r.receiver_id)] = []
        else:
            options.sort(key=lambda o: (0 if o['variant'] == 'z120_short' else (1 if o['variant'] == 'z120_lowpop' else 2), o['horizontal_m']))
            lib[(s.site_id, r.receiver_id)] = options
        if (pi + 1) % 1000 == 0:
            print(f'route pairs {pi+1}/{len(pairs)}, options so far {n_ok_paths}, elapsed {time.perf_counter()-t0:.1f}s', flush=True)

    payload = {
        'lib': lib, 'site_ids': [s.site_id for s in cands],
        'receiver_ids': [r.receiver_id for r in recs],
        'receiver_xy': {r.receiver_id: (float(r.position_rd[0]), float(r.position_rd[1])) for r in recs},
        'site_xy': {s.site_id: (float(s.position_rd[0]), float(s.position_rd[1])) for s in cands},
        'site_roof': {s.site_id: float(s.roof_nap_m) for s in cands},
        'receiver_roof': {r.receiver_id: float(r.roof_nap_m) for r in recs},
        'cell_to_receiver': {c.cell_id: c.receiver_id for c in cells},
        'wall_s': time.perf_counter() - t0,
        'grid_step_m': grid_step_m,
        'variants': [v[0] for v in variants],
    }
    with open(cache_path, 'wb') as f:
        pickle.dump(payload, f, protocol=pickle.HIGHEST_PROTOCOL)
    return payload
