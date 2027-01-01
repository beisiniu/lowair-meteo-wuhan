# -*- coding: utf-8 -*-
"""Master experiment orchestrator: native platform evidence + parallel Monte Carlo window suite.

Usage:
  python -B scripts/run_full_experiments.py --pilot          # 1 job per block, sequential/pilot pool, separate ckpt dir
  python -B scripts/run_full_experiments.py --workers 8      # full run with checkpoint resume
"""
import sys, os, json, time, math, pickle, traceback
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor, as_completed

import os
BASE = Path(os.environ.get('METSIM_ROOT', str(Path(__file__).resolve().parents[2])))
for p in [BASE / 'met_deps', BASE / 'platform_src/src', BASE]:
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
sys.dont_write_bytecode = True


def build_jobs() -> list[dict]:
    import numpy as np
    import pandas as pd
    df = pd.read_csv(BASE / 'met_data/era5_2016_2025_hourly.csv', parse_dates=['time'])
    jobs = []

    # E_A: 100 non-overlapping 48h blocks in 2024 (all 00:00 BJT start), strict inside 2024
    origin24 = pd.Timestamp('2024-01-01 00:00:00')
    cand24 = [(origin24 + pd.Timedelta(hours=48 * k)).strftime('%Y-%m-%d %H:%M:%S') for k in range(182)]
    rng_a = np.random.default_rng(202401)
    pick_a = sorted(int(i) for i in rng_a.choice(len(cand24), size=100, replace=False))
    ea_jobs = []
    for wid, bi in enumerate(pick_a):
        j = {'block': 'E_A', 'role': 'main', 'window_id': wid, 't_start': cand24[bi],
             'release_h': 48, 'drain_h': 6, 'seed_order': int(100000 + wid)}
        j['job_key'] = f"E_A_{wid}"
        jobs.append(j)
        ea_jobs.append(j)

    # E_B: two 2024 freezing-rain episodes, continuous 168h release + 6h drain
    for pid, (ts, pname, sd) in enumerate([
        ('2024-02-01 00:00:00', 'FZ1_20240201', 20240201),
        ('2024-02-18 00:00:00', 'FZ2_20240218', 20240218),
    ]):
        j = {'block': 'E_B', 'role': 'main', 'window_id': pid, 't_start': ts, 'process_name': pname,
             'release_h': 168, 'drain_h': 6, 'seed_order': sd, 'job_key': f'E_B_{pid}'}
        jobs.append(j)

    # E_C: 6 most weather-variable 48h blocks (max swing of 6h rolling-mean u120 inside block), spaced >=7 days
    t24s = pd.to_datetime(df['time'])
    u120_arr = df['wind_speed_120m'].values.astype(float)
    roll6 = pd.Series(u120_arr).rolling(6, min_periods=6).mean().values
    scored = []
    for bi in range(len(cand24)):
        ts = pd.Timestamp(cand24[bi])
        i0 = int((ts - pd.Timestamp('2016-01-01 00:00:00')).total_seconds() // 3600)
        seg = roll6[i0:i0 + 48]
        seg = seg[np.isfinite(seg)]
        wide = u120_arr[i0 - 12:i0 + 25]
        wide = wide[np.isfinite(wide)]
        crosses8 = bool(len(wide) and wide.min() <= 8.0 <= wide.max())
        swing = float(seg.max() - seg.min()) if len(seg) else 0.0
        if crosses8:
            scored.append((swing, bi))
    scored.sort(key=lambda x: (-x[0], x[1]))
    chosen_c = []
    for swing, bi in scored:
        if all(abs(bi - b0) >= 84 for _, b0 in chosen_c):  # 84 blocks? bi index is 48h block index -> >=3 blocks = 144h >=6d; use >=4 (192h=8d)
            pass
    chosen_c = []
    for swing, bi in scored:
        if all(abs(bi - b0) >= 4 for _, b0 in chosen_c):
            chosen_c.append((swing, bi))
        if len(chosen_c) >= 6:
            break
    chosen_c.sort(key=lambda x: x[1])
    for wid, (swing, bi) in enumerate(chosen_c):
        j = {'block': 'E_C', 'role': 'main', 'window_id': wid, 't_start': cand24[bi],
             'release_h': 48, 'drain_h': 6, 'seed_order': int(303000 + wid), 'swing_u120_roll6_ms': round(swing, 3),
             'job_key': f'E_C_{wid}'}
        jobs.append(j)

    # E_D: 40 non-overlapping 48h blocks in 2025 (observation sparse year)
    origin25 = pd.Timestamp('2025-01-01 00:00:00')
    cand25 = [(origin25 + pd.Timedelta(hours=48 * k)).strftime('%Y-%m-%d %H:%M:%S') for k in range(180)]
    rng_d = np.random.default_rng(202501)
    pick_d = sorted(int(i) for i in rng_d.choice(len(cand25), size=40, replace=False))
    for wid, bi in enumerate(pick_d):
        j = {'block': 'E_D', 'role': 'main', 'window_id': wid, 't_start': cand25[bi],
             'release_h': 48, 'drain_h': 6, 'seed_order': int(405000 + wid), 'job_key': f'E_D_{wid}'}
        jobs.append(j)

    # E_E: cross-district validation on first 30 E_A windows (identical weather times & seed)
    for wid, src in enumerate(ea_jobs[:30]):
        j = {'block': 'E_E', 'role': 'validation', 'window_id': wid, 't_start': src['t_start'],
             'release_h': 48, 'drain_h': 6, 'seed_order': src['seed_order'], 'job_key': f'E_E_{wid}'}
        jobs.append(j)

    # E_F: K=4/8 sensitivity on first 24 E_A windows
    for wid, src in enumerate(ea_jobs[:24]):
        j = {'block': 'E_F', 'role': 'main', 'window_id': wid, 't_start': src['t_start'],
             'release_h': 48, 'drain_h': 6, 'seed_order': src['seed_order'], 'job_key': f'E_F_{wid}'}
        jobs.append(j)

    # C wind-window base results for 16-col mini charts come from E_C standard rows (block field distinguishes)
    order_prio = {'E_B': 0, 'E_A': 1, 'E_C': 2, 'E_D': 3, 'E_E': 4, 'E_F': 5}
    jobs.sort(key=lambda j: (order_prio.get(j['block'], 9), j.get('window_id', 0)))
    return jobs


def run_native_evidence() -> dict:
    """Source-code anchored native platform checks on real Wuhan routes and tasks (main process)."""
    import numpy as np
    import pandas as pd
    from met_ext.weather_loader import load_merged_weather, to_w_arrays
    from met_ext.experiment_harness import (
        load_case_context, assign_for_sites, build_opt_tables_and_div, build_network_for_plan,
        generate_poisson_tasks, make_sim_config, compute_preposition_for_window,
    )
    from met_ext.platform_objects import make_task_set, make_assignment
    from met_ext.risk_rules import FC30_REF, to_platform_aircraft
    from met_ext.sim_engine import run_dynamic_simulation
    from lowair.routing.time_model import leg_flight_time_s, ground_speed_mps, weather_feasible
    from lowair.simulation.engine import run_simulation
    from lowair.simulation.service import SimulationService
    from lowair.schemas import WeatherSnapshot
    from lowair.schemas.common import ErrorCode, EvidenceStatus

    ctx = load_case_context(BASE, 'main')
    sm = pickle.load(open(BASE / 'results/siting_models.pkl', 'rb'))
    idxs = sm['siting_K6']['M_robust']['selected_indices']
    sids = [sm['site_ids'][int(i)] for i in idxs]
    sol_base, assign_map = assign_for_sites(ctx, sids, 'NATIVE-EV')
    df = load_merged_weather(BASE)
    prepos_model = pickle.load(open(BASE / 'results/prepos_model.pkl', 'rb'))
    ac_cfg = to_platform_aircraft(FC30_REF, fleet_per_site=3)

    windows = [
        ('freeze_episode', '2024-02-03 10:00:00'),
        ('high_alt_wind', '2024-07-05 21:00:00'),
        ('normal_spring', '2024-04-10 00:00:00'),
    ]
    out = {'windows': [], 'typeerror_check': None, 'source_anchors': []}

    # Source anchors with strict verification of content
    anchors_spec = [
        ('platform_src/src/lowair/routing/time_model.py', 19, 29, 'cruise_speed_mps'),
        ('platform_src/src/lowair/normalize/weather.py', 84, 96, 'max(wind)'),
        ('platform_src/src/lowair/routing/service.py', 572, 576, 'context.weather_ok'),
        ('platform_src/src/lowair/simulation/engine.py', 444, 447, 'self._resolve(rec)'),
        ('platform_src/src/lowair/simulation/engine.py', 647, 650, 'rec.outbound_s = float(outbound.flight_s)'),
        ('platform_src/src/lowair/simulation/service.py', 47, 56, 'def simulate('),
    ]
    for rel, a, b, needle in anchors_spec:
        lines = (BASE / rel).read_text(encoding='utf-8').splitlines()
        seg = lines[a - 1:b]
        assert any(needle in ln for ln in seg), f'anchor needle {needle} missing at {rel}:{a}-{b}'
        out['source_anchors'].append({'file': rel, 'lines': f'{a}-{b}', 'code': [ln.rstrip() for ln in seg]})

    for wi, (label, ts_iso) in enumerate(windows):
        sub = df[(df['time'] >= pd.Timestamp(ts_iso)) & (df['time'] < pd.Timestamp(ts_iso) + pd.Timedelta(hours=10))].reset_index(drop=True)
        w_hourly = to_w_arrays(sub)
        pre_hold, _ = compute_preposition_for_window(sub, prepos_model)
        scenario_id = f'NATIVE_{label}'
        opt_tables, alt_div, w10 = build_opt_tables_and_div(ctx, assign_map, w_hourly, sub, pre_hold)
        net_dyn = build_network_for_plan(ctx, sol_base, opt_tables, scenario_id, scenario_ref_hour=0)
        tasks = generate_poisson_tasks(
            np.random.default_rng(9000 + wi), ctx, scenario_id, release_window_s=6 * 3600.0, due_window_s=3600.0,
            r_day_per_h=30.0, r_night_per_h=12.0, start_hour_bj=int(sub['time'].iloc[0].hour),
        )
        task_set = make_task_set(scenario_id, ctx['case_id'], tasks)
        sim_cfg = make_sim_config(6 * 3600.0, 10 * 3600.0, fleet_per_site=3, seed=wi)

        # Build native static network with snapshot u10 at window start (native WeatherSnapshot wind_speed_mps)
        u10_0 = float(sub['u10'].iloc[0])
        wsn = WeatherSnapshot(
            source='Open-Meteo ERA5 hourly u10 (snapshot)', model='ERA5', grid_lat=30.5, grid_lon=114.25,
            start_utc='2024-01-01T00:00:00Z', end_utc='2024-01-01T01:00:00Z',
            wind_speed_mps=u10_0, precipitation_mm=float(sub['precip'].iloc[0]), temperature_c=float(sub['t2m'].iloc[0]),
            evidence_status=EvidenceStatus.ASSUMED,
        )
        weather_ok_glob = bool(weather_feasible(ac_cfg, wsn))
        vg_plat = float(ground_speed_mps(ac_cfg, wsn))

        routes_nat = []
        edges_nat = []
        assigns_nat = []
        for (sid, cid), t in sorted(opt_tables.items()):
            r0 = t.default_idx
            rid = ctx['rid_by_cid'][cid]
            opts = ctx['route_lib'].get((sid, rid), [])
            opts_sorted = sorted(opts, key=lambda o: (0 if o['variant'] == 'z120_short' else (1 if o['variant'].startswith('z120') else 2), 0))
            # find option matching default variant name to get climb/descent
            o_def = next((o for o in opts if o['variant'] == t.variants[r0]), opts_sorted[0] if opts_sorted else None)
            if o_def is None:
                continue
            L = float(o_def['horizontal_m'])
            climb = float(o_def['climb_m'])
            desc = float(o_def['descent_m'])
            out_f = float(leg_flight_time_s(L, climb, desc, ac_cfg, vg_plat)) if vg_plat > 0 else 1e6
            ret_f = float(leg_flight_time_s(L, desc, climb, ac_cfg, vg_plat)) if vg_plat > 0 else 1e6
            deliv_s = float(ac_cfg.loading_s + out_f + ac_cfg.handover_s + t.last_leg_s)
            assigns_nat.append(make_assignment(cid, sid, deliv_s, ctx['w_by_cid'][cid]))
            from met_ext.platform_objects import _TEMPLATE_EDGE, _TEMPLATE_ROUTE
            polys = t.polys_xy[r0] if getattr(t, 'polys_xy', None) else [[0.0, 0.0], [1.0, 1.0]]
            pts = [[float(p[0]), float(p[1]), float(t.z_c[r0])] for p in polys]
            ro_id, rr_id = f'RO_{sid}_{cid}', f'RR_{sid}_{cid}'
            rcodes = [] if weather_ok_glob else [ErrorCode.WEATHER_LIMIT]
            edges_nat.append(_TEMPLATE_EDGE.model_copy(update={
                'candidate_id': sid, 'cell_id': cid, 'receiver_id': rid, 'outbound_id': ro_id, 'return_id': rr_id,
                'delivery_s_without_queue': deliv_s, 'sortie_flight_s': out_f + ret_f,
                'eligible': weather_ok_glob, 'reason_codes': rcodes,
            }))
            routes_nat.append(_TEMPLATE_ROUTE.model_copy(update={
                'route_id': ro_id, 'from_id': sid, 'to_id': cid, 'polyline_rd_nap': pts,
                'cruise_nap_m': float(t.z_c[r0]), 'horizontal_m': L, 'flight_s': out_f,
            }))
            routes_nat.append(_TEMPLATE_ROUTE.model_copy(update={
                'route_id': rr_id, 'from_id': cid, 'to_id': sid, 'polyline_rd_nap': list(reversed(pts)),
                'cruise_nap_m': float(t.z_c[r0]), 'horizontal_m': L, 'flight_s': ret_f,
            }))
        sol_nat = sol_base.model_copy(update={'assignments': assigns_nat})
        net_nat = net_dyn.model_copy(update={'routes': routes_nat, 'edges': edges_nat, 'input_hash': net_dyn.input_hash})

        # 1. Native engine on frozen scalar network
        res_nat = run_simulation(scenario_id, sol_nat, net_nat, task_set, sim_cfg, ac_cfg)
        m_nat = res_nat.metrics.model_dump(mode='json')
        # 2. Dynamic engine with S1 static global boolean release rule but real wind-triangle travel times
        _, extra_s1 = run_dynamic_simulation(scenario_id, sol_base, net_dyn, task_set, sim_cfg, ac_cfg, FC30_REF,
                                            opt_tables, w10, 'S1_platform_static', meteo_bin_s=600.0, static_snapshot_ok=weather_ok_glob)
        # 3. S3 closed loop under same real wind-triangle dynamics
        _, extra_s3 = run_dynamic_simulation(scenario_id, sol_base, net_dyn, task_set, sim_cfg, ac_cfg, FC30_REF,
                                            opt_tables, w10, 'S3_closed_loop', meteo_bin_s=600.0)

        # TypeError check for passing weather kwarg
        terr = None
        try:
            SimulationService().simulate(scenario_id, sol_nat, net_nat, task_set, sim_cfg, ac_cfg, weather=wsn)
        except TypeError as e:
            terr = str(e)
        except Exception as e:
            terr = f'{type(e).__name__}: {e}'
        if wi == 0:
            out['typeerror_check'] = terr

        def brief(m):
            return {k: m.get(k) for k in ('released', 'delivered', 'on_time', 'rejected', 'unfinished', 'completion_rate', 'on_time_rate', 'mean_delivery_s', 'p90_delivery_s') if k in m}

        from collections import Counter
        nat_reasons = dict(Counter(str(getattr(t, 'reason')) for t in res_nat.task_states if getattr(t, 'reason', None) is not None))
        out['windows'].append({
            'label': label, 'time_bj': ts_iso, 'n_tasks': len(tasks),
            'snapshot_u10_ms': round(u10_0, 3), 'snapshot_vg_platform_ms': round(vg_plat, 3),
            'native_weather_ok_global': weather_ok_glob,
            'max_wind_spec_ms': ac_cfg.max_wind_mps,
            'window_u120_max_ms': round(float(sub['u120'].max()), 2), 'window_u120_mean_ms': round(float(sub['u120'].mean()), 2),
            'window_fzra_hours': int((sub['fzra_cur'].fillna(0) > 0).sum()),
            'window_vis_min_m': float(sub['vis_m'].min()) if pd.notna(sub['vis_m'].min()) else None,
            'native_frozen_run_metrics': brief(m_nat), 'native_frozen_reasons': nat_reasons,
            'dynamic_S1_realwind_metrics': {k: extra_s1['metrics'].get(k) for k in ('delivered', 'on_time', 'rejected', 'completion_rate', 'mean_delivery_s')},
            'dynamic_S1_realwind_red_frac': extra_s1['airborne_exposure']['airborne_red_fraction_of_air_time'],
            'dynamic_S3_realwind_metrics': {k: extra_s3['metrics'].get(k) for k in ('delivered', 'on_time', 'rejected', 'completion_rate', 'mean_delivery_s')},
            'dynamic_S3_realwind_or_red_frac': extra_s3['airborne_exposure']['airborne_or_red_fraction_of_air_time'],
        })
    return out


def main():
    args = sys.argv[1:]
    pilot = '--pilot' in args
    only_blocks = None
    if '--only' in args:
        only_blocks = set(args[args.index('--only') + 1].split(','))
    workers = 4 if pilot else 8
    if '--workers' in args:
        workers = int(args[args.index('--workers') + 1])

    out_dir = BASE / 'results'
    out_dir.mkdir(parents=True, exist_ok=True)

    if '--assemble-only' in args:
        ckpt_dir = out_dir / 'exp_ckpt'
        assemble_final_outputs(ckpt_dir, build_jobs())
        return

    if not pilot and '--skip-native' not in args:
        t0 = time.perf_counter()
        ev = run_native_evidence()
        (out_dir / 'native_platform_evidence.json').write_text(json.dumps(ev, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'Native platform evidence saved ({time.perf_counter() - t0:.1f}s), typeerror={ev["typeerror_check"]}', flush=True)

    jobs = build_jobs()
    ckpt_dir = out_dir / ('exp_ckpt_pilot' if pilot else 'exp_ckpt')
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    if pilot:
        # clear pilot ckpts for a fresh clean pilot
        for f in ckpt_dir.glob('*.jsonl'):
            f.unlink()

    # Load completed job keys per block from ckpt
    done_by_block = {}
    for block in ['E_A', 'E_B', 'E_C', 'E_D', 'E_E', 'E_F']:
        f = ckpt_dir / f'{block}.jsonl'
        done = set()
        if f.exists():
            for line in f.read_text(encoding='utf-8').splitlines():
                if line.strip():
                    try:
                        done.add(json.loads(line)['job_key'])
                    except Exception:
                        pass
        done_by_block[block] = done

    if pilot:
        sel_jobs = []
        blocks_to_pilot = [b for b in ['E_A', 'E_B', 'E_C', 'E_D', 'E_E', 'E_F'] if (only_blocks is None or b in only_blocks)]
        for block in blocks_to_pilot:
            first = next(j for j in jobs if j['block'] == block and j['job_key'] not in done_by_block[block])
            sel_jobs.append(first)
    else:
        sel_jobs = [j for j in jobs if j['job_key'] not in done_by_block[j['block']] and (only_blocks is None or j['block'] in only_blocks)]

    print(f'Total jobs defined={len(jobs)}, to run now={len(sel_jobs)}, workers={workers}, pilot={pilot}', flush=True)
    t_start_all = time.perf_counter()
    files = {b: open(ckpt_dir / f'{b}.jsonl', 'a', encoding='utf-8') for b in done_by_block}

    from met_ext.exp_worker import init_worker, run_job
    n_done = 0
    with ProcessPoolExecutor(max_workers=workers, initializer=init_worker, initargs=(str(BASE),)) as pool:
        futs = {pool.submit(run_job, j): j for j in sel_jobs}
        for fut in as_completed(futs):
            j = futs[fut]
            b = j['block']
            try:
                res = fut.result()
                for sk in res.get('sankey', []):
                    sk['block'] = b
                    sk['role'] = j.get('role', 'main')
                rec = {'job_key': res['job_key'], 'job_meta': {k: j[k] for k in j if k != 'job_key'},
                       'summary': res['summary'], 'hourly': res['hourly'], 'sankey': res['sankey'], 'wall_s': res['wall_s']}
                files[b].write(json.dumps(rec, ensure_ascii=False, allow_nan=True) + '\n')
                files[b].flush()
                n_done += 1
                if n_done % 5 == 0 or pilot or b in ('E_B',):
                    el = time.perf_counter() - t_start_all
                    print(f'[{n_done}/{len(sel_jobs)}] {res["job_key"]} finished in {res["wall_s"]}s (elapsed {el:.0f}s)', flush=True)
            except Exception as e:
                print(f'JOB FAILED {j["job_key"]}: {e}\n{traceback.format_exc()}', flush=True)
    for f in files.values():
        f.close()
    print(f'ALL SUBMITTED JOBS FINISHED in {time.perf_counter() - t_start_all:.1f}s (done={n_done})', flush=True)

    if pilot:
        import pandas as pd
        for b in ['E_A', 'E_B', 'E_C', 'E_D', 'E_E', 'E_F']:
            f = ckpt_dir / f'{b}.jsonl'
            if f.exists():
                recs = [json.loads(x) for x in f.read_text(encoding='utf-8').splitlines() if x.strip()]
                df_s = pd.DataFrame([r for x in recs for r in x['summary']])
                df_s.to_csv(out_dir / f'pilot_{b}_summary.csv', index=False)
                print(b, 'summary rows:', len(df_s), 'cols:', len(df_s.columns), 'hourly rows:', sum(len(x['hourly']) for x in recs), 'sankey objs:', sum(len(x['sankey']) for x in recs))
        return

    assemble_final_outputs(ckpt_dir, jobs)


def assemble_final_outputs(ckpt_dir: Path, jobs: list[dict]):
    import numpy as np
    import pandas as pd
    out_dir = BASE / 'results'
    name_map = {
        'E_A': 'exp_E_A_2024_main.csv',
        'E_B': 'exp_E_B_freeze_summary.csv',
        'E_C': 'exp_E_C_snapshot_sens.csv',
        'E_D': 'exp_E_D_stress2025.csv',
        'E_E': 'exp_E_E_cross_district.csv',
        'E_F': 'exp_E_F_K_sens.csv',
    }
    sankey_agg = {}
    hourly_all = []
    job_meta_rows = []
    for b, fname in name_map.items():
        f = ckpt_dir / f'{b}.jsonl'
        if not f.exists():
            print('Missing ckpt for', b)
            continue
        recs = [json.loads(x) for x in f.read_text(encoding='utf-8').splitlines() if x.strip()]
        # deduplicate by job_key keeping last occurrence
        by_key = {r['job_key']: r for r in recs}
        recs = list(by_key.values())
        srows = [r for x in recs for r in x['summary']]
        df_s = pd.DataFrame(srows)
        df_s.to_csv(out_dir / fname, index=False)
        print(f'Saved {fname}: rows={len(df_s)}')
        for x in recs:
            jm = dict(x['job_meta'])
            jm['block'] = b
            job_meta_rows.append(jm)
        for x in recs:
            for h in x['hourly']:
                h2 = dict(h)
                h2['block'] = b
                h2['job_key'] = x['job_key']
                hourly_all.append(h2)
            for sk in x['sankey']:
                key = (sk.get('block', b), sk['siting_label'], sk['run_label'])
                if key not in sankey_agg:
                    sankey_agg[key] = {
                        'M1': np.zeros((3, 4), dtype=int), 'M2': np.zeros((4, 4), dtype=int),
                        'n_included': 0, 'n_skipped_unassigned': 0,
                        'c1_names': sk['c1_names'], 'c2_names': sk['c2_names'], 'c3_names': sk['c3_names'],
                    }
                acc = sankey_agg[key]
                acc['M1'] += np.array(sk['M1'])
                acc['M2'] += np.array(sk['M2'])
                acc['n_included'] += int(sk['n_included'])
                acc['n_skipped_unassigned'] += int(sk['n_skipped_unassigned'])

    if hourly_all:
        pd.DataFrame(hourly_all).to_csv(out_dir / 'exp_freeze_and_sample_hourly.csv', index=False)
        print('Saved exp_freeze_and_sample_hourly.csv rows=', len(hourly_all))
    pd.DataFrame(job_meta_rows).to_csv(out_dir / 'exp_jobs_manifest.csv', index=False)
    sk_out = []
    for (b, sl, rl), acc in sorted(sankey_agg.items()):
        M1 = acc['M1']; M2 = acc['M2']
        assert np.all(M1.sum(axis=0) == M2.sum(axis=1))
        sk_out.append({
            'block': b, 'siting_label': sl, 'run_label': rl,
            'M1': M1.tolist(), 'M2': M2.tolist(),
            'n_included': int(acc['n_included']), 'n_skipped_unassigned': int(acc['n_skipped_unassigned']),
            'c1_names': acc['c1_names'], 'c2_names': acc['c2_names'], 'c3_names': acc['c3_names'],
        })
    (out_dir / 'exp_sankey_summary.json').write_text(json.dumps(sk_out, ensure_ascii=False, indent=2), encoding='utf-8')
    print('Saved exp_sankey_summary.json entries=', len(sk_out))


if __name__ == '__main__':
    main()
