# -*- coding: utf-8 -*-
"""Reusable experiment assembly layer on top of lowair platform schemas and DynamicMeteoEngine."""
from __future__ import annotations
import math
import pickle
import time
from pathlib import Path

import numpy as np
import pandas as pd

from lowair.schemas import Assignment, SimulationConfig, Task
from lowair.schemas.common import ServiceMode

from .pair_table_builder import build_pair_opt_table
from .platform_objects import make_solution, make_network_from_opt_tables, make_task_set
from .risk_rules import FC30_REF, to_platform_aircraft
from .routes_wuhan import build_wuhan_bundle
from .sim_engine import run_dynamic_simulation

SIM_SEED_BASE = 20260101


def _cell_centroid(c) -> tuple[float, float]:
    ring = c.polygon_rd.coordinates[0]
    xs = [p[0] for p in ring[:-1]]
    ys = [p[1] for p in ring[:-1]]
    return (float(sum(xs) / len(xs)), float(sum(ys) / len(ys)))


def load_case_context(base_dir: str | Path, role: str = 'main') -> dict:
    base_dir = Path(base_dir)
    suffix = 'main' if role == 'main' else 'validation'
    bundle_cache = base_dir / 'work' / f'_cache_bundle_{suffix}.pkl'
    if bundle_cache.exists():
        with open(bundle_cache, 'rb') as f:
            bundle = pickle.load(f)
    else:
        bundle = build_wuhan_bundle(base_dir / 'work/B_wuhan_geo/output' / f'wuhan_{suffix}_case.json')
        with open(bundle_cache, 'wb') as f:
            pickle.dump(bundle, f, protocol=pickle.HIGHEST_PROTOCOL)
    route_pkl = base_dir / 'met_data/routes' / f'route_lib_{suffix}.pkl'
    with open(route_pkl, 'rb') as f:
        route_pack = pickle.load(f)

    service_cells = [c for c in bundle['cells'] if c.receiver_id is not None]
    service_cids = [c.cell_id for c in service_cells]
    w_by_cid = {c.cell_id: float(c.demand_weight) for c in bundle['cells']}
    # cross-check weight consistency between matched cells and raw cells
    raw_w = {c.cell_id: float(c.demand_weight) for c in bundle['cells_raw']}
    max_w_diff = max(abs(w_by_cid[k] - raw_w.get(k, w_by_cid[k])) for k in service_cids)
    assert max_w_diff < 1e-6, f'demand_weight changed by match: {max_w_diff}'
    cid_set = set(service_cids)
    w_raw_total = sum(raw_w.values())
    w_svc_total = sum(w_by_cid[k] for k in service_cids)

    cell_center = {c.cell_id: _cell_centroid(c) for c in bundle['cells']}
    rid_by_cid = {c.cell_id: c.receiver_id for c in bundle['cells']}
    receiver_xy = route_pack['receiver_xy']
    last_leg_s = {}
    for cid in service_cids:
        cx, cy = cell_center[cid]
        rx, ry = receiver_xy[rid_by_cid[cid]]
        last_leg_s[cid] = float(math.hypot(cx - rx, cy - ry) / 2.0)

    rec_pts = np.array(list(receiver_xy.values()), dtype=float)
    ctx = {
        'role': role, 'case_id': f'wuhan_{suffix}', 'bundle': bundle, 'route_lib': route_pack['lib'],
        'route_pack': route_pack, 'site_ids': list(route_pack['site_ids']),
        'site_roof': {k: float(v) for k, v in route_pack['site_roof'].items()},
        'receiver_roof': {k: float(v) for k, v in route_pack['receiver_roof'].items()},
        'receiver_xy': receiver_xy, 'receiver_pts_arr': rec_pts,
        'service_cids': service_cids, 'w_by_cid': w_by_cid, 'cell_center': cell_center,
        'rid_by_cid': rid_by_cid, 'last_leg_s': last_leg_s,
        'service_weight_frac': float(w_svc_total / w_raw_total) if w_raw_total > 0 else 1.0,
        'n_matched_cells': len(service_cids), 'n_raw_cells': len(bundle['cells_raw']),
        '_calm_deliv_cache': {},
    }
    w_arr = np.array([w_by_cid[cid] for cid in service_cids], dtype=float)
    ctx['service_prob'] = w_arr / w_arr.sum()
    return ctx


def calm_weather_dict(n_h: int = 1) -> dict:
    z = np.zeros(n_h)
    return {
        'u10': z + 0.5, 'u80': z + 0.6, 'u120': z + 0.8,
        'wd10': z + 180.0, 'wd80': z + 180.0, 'wd120': z + 180.0,
        'gust10': z + 0.5, 'precip': z, 'rain': z, 't2m': z + 20.0,
        'vis_m': z + 10000.0, 't_metar': z + 20.0, 'fzra': z, 'fzdz': z,
        'pl': z, 'ts': z, 'refzra': z, 'snow_flag': z,
        'fg': z, 'ra': z, 'cloud_min_agl_m': np.full(n_h, np.nan), 'cloud_bkn_agl_m': np.full(n_h, np.nan),
        'metar_age_min': z, 'trend_fzra': z,
    }


def calm_default_deliv_s(ctx: dict, sid: str, cid: str, env_spec=FC30_REF) -> float | None:
    key = (sid, cid, env_spec.name)
    cache = ctx['_calm_deliv_cache']
    if key in cache:
        return cache[key]
    rid = ctx['rid_by_cid'][cid]
    opts = ctx['route_lib'].get((sid, rid), [])
    if not opts:
        cache[key] = None
        return None
    t = build_pair_opt_table(opts, calm_weather_dict(1), ctx['site_roof'][sid], ctx['receiver_roof'][rid],
                             ctx['last_leg_s'][cid], env_spec, default_variant_prefix='z120_short')
    r0 = t.default_idx
    deliv = float(t.out_s[0, r0] + env_spec.loading_s + env_spec.handover_s + t.last_leg_s)
    cache[key] = deliv
    return deliv


def assign_for_sites(ctx: dict, selected_site_ids: list[str], scenario_id: str, tag: str = 'assign'):
    selected_site_ids = list(selected_site_ids)
    assign_map = {}
    assignments = []
    for cid in ctx['service_cids']:
        best_sid, best_d = None, float('inf')
        for s_idx, sid in enumerate(selected_site_ids):
            d = calm_default_deliv_s(ctx, sid, cid)
            if d is None:
                continue
            if d < best_d - 1e-9:
                best_d = d
                best_sid = sid
        if best_sid is not None:
            assign_map[cid] = best_sid
            assignments.append(Assignment(
                cell_id=cid, site_id=best_sid, service_mode=ServiceMode.FLIGHT,
                delivery_s_without_queue=float(best_d), weight=float(ctx['w_by_cid'][cid]),
            ))
    total_w = float(sum(ctx['w_by_cid'][cid] for cid in ctx['service_cids']))
    cov_w = float(sum(a.weight for a in assignments))
    sol = make_solution(
        scenario_id=scenario_id, selected_sites=selected_site_ids, assignments=assignments,
        total_weight=total_w, covered_weight=cov_w, k=len(selected_site_ids),
        solver_message='meteorological siting MILP + calm-time shortest feasible assignment',
        seed=SIM_SEED_BASE, objective={'milp_weighted_coverage': 1.0},
    )
    return sol, assign_map


def compute_preposition_for_window(df_window: pd.DataFrame, prepos_model: dict | None) -> tuple[np.ndarray, np.ndarray]:
    if prepos_model is None:
        n = len(df_window)
        return np.zeros(n, dtype=bool), np.zeros(n, dtype=float)
    from .prepos_model import predict_prepos_hold
    hold, prob = predict_prepos_hold(prepos_model, df_window)
    # First hour of a simulation window: warm-up 1h buffer -> do not pre-hold during first hour (avoid edge artifact)
    hold = np.asarray(hold, dtype=bool).copy()
    hold[0] = False
    return hold, prob


def build_opt_tables_and_div(ctx: dict, assign_map: dict, w_hourly: dict, df_window: pd.DataFrame,
                             pre_hold_hourly: np.ndarray | None, env_spec=FC30_REF, sub_hour_factor: int = 6,
                             pt_cache: dict | None = None, cache_prefix: str = '') -> tuple[dict, dict, dict]:
    from .weather_loader import interpolate_w_arrays
    # NOTE: pt_cache must be scoped to ONE window only (cached arrays depend on window weather).
    w10 = interpolate_w_arrays(w_hourly, factor=sub_hour_factor)
    H10 = len(w10['u120'])
    pre_hold_10 = np.repeat(np.asarray(pre_hold_hourly, dtype=bool), sub_hour_factor) if pre_hold_hourly is not None else None
    if pre_hold_10 is not None and len(pre_hold_10) != H10:
        pre_hold_10 = np.zeros(H10, dtype=bool) if len(pre_hold_10) == 0 else np.resize(pre_hold_10, H10)
    opt_tables = {}
    alt_div = {}
    rec_pts = ctx['receiver_pts_arr']
    for cid, sid in assign_map.items():
        rid = ctx['rid_by_cid'][cid]
        ckey = (cache_prefix, env_spec.name, sid, cid)
        if pt_cache is not None and ckey in pt_cache:
            t = pt_cache[ckey]
        else:
            opts = ctx['route_lib'].get((sid, rid), [])
            t = build_pair_opt_table(
                opts, w10, ctx['site_roof'][sid], ctx['receiver_roof'][rid], ctx['last_leg_s'][cid],
                env_spec, default_variant_prefix='z120_short', data_age_penalty_gate=True,
                preposition_fn=None,
            )
            if pt_cache is not None:
                pt_cache[ckey] = t
        # per-window pre_hold array (never mutated by engine)
        if pre_hold_10 is not None:
            t.pre_hold = np.repeat(pre_hold_10[:, None], t.level.shape[1], axis=1).astype(bool)
        else:
            t.pre_hold = np.zeros(t.level.shape, dtype=bool)
        opt_tables[(sid, cid)] = t
        for ri in range(len(t.z_c)):
            poly = np.asarray(t.polys_xy[ri], dtype=float)
            if len(poly) == 0:
                continue
            mid = poly[len(poly) // 2]
            d_min = float(np.min(np.hypot(rec_pts[:, 0] - mid[0], rec_pts[:, 1] - mid[1])))
            z_c = float(t.z_c[ri])
            div_s = max(25.0, d_min / 10.0 + z_c / 3.0 + 30.0)
            alt_div[(sid, cid, ri)] = np.column_stack([np.full(H10, div_s), np.full(H10, div_s)])
    return opt_tables, alt_div, w10


def build_network_for_plan(ctx: dict, sol, opt_tables: dict, scenario_id: str, scenario_ref_hour: int = 0):
    return make_network_from_opt_tables(scenario_id, ctx['case_id'], ctx['bundle'], sol, opt_tables, scenario_ref_hour)


def generate_poisson_tasks(rng: np.random.Generator, ctx: dict, scenario_id: str,
                           release_window_s: float = 48 * 3600.0, due_window_s: float = 3600.0,
                           r_day_per_h: float = 45.0, r_night_per_h: float = 18.0,
                           mass_lo_kg: float = 1.0, mass_hi_kg: float = 8.0,
                           start_hour_bj: int = 0, due_abs_fixed: float | None = None) -> list[Task]:
    lam_max = max(r_day_per_h, r_night_per_h)
    lam_max_s = lam_max / 3600.0
    times = []
    t = 0.0
    while True:
        t += float(rng.exponential(1.0 / lam_max_s))
        if t >= release_window_s:
            break
        hod = int(((start_hour_bj + t / 3600.0) % 24.0))
        lam_h = r_day_per_h if (7 <= hod < 22) else r_night_per_h
        if rng.uniform(0.0, 1.0) <= (lam_h / lam_max):
            times.append(t)
    n = len(times)
    cids = rng.choice(ctx['service_cids'], size=n, replace=True, p=ctx['service_prob'])
    masses = np.round(rng.uniform(mass_lo_kg, mass_hi_kg, size=n), 2)
    prios = rng.choice(np.array([1, 2, 3], dtype=int), size=n, replace=True, p=[0.5, 0.35, 0.15]).tolist()
    tasks = []
    for i in range(n):
        due = (due_abs_fixed if due_abs_fixed is not None else times[i] + due_window_s)
        tasks.append(Task(
            task_id=f'T{i:06d}', cell_id=str(cids[i]), quantity=1, volume_cm3=12000.0,
            mass_kg_assumed=float(masses[i]), release_s=round(float(times[i]), 3),
            due_s=float(due), priority=int(prios[i]),
        ))
    tasks.sort(key=lambda x: (x.release_s, x.task_id))
    return tasks


def make_sim_config(release_window_s: float, horizon_s: float, fleet_per_site: int = 3, seed: int = 0) -> SimulationConfig:
    return SimulationConfig(
        start_utc='2024-01-01T00:00:00Z', release_window_s=float(release_window_s), horizon_s=float(horizon_s),
        drain_queue=True, fleet_per_site=int(fleet_per_site), queue_policy='priority',
        late_policy='deliver_late', task_set_hash=None, seed=int(seed),
    )


def flatten_run_metrics(extra: dict, result) -> dict:
    m = result.metrics.model_dump(mode='json')
    ex = extra['airborne_exposure']
    rc = extra.get('reason_code_counts', {})
    def cnt_sub(sub):
        return int(sum(v for k, v in rc.items() if sub in str(k)))
    released = int(m['released'])
    delivered = int(m['delivered'])
    on_time = int(m['on_time'])
    rej = int(m['rejected'])
    unf = int(m.get('unfinished', max(0, released - delivered - rej)))
    return {
        'released': released, 'delivered': delivered, 'rejected': rej, 'unfinished': unf,
        'on_time': on_time, 'overdue_marked': int(m.get('overdue', m.get('overdue_count', 0)) or 0),
        'completion_rate': delivered / released if released else 0.0,
        'on_time_rate_released': on_time / released if released else 0.0,
        'on_time_given_delivered': on_time / delivered if delivered else 0.0,
        'reject_rate': rej / released if released else 0.0,
        'unfinished_rate': unf / released if released else 0.0,
        'reject_weather_n': cnt_sub('WEATHER'),
        'reject_sla_n': cnt_sub('SLA'),
        'reject_nopath_n': cnt_sub('NO_PATH') + cnt_sub('NO_RECEIVER'),
        'mean_delivery_s': float(m['mean_delivery_s']) if m.get('mean_delivery_s') is not None else float('nan'),
        'p90_delivery_s': float(m['p90_delivery_s']) if m.get('p90_delivery_s') is not None else float('nan'),
        'peak_queue': int(m.get('peak_queue', 0)),
        'diversion_abort_delivery_n': int(extra['diversion_abort_delivery_count']),
        'diversion_return_land_n': int(extra['diversion_return_land_count']),
        'requeue_precheck_n': int(extra['requeue_precheck_count']),
        'pretakeoff_switch_n': int(extra.get('pretakeoff_switch_count', 0)),
        'flight_sorties_audited': int(ex.get('flight_sorties_audited', 0)),
        'total_airborne_s': float(ex['total_airborne_s']),
        'airborne_red_s': float(ex['airborne_red_s']),
        'airborne_or_red_s': float(ex['airborne_orange_or_red_s']),
        'airborne_red_frac': float(ex['airborne_red_fraction_of_air_time']),
        'airborne_or_red_frac': float(ex['airborne_or_red_fraction_of_air_time']),
        'airborne_unobserved_s': float(ex.get('airborne_unobserved_s', 0.0)),
        'airborne_unobserved_frac': float(ex.get('airborne_unobserved_fraction_of_air_time', 0.0)),
        'sorties_red_n': int(ex['sorties_with_red_exposure']),
        'sorties_or_red_n': int(ex['sorties_with_or_red_exposure']),
        'sorties_unobserved_n': int(ex.get('sorties_with_unobserved', 0)),
        'sorties_red_frac': float(ex.get('sorties_red_fraction', 0.0)),
        'sorties_or_red_frac': float(ex.get('sorties_or_red_fraction', 0.0)),
        'sorties_unobserved_frac': float(ex.get('sorties_unobserved_fraction', 0.0)),
        'sim_wall_ms': float(extra['wall_ms']),
    }


def run_one_policy(scenario_id: str, sol, network, task_set, sim_cfg, env_spec, opt_tables, alt_div,
                   weather_arrays: dict, policy: str, meteo_bin_s: float = 600.0, **engine_kwargs) -> tuple[dict, dict, object]:
    if opt_tables:
        _any_t = next(iter(opt_tables.values()))
        assert len(weather_arrays['u10']) == _any_t.out_s.shape[0], (
            f"weather bin length {len(weather_arrays['u10'])} != PairOptTable H {_any_t.out_s.shape[0]}"
        )
    aircraft_cfg = to_platform_aircraft(env_spec, fleet_per_site=sim_cfg.fleet_per_site)
    res, extra = run_dynamic_simulation(
        scenario_id, sol, network, task_set, sim_cfg, aircraft_cfg, env_spec, opt_tables,
        weather_arrays, policy, meteo_bin_s=meteo_bin_s, alt_diversion_s=alt_div, **engine_kwargs,
    )
    row = flatten_run_metrics(extra, res)
    row['policy'] = policy
    return row, extra, res
