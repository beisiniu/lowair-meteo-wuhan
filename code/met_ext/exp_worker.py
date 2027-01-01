# -*- coding: utf-8 -*-
"""Multiprocessing workers for meteorological siting/operation experiments.

Top-level functions only (Windows spawn safe). Heavy read-only data loaded once per worker process.
Each job is one weather window (or one sub-experiment window) returning plain dict/list records.
"""
from __future__ import annotations
import math
import os
import pickle
import time
from pathlib import Path

_G: dict = {}

CORE_RUNS = ['S0', 'S1_win', 'S1_day', 'S_wind10', 'S2', 'S3']
SITINGS_MAIN = ['M_static', 'M_mean', 'M_robust', 'M_greedy', 'M_rand1']


def _setup_sys_paths(base_str: str) -> Path:
    import sys
    sys.dont_write_bytecode = True
    BASE = Path(base_str)
    for p in (BASE / 'met_deps', BASE / 'platform_src/src', BASE):
        sp = str(p)
        if sp not in sys.path:
            sys.path.insert(0, sp)
    return BASE


def init_worker(base_str: str):
    os.environ['OMP_NUM_THREADS'] = '1'
    os.environ['MKL_NUM_THREADS'] = '1'
    os.environ['OPENBLAS_NUM_THREADS'] = '1'
    BASE = _setup_sys_paths(base_str)
    import numpy as np
    import pandas as pd
    from met_ext.weather_loader import load_merged_weather
    _G['BASE'] = BASE
    _G['np'] = np
    _G['pd'] = pd
    df = load_merged_weather(BASE)
    _G['df'] = df
    _G['t0_df'] = df['time'].iloc[0]
    _G['prepos_model'] = pickle.load(open(BASE / 'results/prepos_model.pkl', 'rb'))
    _G['ctx'] = {}
    _G['sm'] = {}
    _G['sol_assign_cache'] = {}


def _get_ctx(role: str):
    if role not in _G['ctx']:
        from met_ext.experiment_harness import load_case_context
        _G['ctx'][role] = load_case_context(_G['BASE'], role)
        # Simulation only needs candidates/receivers/cells; drop heavy footprint polygons from worker copy
        b = _G['ctx'][role]['bundle']
        b['buildings'] = []
        b['water_polys'] = []
        b['cell_polys'] = {}
    return _G['ctx'][role]


def _get_sm(role: str):
    if role not in _G['sm']:
        fn = 'siting_models.pkl' if role == 'main' else 'siting_models_validation.pkl'
        _G['sm'][role] = pickle.load(open(_G['BASE'] / 'results' / fn, 'rb'))
    return _G['sm'][role]


def _site_ids_for(role: str, siting_label: str, K: int | None = None) -> list[str]:
    ctx = _get_ctx(role)
    sm = _get_sm(role)
    all_ids = ctx['site_ids']
    if K is not None:
        idxs = sm['k_sens'][str(K)][siting_label]
    elif siting_label == 'M_rand1':
        sit = sm['siting_K6']
        idxs = sit['M_rand1'] if 'M_rand1' in sit else sit['M_random_sets'][0]
    else:
        entry = sm['siting_K6'][siting_label]
        idxs = entry if isinstance(entry, list) else entry['selected_indices']
    return [all_ids[int(i)] for i in idxs]


def _get_sol_assign(role: str, siting_label: str, K: int | None = None):
    key = (role, siting_label, K)
    if key not in _G['sol_assign_cache']:
        from met_ext.experiment_harness import assign_for_sites
        ctx = _get_ctx(role)
        sids = _site_ids_for(role, siting_label, K)
        sol, amap = assign_for_sites(ctx, sids, f'{role}_{siting_label}_K{K or 6}', tag=siting_label)
        _G['sol_assign_cache'][key] = (sol, amap, sids)
    return _G['sol_assign_cache'][key]


def _slice_weather(t_start_iso: str, n_hours: int):
    pd = _G['pd']
    np = _G['np']
    t_start = pd.Timestamp(t_start_iso)
    i0 = int((t_start - _G['t0_df']).total_seconds() // 3600)
    sub = _G['df'].iloc[i0:i0 + n_hours].reset_index(drop=True)
    assert len(sub) == n_hours, f'weather slice short: {len(sub)} != {n_hours}'
    diffs = sub['time'].diff().dropna()
    assert bool((diffs == pd.Timedelta(hours=1)).all()), 'non-contiguous hourly weather slice'
    return sub


def _special_kwargs_for(t_start_iso: str, horizon_s: float, env_spec) -> dict:
    pd = _G['pd']
    np = _G['np']
    t_start = pd.Timestamp(t_start_iso)
    i0 = int((t_start - _G['t0_df']).total_seconds() // 3600)
    u10_h0 = float(_G['df']['u10'].iloc[i0])
    s1_h0_bool = bool(np.isfinite(u10_h0) and u10_h0 <= float(env_spec.max_wind_mps))
    n_days = int(math.ceil(horizon_s / 86400.0))
    s1_daily_bools = []
    for d in range(n_days):
        # plan snapshot issued at previous-day 20:00 BJT (strictly before the day's 00:00 start)
        ts_snap = t_start + pd.Timedelta(hours=d * 24 - 4)
        isnap = int((ts_snap - _G['t0_df']).total_seconds() // 3600)
        uv = float(_G['df']['u10'].iloc[isnap])
        s1_daily_bools.append(bool(np.isfinite(uv) and uv <= float(env_spec.max_wind_mps)))
    return {'static_snapshot_ok': s1_h0_bool, 'hourly_static_ok': s1_daily_bools}


def _run_call(run_label: str) -> tuple[str, dict]:
    mapping = {
        'S0': ('S0_no_wx', {}),
        'S1_win': ('S1_platform_static', {'static_snapshot_ok': ('__static_h0__',)}),
        'S1_day': ('S1_daily_static', {'hourly_static_ok': ('__daily_list__',)}),
        'S_wind10': ('S_wind10_only', {}),
        'S2': ('S2_hourly_gate', {}),
        'S3': ('S3_closed_loop', {}),
        'S2_no_age': ('S2_hourly_gate', {'use_age_gate': False}),
        'S3_no_div': ('S3_no_diversion', {}),
        'S3_no_pre': ('S3_closed_loop', {'use_preposition_flag': False}),
        'S3_no_age': ('S3_closed_loop', {'use_age_gate': False}),
        'S3_fix120': ('S3_closed_loop', {'allowed_variants_set': {'z120_short', 'z120_lowpop'}}),
    }
    pol, kw_tpl = mapping[run_label]
    return pol, dict(kw_tpl)


def _resolve_kwargs(kw: dict, sp: dict) -> dict:
    out = {}
    for k, v in kw.items():
        if isinstance(v, tuple) and v and v[0] == '__static_h0__':
            out[k] = sp['static_snapshot_ok']
        elif isinstance(v, tuple) and v and v[0] == '__daily_list__':
            out[k] = sp['hourly_static_ok']
        else:
            out[k] = v
    return out


def _compute_sankey(res, extra: dict, sol_assign_map: dict, opt_tables: dict, due_window_s: float = 3600.0):
    """Task-level conservation matrices M1 (3x4) and M2 (4x4) on tasks with valid assignments."""
    np = _G['np']
    events_by_tid = {}
    for ev in res.events:
        val = getattr(ev.type, 'value', str(ev.type))
        tid = ev.task_id
        if tid is None:
            continue
        d = events_by_tid.setdefault(tid, {})
        if val == 'loading' and 'loading' not in d:
            d['loading'] = float(ev.time_s)
        elif val == 'delivered':
            d['delivered'] = float(ev.time_s)
    rec_opt = extra.get('rec_opt_by_task', {})
    M1 = np.zeros((3, 4), dtype=np.int64)
    M2 = np.zeros((4, 4), dtype=np.int64)
    n_included = 0
    n_skipped_unassigned = 0
    from lowair.schemas.common import TaskStatus
    for ts in res.task_states:
        cid = ts.cell_id
        if cid not in sol_assign_map:
            n_skipped_unassigned += 1
            continue
        sid = sol_assign_map[cid]
        t = opt_tables[(sid, cid)]
        b0 = min(int(ts.release_s // 600.0), t.level.shape[0] - 1)
        lv0 = int(t.level[b0, t.default_idx])
        c1 = 0 if lv0 <= 1 else (1 if lv0 == 2 else 2)
        evd = events_by_tid.get(ts.task_id, {})
        if 'loading' not in evd:
            c2 = 3  # never started ground loading -> never departed
        else:
            wait_s = evd['loading'] - float(ts.release_s)
            if wait_s > 600.0:
                c2 = 2  # queued more than 10 min before first loading
            else:
                r_exec = rec_opt.get(ts.task_id, t.default_idx)
                c2 = 0 if int(r_exec) == int(t.default_idx) else 1
        if 'delivered' in evd:
            c3 = 0 if float(evd['delivered']) <= float(ts.due_s) + 1e-6 else 1
        else:
            reason_s = str(getattr(ts, 'reason', ''))
            c3 = 2 if 'WEATHER' in reason_s else 3
        M1[c1, c2] += 1
        M2[c2, c3] += 1
        n_included += 1
    # assertions of conservation
    assert np.all(M1.sum(axis=0) == M2.sum(axis=1)), 'sankey middle conservation failed'
    return {
        'M1': M1.tolist(), 'M2': M2.tolist(), 'n_included': int(n_included),
        'n_skipped_unassigned': int(n_skipped_unassigned),
        'c1_names': ['释放时绿/黄级', '释放时橙级', '释放时红级'],
        'c2_names': ['默认航线直飞', '换廊道/高度直飞', '排队等待后起飞', '未起飞即取消/未完'],
        'c3_names': ['准时交付', '逾时交付', '气象原因取消', '其他原因未交付'],
    }


def _run_suite_for_plan(ctx, siting_label: str, K: int | None, run_labels: list[str],
                        t_start_iso: str, release_h: int, drain_h: int, task_set, sim_cfg,
                        w_hourly, pre_hold, sub, env_spec, scenario_id: str,
                        pt_cache: dict, collect_sankey_labels: tuple = (), hourly_labels: tuple = ()):
    from met_ext.experiment_harness import (
        build_opt_tables_and_div, build_network_for_plan, run_one_policy,
    )
    sol, assign_map, sids = _get_sol_assign(ctx['role'], siting_label, K)
    opt_tables, alt_div, w10 = build_opt_tables_and_div(
        ctx, assign_map, w_hourly, sub, pre_hold, env_spec=env_spec, pt_cache=pt_cache, cache_prefix=ctx['role']
    )
    net = build_network_for_plan(ctx, sol, opt_tables, scenario_id, scenario_ref_hour=0)
    sp = _special_kwargs_for(t_start_iso, sim_cfg.horizon_s, env_spec)
    out_rows = []
    hourly_out = []
    sankey_out = []
    base_meta = {
        'siting_label': siting_label, 'K_sites': len(sids), 'sites': ','.join(sids),
        'assigned_cells': len(assign_map), 'coverage_w_ratio': float(sol.coverage_metrics.coverage_ratio),
    }
    for rl in run_labels:
        pol, kw_tpl = _run_call(rl)
        kw = _resolve_kwargs(kw_tpl, sp)
        row, extra, res = run_one_policy(
            scenario_id, sol, net, task_set, sim_cfg, env_spec, opt_tables, alt_div,
            w10, pol, meteo_bin_s=600.0, max_hold_s=7200.0, **kw,
        )
        row.update(base_meta)
        row['run_label'] = rl
        row['policy_name'] = pol
        row['env_label'] = env_spec.name
        out_rows.append(row)
        if rl in hourly_labels:
            for hr in extra['hourly_rows']:
                hrow = dict(hr)
                hrow.update({'siting_label': siting_label, 'run_label': rl, 'env_label': env_spec.name})
                hourly_out.append(hrow)
        if rl in collect_sankey_labels:
            sk = _compute_sankey(res, extra, assign_map, opt_tables)
            sk.update({'siting_label': siting_label, 'run_label': rl})
            sankey_out.append(sk)
    return out_rows, hourly_out, sankey_out


def run_job(job: dict) -> dict:
    """Execute one job dict; returns {'summary': [...], 'hourly': [...], 'sankey': [...], 'extra': ...}."""
    t_w = time.perf_counter()
    np = _G['np']
    pd = _G['pd']
    from met_ext.weather_loader import to_w_arrays
    from met_ext.risk_rules import FC30_REF, SMALL_REF
    from met_ext.experiment_harness import (
        generate_poisson_tasks, make_sim_config, compute_preposition_for_window,
    )
    from met_ext.platform_objects import make_task_set

    block = job['block']
    role = job.get('role', 'main')
    ctx = _get_ctx(role)
    t_start_iso = job['t_start']
    release_h = int(job.get('release_h', 48))
    drain_h = int(job.get('drain_h', 6))
    n_weather_h = release_h + drain_h
    sub = _slice_weather(t_start_iso, n_weather_h)
    t_start = pd.Timestamp(t_start_iso)
    start_hour_bj = int(t_start.hour)
    r_day = float(job.get('r_day', 30.0))
    r_night = float(job.get('r_night', 12.0))
    seed_order = int(job['seed_order'])
    rng = np.random.default_rng(seed_order)
    tasks = generate_poisson_tasks(
        rng, ctx, f'{block}_{job.get("window_id", 0)}', release_window_s=release_h * 3600.0,
        due_window_s=3600.0, r_day_per_h=r_day, r_night_per_h=r_night,
        mass_lo_kg=1.0, mass_hi_kg=8.0, start_hour_bj=start_hour_bj,
    )
    task_set = make_task_set(task_set_id_scenario(block, job), ctx['case_id'], tasks)
    scenario_id = task_set.scenario_id
    sim_cfg = make_sim_config(release_h * 3600.0, n_weather_h * 3600.0, fleet_per_site=3, seed=seed_order)
    w_hourly = to_w_arrays(sub)
    pre_hold, p_prob = compute_preposition_for_window(sub, _G['prepos_model'])

    # window weather summary features for context columns
    age = np.asarray(w_hourly['metar_age_min'], dtype=float)
    stale_mask = np.isnan(age) | (age > 60.0)
    # ERA5 wind/precip proxy of orange/red severity in stale hours (independent of METAR):
    era5_bad = (np.asarray(w_hourly['u120']) >= 8.0) | (np.asarray(w_hourly['precip']) >= 5.0) | (np.asarray(w_hourly['gust10']) >= 10.5)
    wmeta = {
        't_start': t_start_iso, 'month': int(t_start.month), 'window_id': job.get('window_id', -1),
        'seed_order': seed_order, 'n_tasks': len(tasks),
        'u120_mean': round(float(np.mean(w_hourly['u120'])), 3), 'u120_max': round(float(np.max(w_hourly['u120'])), 3),
        'u10_max': round(float(np.max(w_hourly['u10'])), 3), 'gust10_max': round(float(np.max(w_hourly['gust10'])), 3),
        'precip_sum': round(float(np.sum(w_hourly['precip'])), 2),
        'fzra_hours': int(np.sum(np.asarray(w_hourly['fzra']) > 0)),
        'vis_min_m': float(np.nanmin(w_hourly['vis_m'])) if np.isfinite(np.nanmin(w_hourly['vis_m'])) else -1.0,
        'stale60_frac': round(float(stale_mask.mean()), 4),
        'stale_era5_bad_frac': round(float((stale_mask & era5_bad).sum() / max(1, stale_mask.sum())), 4),
        'prepos_trigger_frac': round(float(pre_hold.mean()), 4),
    }

    summary_rows, hourly_rows, sankey_rows = [], [], []

    def tag_rows(rows, env_tag='MA', extra_tag=None):
        for r in rows:
            r.update(wmeta)
            r['block'] = block
            r['role'] = role
            r['env_tag'] = env_tag
            if extra_tag:
                r.update(extra_tag)

    if block == 'E_A':
        pt_cache = {}
        sitings = ['M_static', 'M_mean', 'M_robust', 'M_greedy', 'M_rand1']
        for sl in sitings:
            sk_lbl = ('S1_day', 'S_wind10', 'S2', 'S3') if (sl == 'M_robust' and job['window_id'] < 99999) else ()
            h_lbl = ()  # hourly saved for first 3 windows below separately
            rows, hout, skout = _run_suite_for_plan(
                ctx, sl, None, CORE_RUNS, t_start_iso, release_h, drain_h, task_set, sim_cfg,
                w_hourly, pre_hold, sub, FC30_REF, scenario_id, pt_cache,
                collect_sankey_labels=sk_lbl, hourly_labels=h_lbl,
            )
            tag_rows(rows, 'MA')
            summary_rows.extend(rows)
            if job['window_id'] < 3:
                for r2 in _run_hourly_only_extra(ctx, sl, ['S1_day', 'S3'], t_start_iso, release_h, drain_h, task_set, sim_cfg, w_hourly, pre_hold, sub, scenario_id, pt_cache):
                    r2.update(wmeta); r2['block'] = block; r2['role'] = role
                    hourly_rows.append(r2)
            sankey_rows.extend(skout)
        # M_robust ablations & no-age S2
        ab_rls = ['S2_no_age', 'S3_no_div', 'S3_no_pre', 'S3_no_age', 'S3_fix120']
        rows, _, _ = _run_suite_for_plan(
            ctx, 'M_robust', None, ab_rls, t_start_iso, release_h, drain_h, task_set, sim_cfg,
            w_hourly, pre_hold, sub, FC30_REF, scenario_id, pt_cache,
        )
        tag_rows(rows, 'MA')
        summary_rows.extend(rows)
        # aircraft comparison on light parcel task stream (same release/cell/due, mass 0.3-2.0 kg)
        tasks_l = generate_poisson_tasks(
            np.random.default_rng(seed_order + 777), ctx, f'{block}_L_{job["window_id"]}', release_window_s=release_h * 3600.0,
            due_window_s=3600.0, r_day_per_h=r_day, r_night_per_h=r_night,
            mass_lo_kg=0.3, mass_hi_kg=2.0, start_hour_bj=start_hour_bj,
        )
        ts_l = make_task_set(scenario_id + '_L', ctx['case_id'], tasks_l)
        for env_spec, env_tag, rls in [(FC30_REF, 'MA_light', ['S2', 'S3']), (SMALL_REF, 'MB_small', ['S1_day', 'S2', 'S3'])]:
            rows, _, _ = _run_suite_for_plan(
                ctx, 'M_robust', None, rls, t_start_iso, release_h, drain_h, ts_l, sim_cfg,
                w_hourly, pre_hold, sub, env_spec, scenario_id + '_' + env_tag, pt_cache,
            )
            tag_rows(rows, env_tag, {'mass_regime': 'light_0.3_2.0kg'})
            summary_rows.extend(rows)

    elif block == 'E_B':
        # Continuous freeze-rain episode replay with hourly outputs and weather columns
        pt_cache = {}
        met_by_h = []
        for hh in range(n_weather_h):
            r_df = sub.iloc[hh]
            met_by_h.append({
                'met_u10': round(float(r_df['u10']), 2), 'met_u120': round(float(r_df['u120']), 2),
                'met_gust10': round(float(r_df['gust10']), 2), 'met_vis_m': float(r_df['vis_m']) if pd.notna(r_df['vis_m']) else None,
                'met_precip': round(float(r_df['precip']), 3), 'met_fzra': int(r_df['fzra_cur'] > 0) if pd.notna(r_df['fzra_cur']) else 0,
                'met_pl': int(r_df['pl_cur'] > 0) if pd.notna(r_df['pl_cur']) else 0,
                'met_ts': int(r_df['ts_cur'] > 0) if pd.notna(r_df['ts_cur']) else 0,
                'met_t_c': float(r_df['t_c']) if pd.notna(r_df['t_c']) else float(r_df['t2m']),
                'met_age_min': float(r_df['metar_age_min']) if pd.notna(r_df['metar_age_min']) else 9999.0,
            })
        sitings = ['M_static', 'M_mean', 'M_robust', 'M_greedy']
        for sl in sitings:
            rls = list(CORE_RUNS) + (['S2_no_age', 'S3_no_div', 'S3_no_pre', 'S3_no_age', 'S3_fix120'] if sl == 'M_robust' else [])
            rows, hout, skout = _run_suite_for_plan(
                ctx, sl, None, rls, t_start_iso, release_h, drain_h, task_set, sim_cfg,
                w_hourly, pre_hold, sub, FC30_REF, scenario_id, pt_cache,
                collect_sankey_labels=(('S1_day', 'S2', 'S3') if sl == 'M_robust' else ()),
                hourly_labels=tuple(rls),
            )
            tag_rows(rows, 'MA')
            summary_rows.extend(rows)
            for hr in hout:
                hh = int(hr['hour'])
                if hh < len(met_by_h):
                    hr.update(met_by_h[hh])
                    hr['time_bj'] = str((t_start + pd.Timedelta(hours=hh)).strftime('%Y-%m-%d %H:%M'))
            hourly_rows.extend(hout)
            for sk in skout:
                sk['process'] = job.get('process_name', t_start_iso)
            sankey_rows.extend(skout)

    elif block == 'E_C':
        # Snapshot reference-time sensitivity: fixed window/order/siting, vary S1 snapshot timestamp offset (-12..+12 h)
        pt_cache = {}
        for sl in ('M_robust', 'M_static'):
            rows, _, _ = _run_suite_for_plan(
                ctx, sl, None, ['S0', 'S1_day', 'S_wind10', 'S2', 'S3'], t_start_iso, release_h, drain_h, task_set, sim_cfg,
                w_hourly, pre_hold, sub, FC30_REF, scenario_id, pt_cache,
            )
            tag_rows(rows, 'MA')
            for r in rows:
                r['snap_offset_h'] = None
                r['snap_u120_ms'] = None
            summary_rows.extend(rows)
            if sl != 'M_robust':
                continue
            sol, assign_map, sids = _get_sol_assign(ctx['role'], sl, None)
            from met_ext.experiment_harness import build_opt_tables_and_div, build_network_for_plan, run_one_policy
            opt_tables, alt_div, w10 = build_opt_tables_and_div(ctx, assign_map, w_hourly, sub, pre_hold, FC30_REF, pt_cache=pt_cache, cache_prefix='main')
            net = build_network_for_plan(ctx, sol, opt_tables, scenario_id, 0)
            u10_series = sub['u10'].values  # hourly window starting at t_start; offsets -12..+12 map via global df
            i0 = int((t_start - _G['t0_df']).total_seconds() // 3600)
            for off in range(-12, 25):
                u10_v = float(_G['df']['u10'].iloc[i0 + off])
                u120_v = float(_G['df']['u120'].iloc[i0 + off])
                snap_ok_u10 = bool(np.isfinite(u10_v) and u10_v <= float(FC30_REF.max_wind_mps))
                snap_ok_u120 = bool(np.isfinite(u120_v) and u120_v <= 8.0)
                for rlabel, sok in [('S1_snap_scan', snap_ok_u10), ('S1_u120_snap_scan', snap_ok_u120)]:
                    row, _, _ = run_one_policy(
                        scenario_id, sol, net, task_set, sim_cfg, FC30_REF, opt_tables, alt_div,
                        w10, 'S1_platform_static', meteo_bin_s=600.0, max_hold_s=7200.0, static_snapshot_ok=sok,
                    )
                    row.update(base_meta_for_siting(ctx, sl, sol, assign_map))
                    row.update(wmeta)
                    row.update({'block': block, 'role': role, 'env_tag': 'MA', 'run_label': rlabel,
                                'snap_offset_h': off, 'snap_u10_ms': round(u10_v, 3), 'snap_u120_ms': round(u120_v, 3), 'snap_bool_ok': sok})
                    summary_rows.append(row)

    elif block == 'E_D':
        # 2025 real observation-outage stress test (with/without age gating)
        pt_cache = {}
        for sl in ['M_robust', 'M_static']:
            rls = ['S0', 'S1_day', 'S_wind10', 'S2', 'S3', 'S2_no_age', 'S3_no_age']
            rows, _, _ = _run_suite_for_plan(
                ctx, sl, None, rls, t_start_iso, release_h, drain_h, task_set, sim_cfg,
                w_hourly, pre_hold, sub, FC30_REF, scenario_id, pt_cache,
            )
            tag_rows(rows, 'MA')
            summary_rows.extend(rows)

    elif block == 'E_E':
        # Cross-district transfer on validation case (Donghu-Guanggu), parameters unchanged
        pt_cache = {}
        sitings = ['M_static', 'M_mean', 'M_robust', 'M_greedy', 'M_rand1']
        for sl in sitings:
            rows, _, _ = _run_suite_for_plan(
                ctx, sl, None, CORE_RUNS, t_start_iso, release_h, drain_h, task_set, sim_cfg,
                w_hourly, pre_hold, sub, FC30_REF, scenario_id, pt_cache,
            )
            tag_rows(rows, 'MA')
            summary_rows.extend(rows)

    elif block == 'E_F':
        # Site-count K sensitivity (K=4, 8 vs K=6 in E_A), fleet per site constant 3
        pt_cache = {}
        for kk in (4, 8):
            for sl in ('M_static', 'M_mean', 'M_robust'):
                rows, _, _ = _run_suite_for_plan(
                    ctx, sl, kk, ['S1_day', 'S2', 'S3'], t_start_iso, release_h, drain_h, task_set, sim_cfg,
                    w_hourly, pre_hold, sub, FC30_REF, scenario_id, pt_cache,
                )
                tag_rows(rows, 'MA')
                summary_rows.extend(rows)

    return {
        'job_key': job.get('job_key', f'{block}_{job.get("window_id", 0)}'),
        'summary': summary_rows, 'hourly': hourly_rows, 'sankey': sankey_rows,
        'wall_s': round(time.perf_counter() - t_w, 2),
    }


def task_set_id_scenario(block: str, job: dict) -> str:
    return f'{block}_{job.get("window_id", 0)}_s{job.get("seed_order", 0)}'


def base_meta_for_siting(ctx, sl, sol, assign_map):
    from met_ext.risk_rules import FC30_REF
    sids = sol.selected_sites
    return {'siting_label': sl, 'K_sites': len(sids), 'sites': ','.join(sids),
            'assigned_cells': len(assign_map), 'coverage_w_ratio': float(sol.coverage_metrics.coverage_ratio),
            'env_label': FC30_REF.name, 'policy_name': 'S1_platform_static'}


def _run_hourly_only_extra(ctx, sl, rls, t_start_iso, release_h, drain_h, task_set, sim_cfg, w_hourly, pre_hold, sub, scenario_id, pt_cache):
    from met_ext.risk_rules import FC30_REF
    rows, hout, _ = _run_suite_for_plan(ctx, sl, None, rls, t_start_iso, release_h, drain_h, task_set, sim_cfg,
                                        w_hourly, pre_hold, sub, FC30_REF, scenario_id, pt_cache, hourly_labels=tuple(rls))
    return hout
