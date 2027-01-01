import os
# -*- coding: utf-8 -*-
"""Aggregate all experiment CSVs into paper_stats_bundle.json (single source of truth for prose & figures)."""
import sys, json, math
from pathlib import Path
import numpy as np
import pandas as pd
from scipy import stats

BASE = Path(os.environ.get('METSIM_ROOT', str(Path(__file__).resolve().parents[2])))
R = BASE / 'results'


def pstats(a_vals, b_vals):
    """Paired difference b - a with t-based 95% CI (drops NaN pairs jointly)."""
    a = np.asarray(a_vals, dtype=float)
    b = np.asarray(b_vals, dtype=float)
    ok = np.isfinite(a) & np.isfinite(b)
    a, b = a[ok], b[ok]
    n = len(a)
    if n == 0:
        return {'n': 0, 'mean_a': None, 'mean_b': None, 'diff': None, 'ci_lo': None, 'ci_hi': None, 'rel_pct': None}
    d = b - a
    md = float(np.mean(d))
    sd = float(np.std(d, ddof=1)) if n > 1 else 0.0
    tcrit = float(stats.t.ppf(0.975, n - 1)) if n > 1 else float('nan')
    hw = tcrit * sd / math.sqrt(n) if n > 1 else float('nan')
    ma, mb = float(np.mean(a)), float(np.mean(b))
    return {
        'n': int(n), 'mean_a': ma, 'mean_b': mb, 'diff': md,
        'ci_lo': md - hw, 'ci_hi': md + hw,
        'rel_pct': (100.0 * md / ma) if abs(ma) > 1e-12 else None,
        'sd_diff': sd, 'win_frac_b_gt_a': float(np.mean(d > 0)) if n > 0 else None,
    }


def pair_by_window(df_sub, siting, label_a, label_b, metric):
    d = df_sub[(df_sub['siting_label'] == siting) & (df_sub['env_tag'] == 'MA')]
    a = d[d['run_label'] == label_a].set_index('window_id')[metric]
    b = d[d['run_label'] == label_b].set_index('window_id')[metric]
    idx = a.index.intersection(b.index)
    return pstats(a.loc[idx].values, b.loc[idx].values)


def mean_row(df_sub, siting, run_label, metric, env_tag='MA'):
    d = df_sub[(df_sub['siting_label'] == siting) & (df_sub['run_label'] == run_label) & (df_sub['env_tag'] == env_tag)]
    v = pd.to_numeric(d[metric], errors='coerce').values.astype(float)
    v = v[np.isfinite(v)]
    return float(np.mean(v)) if len(v) else float('nan')


def summarize_row_stats(d):
    def m(col, scale=1.0):
        v = pd.to_numeric(d[col], errors='coerce').values.astype(float)
        v = v[np.isfinite(v)]
        return round(float(np.mean(v) * scale), 4) if len(v) else None
    def q(col, p, scale=1.0):
        v = pd.to_numeric(d[col], errors='coerce').values.astype(float)
        v = v[np.isfinite(v)]
        return round(float(np.percentile(v, p) * scale), 4) if len(v) else None
    on = pd.to_numeric(d['on_time_rate_released'], errors='coerce').values.astype(float)
    on = on[np.isfinite(on)]
    k_worst = max(1, int(math.ceil(0.1 * len(on)))) if len(on) else 1
    worst_dec = float(np.mean(np.sort(on)[:k_worst])) if len(on) else 0.0
    return {
        'n_windows': int(len(d)),
        'on_time_pct': m('on_time_rate_released', 100.0),
        'comp_pct': m('completion_rate', 100.0),
        'comp_p10': q('completion_rate', 10, 100.0), 'comp_p50': q('completion_rate', 50, 100.0), 'comp_p90': q('completion_rate', 90, 100.0),
        'on_time_p10': q('on_time_rate_released', 10, 100.0), 'on_time_p50': q('on_time_rate_released', 50, 100.0), 'on_time_p90': q('on_time_rate_released', 90, 100.0),
        'worst_decile_on_time_pct': round(100.0 * worst_dec, 4),
        'wcancel_pct': round(100.0 * float(np.sum(d['reject_weather_n']) / max(1, np.sum(d['released']))), 4),
        'mean_min': m('mean_delivery_s', 1.0 / 60.0), 'p90_min': m('p90_delivery_s', 1.0 / 60.0),
        'red_air_pct': m('airborne_red_frac', 100.0),
        'or_red_air_pct': m('airborne_or_red_frac', 100.0),
        'unobs_air_pct': m('airborne_unobserved_frac', 100.0),
        'div_abort_mean_n': m('diversion_abort_delivery_n'),
        'div_ret_mean_n': m('diversion_return_land_n'),
        'pretakeoff_sw_mean_n': m('pretakeoff_switch_n') if 'pretakeoff_switch_n' in d.columns else None,
        'requeue_pre_mean_n': m('requeue_precheck_n'),
        'n_orders_total': int(d['released'].sum()),
    }


def main():
    ea = pd.read_csv(R / 'exp_E_A_2024_main.csv')
    eb = pd.read_csv(R / 'exp_E_B_freeze_summary.csv')
    ec = pd.read_csv(R / 'exp_E_C_snapshot_sens.csv')
    ed = pd.read_csv(R / 'exp_E_D_stress2025.csv')
    ee = pd.read_csv(R / 'exp_E_E_cross_district.csv')
    ef = pd.read_csv(R / 'exp_E_F_K_sens.csv')
    sk_list = json.loads((R / 'exp_sankey_summary.json').read_text(encoding='utf-8'))
    sm = __import__('pickle').load(open(R / 'siting_models.pkl', 'rb'))
    site_ids = sm['site_ids']

    B = {}

    # 1. Core strategies under M_robust (E_A)
    core_labels = ['S0', 'S1_win', 'S1_day', 'S_wind10', 'S2', 'S3']
    ab_labels = ['S2_no_age', 'S3_no_div', 'S3_no_pre', 'S3_no_age', 'S3_fix120']
    ea_mr = ea[(ea['siting_label'] == 'M_robust') & (ea['env_tag'] == 'MA')]
    B['ea_core_M_robust'] = {rl: summarize_row_stats(ea_mr[ea_mr['run_label'] == rl]) for rl in core_labels}
    B['ea_ablation_M_robust'] = {rl: summarize_row_stats(ea_mr[ea_mr['run_label'] == rl]) for rl in ab_labels}

    # pairwise comparisons M_robust (S3 vs others, ablations vs S3)
    pw = {}
    for other in ['S0', 'S2']:
        pw[f'S3_vs_{other}'] = {m: pair_by_window(ea, 'M_robust', other, 'S3', m)
                                for m in ['on_time_rate_released', 'completion_rate', 'airborne_or_red_frac', 'airborne_red_frac', 'mean_delivery_s']}
    for ab in ab_labels + ['S2_no_age']:
        if ab not in B['ea_ablation_M_robust']:
            continue
        pw[f'S3_vs_{ab}'] = {m: pair_by_window(ea, 'M_robust', ab, 'S3', m)
                             for m in ['on_time_rate_released', 'completion_rate', 'airborne_or_red_frac', 'mean_delivery_s']}
    # S3 vs S2 under each siting model
    pw['S3_vs_S2_by_siting'] = {}
    for sl in ['M_static', 'M_mean', 'M_robust', 'M_greedy', 'M_rand1']:
        pw['S3_vs_S2_by_siting'][sl] = {m: pair_by_window(ea, sl, 'S2', 'S3', m)
                                        for m in ['on_time_rate_released', 'completion_rate', 'airborne_or_red_frac']}
    B['pairwise_E_A'] = pw

    # Siting comparison under S3 & S2 (E_A), K sensitivity
    B['ea_siting_under'] = {}
    for sl in ['M_static', 'M_mean', 'M_robust', 'M_greedy', 'M_rand1']:
        B['ea_siting_under'][sl] = {}
        for rl in ['S0', 'S1_day', 'S1_win', 'S_wind10', 'S2', 'S3']:
            B['ea_siting_under'][sl][rl] = summarize_row_stats(ea[(ea['siting_label'] == sl) & (ea['run_label'] == rl) & (ea['env_tag'] == 'MA')])
    B['pairwise_siting_E_A'] = {
        'robust_vs_mean_S3': {m: pair_by_window(ea.assign(run_label=ea['run_label']), 'M_robust', 'S3', 'S3', m) for m in []}
    }
    # custom cross-siting pairing by window_id
    def cross_site_pair(site_a, run_a, site_b, run_b, metric):
        da = ea[(ea['siting_label'] == site_a) & (ea['run_label'] == run_a) & (ea['env_tag'] == 'MA')].set_index('window_id')[metric]
        db = ea[(ea['siting_label'] == site_b) & (ea['run_label'] == run_b) & (ea['env_tag'] == 'MA')].set_index('window_id')[metric]
        idx = da.index.intersection(db.index)
        return pstats(da.loc[idx].values, db.loc[idx].values)

    B['pairwise_siting_E_A'] = {
        'robust_vs_mean_S3': {m: cross_site_pair('M_mean', 'S3', 'M_robust', 'S3', m) for m in ['on_time_rate_released', 'completion_rate', 'airborne_or_red_frac']},
        'robust_vs_static_S3': {m: cross_site_pair('M_static', 'S3', 'M_robust', 'S3', m) for m in ['on_time_rate_released', 'completion_rate', 'airborne_or_red_frac']},
        'mean_vs_static_S3': {m: cross_site_pair('M_static', 'S3', 'M_mean', 'S3', m) for m in ['on_time_rate_released', 'completion_rate', 'airborne_or_red_frac']},
        'robust_vs_random_S3': {m: cross_site_pair('M_rand1', 'S3', 'M_robust', 'S3', m) for m in ['on_time_rate_released', 'completion_rate']},
        'robust_vs_greedy_S3': {m: cross_site_pair('M_greedy', 'S3', 'M_robust', 'S3', m) for m in ['on_time_rate_released', 'completion_rate']},
    }

    # 2x2 factorial: siting {M_static, M_robust} x operation {S1_day, S3}
    f = {}
    for s_name in ['M_static', 'M_robust']:
        f[s_name] = {
            'S1_day': summarize_row_stats(ea[(ea['siting_label'] == s_name) & (ea['run_label'] == 'S1_day') & (ea['env_tag'] == 'MA')]),
            'S3': summarize_row_stats(ea[(ea['siting_label'] == s_name) & (ea['run_label'] == 'S3') & (ea['env_tag'] == 'MA')]),
        }
    on00 = f['M_static']['S1_day']['on_time_pct']
    on01 = f['M_static']['S3']['on_time_pct']
    on10 = f['M_robust']['S1_day']['on_time_pct']
    on11 = f['M_robust']['S3']['on_time_pct']
    B['factorial_2x2'] = {
        'cells_on_time_pct': [[on00, on01], [on10, on11]],
        'siting_main_effect_at_S3': on11 - on01,
        'siting_main_effect_at_S1': on10 - on00,
        'op_main_effect_at_M_robust': on11 - on10,
        'op_main_effect_at_M_static': on01 - on00,
        'interaction': (on11 - on10) - (on01 - on00),
    }

    # K sensitivity E_F
    B['ef_K_summary'] = {}
    for kk in (4, 8):
        B['ef_K_summary'][str(kk)] = {}
        for sl in ['M_static', 'M_mean', 'M_robust']:
            B['ef_K_summary'][str(kk)][sl] = {}
            for rl in ['S1_day', 'S2', 'S3']:
                sub = ef[(ef['K_sites'] == kk) & (ef['siting_label'] == sl) & (ef['run_label'] == rl)]
                B['ef_K_summary'][str(kk)][sl][rl] = summarize_row_stats(sub)

    # Aircraft comparison E_A light parcel
    B['aircraft_light'] = {}
    for et, rls in [('MA_light', ['S2', 'S3']), ('MB_small', ['S1_day', 'S2', 'S3'])]:
        B['aircraft_light'][et] = {}
        for rl in rls:
            sub = ea[(ea['env_tag'] == et) & (ea['run_label'] == rl)]
            B['aircraft_light'][et][rl] = summarize_row_stats(sub)

    # 2. E_B freeze episodes
    B['eb_episodes'] = {}
    for pname in sorted(eb['t_start'].unique().tolist()):
        # use window_id 0 / 1 distinction via t_start
        pass
    B['eb_episodes'] = {}
    for wid in sorted(eb['window_id'].unique().tolist()):
        subw = eb[eb['window_id'] == wid]
        ts0 = str(subw['t_start'].iloc[0])
        entry = {}
        for sl in ['M_static', 'M_mean', 'M_robust', 'M_greedy']:
            entry[sl] = {}
            for rl in sorted(subw['run_label'].unique().tolist()):
                d = subw[(subw['siting_label'] == sl) & (subw['run_label'] == rl)]
                if len(d):
                    entry[sl][rl] = summarize_row_stats(d)
        B['eb_episodes'][f'{int(wid)}_{ts0}'] = entry

    # 3. E_C snapshot sensitivity
    ec['is_scan_u10'] = ec['run_label'] == 'S1_snap_scan'
    ec['is_scan_u120'] = ec['run_label'] == 'S1_u120_snap_scan'
    ec_base = ec[ec['snap_offset_h'].isna()].copy()
    ec_u120 = ec[ec['is_scan_u120']].copy()
    ec_u10 = ec[ec['is_scan_u10']].copy()
    B['ec_summary'] = {
        'n_windows': int(ec['window_id'].nunique()),
        'u10_scan_bool_true_share': float(ec_u10['snap_bool_ok'].mean()) if len(ec_u10) else None,
        'u120_scan_bool_true_share': float(ec_u120['snap_bool_ok'].mean()) if len(ec_u120) else None,
        'u120_scan_comp_min_mean': float(ec_u120.groupby('window_id')['completion_rate'].min().mean()) if len(ec_u120) else None,
        'u120_scan_comp_max_mean': float(ec_u120.groupby('window_id')['completion_rate'].max().mean()) if len(ec_u120) else None,
        'u120_scan_comp_std_mean': float(ec_u120.groupby('window_id')['completion_rate'].std().mean()) if len(ec_u120) else None,
        'base_rows_by_label': {},
    }
    for sl in ['M_robust', 'M_static']:
        B['ec_summary']['base_rows_by_label'][sl] = {}
        for rl in ['S0', 'S1_day', 'S_wind10', 'S2', 'S3']:
            d = ec_base[(ec_base['siting_label'] == sl) & (ec_base['run_label'] == rl)]
            if len(d):
                B['ec_summary']['base_rows_by_label'][sl][rl] = summarize_row_stats(d)

    # 4. E_D 2025 observation stress
    B['ed_2025'] = {}
    for sl in ['M_robust', 'M_static']:
        B['ed_2025'][sl] = {}
        for rl in sorted(ed['run_label'].unique().tolist()):
            d = ed[(ed['siting_label'] == sl) & (ed['run_label'] == rl)]
            if len(d):
                B['ed_2025'][sl][rl] = summarize_row_stats(d)
    # context weather facts of E_D windows (deduplicate per window)
    edw = ed[ed['siting_label'] == 'M_robust'].drop_duplicates('window_id')
    B['ed_2025']['weather_context'] = {
        'n_windows': int(len(edw)),
        'stale60_frac_mean_pct': round(float(edw['stale60_frac'].mean()) * 100, 2),
        'stale_era5_bad_frac_mean_pct': round(float(edw['stale_era5_bad_frac'].mean()) * 100, 2),
        'stale_era5_bad_frac_p90_pct': round(float(edw['stale_era5_bad_frac'].quantile(0.9)) * 100, 2),
    }

    # 5. E_E cross-district validation
    B['ee_cross'] = {}
    for sl in ['M_static', 'M_mean', 'M_robust', 'M_greedy', 'M_rand1']:
        B['ee_cross'][sl] = {}
        for rl in sorted(ee['run_label'].unique().tolist()):
            d = ee[(ee['siting_label'] == sl) & (ee['run_label'] == rl)]
            if len(d):
                B['ee_cross'][sl][rl] = summarize_row_stats(d)
    def cross_pair_ee(sl, la, lb, metric):
        a = ee[(ee['siting_label'] == sl) & (ee['run_label'] == la)].set_index('window_id')[metric]
        b = ee[(ee['siting_label'] == sl) & (ee['run_label'] == lb)].set_index('window_id')[metric]
        idx = a.index.intersection(b.index)
        return pstats(a.loc[idx].values, b.loc[idx].values)
    B['ee_cross']['pair_S3_vs_S2_M_robust'] = {m: cross_pair_ee('M_robust', 'S2', 'S3', m)
                                               for m in ['on_time_rate_released', 'completion_rate', 'airborne_or_red_frac']}
    B['ee_cross']['weather_context'] = {
        'n_windows': int(ee['window_id'].nunique()),
        'mean_u120_mean': round(float(ee.drop_duplicates('window_id')['u120_mean'].mean()), 3),
    }

    # 6. Preposition predictor metrics (saved earlier)
    B['prepos_metrics'] = json.loads((R / 'results/prepos_metrics.json').read_text(encoding='utf-8')) if (R / 'results/prepos_metrics.json').exists() else json.loads((R / 'prepos_metrics.json').read_text(encoding='utf-8'))

    # 7. Siting surrogate matrices A_train for scenario matrix figure (G_s for K6 & K4/8 siting variants)
    mat = np.load(R / 'siting_scenario_matrices_train.npz')
    A_train = mat['A']  # (8, D, M)
    w_dem = mat['w_dem']
    def G_for_indices(idxs):
        out = []
        for s in range(A_train.shape[0]):
            g = sum(float(w_dem[d]) * max(float(A_train[s, d, j]) for j in idxs) for d in range(A_train.shape[1]))
            out.append(round(100.0 * g, 3))
        return out
    scen_cells_rows = []
    for sl in ['M_static', 'M_mean', 'M_robust', 'M_greedy']:
        entry = sm['siting_K6'][sl]
        idxs = entry if isinstance(entry, list) else entry['selected_indices']
        scen_cells_rows.append({'label': sl, 'group': 'K=6 主选址方案', 'cells': G_for_indices(idxs), 'sites': [site_ids[i] for i in idxs], 'indices': idxs})
    rand1_idxs = sm['siting_K6']['M_random_sets'][0]
    scen_cells_rows.append({'label': 'M_rand1', 'group': 'K=6 主选址方案', 'cells': G_for_indices(rand1_idxs), 'sites': [site_ids[i] for i in rand1_idxs], 'indices': rand1_idxs})
    for kk in (4, 8):
        for sl in ['M_static', 'M_mean', 'M_robust']:
            idxs = sm['k_sens'][str(kk)][sl]
            scen_cells_rows.append({'label': f'K{kk}-{sl}', 'group': f'K={kk} 敏感性选址', 'cells': G_for_indices(idxs), 'sites': [site_ids[i] for i in idxs], 'indices': idxs})
    B['scenario_matrix_cells'] = scen_cells_rows

    # Bridge decomposition S1_day -> S2 -> S3 per siting model for figure 4 (on_time_pct point differences)
    bridge = []
    for item in scen_cells_rows:
        # map K4/K8 labels to K=6 siting if not present in E_A; for K4/K8 use ef summary
        lbl = item['label']
        if lbl in B['ea_siting_under']:
            v1 = B['ea_siting_under'][lbl]['S1_day']['on_time_pct']
            v2 = B['ea_siting_under'][lbl]['S2']['on_time_pct']
            v3 = B['ea_siting_under'][lbl]['S3']['on_time_pct']
            comp_s1 = B['ea_siting_under'][lbl]['S1_day']['comp_pct']
            comp_s3 = B['ea_siting_under'][lbl]['S3']['comp_pct']
            comp_s2 = B['ea_siting_under'][lbl]['S2']['comp_pct']
        else:
            kk = lbl[1]
            sl = lbl[3:]
            d4 = ef[ef['K_sites'] == int(kk)]
            def ms_(rl):
                dd = d4[(d4['siting_label'] == sl) & (d4['run_label'] == rl)]
                return summarize_row_stats(dd)['on_time_pct']
            # S2 & S1_day in ef: S1_day present, S2 present, S3 present
            v1 = ms_('S1_day'); v2 = ms_('S2'); v3 = ms_('S3')
            comp_s1 = summarize_row_stats(d4[(d4['siting_label'] == sl) & (d4['run_label'] == 'S1_day')])['comp_pct']
            comp_s3 = summarize_row_stats(d4[(d4['siting_label'] == sl) & (d4['run_label'] == 'S3')])['comp_pct']
            comp_s2 = summarize_row_stats(d4[(d4['siting_label'] == sl) & (d4['run_label'] == 'S2')])['comp_pct']
        item['bridge_on_time'] = [round(v1, 3), round(v2 - v1, 3), round(v3 - v2, 3), round(v3, 3)]
        item['bridge_comp'] = [round(comp_s1, 3), round(comp_s2 - comp_s1, 3), round(comp_s3 - comp_s2, 3), round(comp_s3, 3)]

    # 8. Sankey summaries lookup
    sk_sel = {}
    for item in sk_list:
        if item['block'] == 'E_A' and item['siting_label'] == 'M_robust':
            sk_sel[item['run_label']] = item
    B['sankey_E_A_M_robust'] = sk_sel

    # 9. Monthly & special 16-column matrix for metric composite figure
    months = list(range(1, 13))
    def monthly_vals(sl, rl, et='MA'):
        out = []
        for m in months:
            sub = ea[(ea['siting_label'] == sl) & (ea['run_label'] == rl) & (ea['month'] == m) & (ea['env_tag'] == et)]
            out.append(summarize_row_stats(sub)['on_time_pct'] if len(sub) else 0.0)
        return out
    def eb_val(rl, sl='M_robust', metric='on_time_pct'):
        # average across two episodes (weight by tasks or simple mean of two episode summaries)
        vals = []
        for wid in sorted(eb['window_id'].unique().tolist()):
            sub = eb[(eb['window_id'] == wid) & (eb['siting_label'] == sl) & (eb['run_label'] == rl)]
            vals.append(summarize_row_stats(sub)[metric])
        return float(np.mean(vals)) if vals else 0.0
    def ec_val(rl, sl='M_robust'):
        sub = ec_base[(ec_base['siting_label'] == sl) & (ec_base['run_label'] == rl)]
        return summarize_row_stats(sub)['on_time_pct'] if len(sub) else 0.0
    def ed_val(rl, sl='M_robust'):
        sub = ed[(ed['siting_label'] == sl) & (ed['run_label'] == rl)]
        return summarize_row_stats(sub)['on_time_pct'] if len(sub) else 0.0

    # sample sizes (mean orders per window in k) for 16 columns
    def k_orders(sub, n_win):
        return round(float(sub['released'].sum()) / max(1, n_win) / 1000.0, 1)
    sample16 = []
    for m in months:
        sub = ea[(ea['month'] == m) & (ea['siting_label'] == 'M_robust') & (ea['run_label'] == 'S3') & (ea['env_tag'] == 'MA')]
        sample16.append(k_orders(sub, sub['window_id'].nunique()))
    for wid in sorted(eb['window_id'].unique().tolist()):
        sub = eb[(eb['window_id'] == wid) & (eb['siting_label'] == 'M_robust') & (eb['run_label'] == 'S3')]
        sample16.append(k_orders(sub, 1))
    sub_c = ec_base[(ec_base['siting_label'] == 'M_robust') & (ec_base['run_label'] == 'S3')]
    sample16.append(k_orders(sub_c, sub_c['window_id'].nunique()))
    sub_d = ed[(ed['siting_label'] == 'M_robust') & (ed['run_label'] == 'S3')]
    sample16.append(k_orders(sub_d, sub_d['window_id'].nunique()))
    B['mini16_samples_k'] = sample16

    def row16_for(sl, rl):
        return [round(v, 2) for v in (monthly_vals(sl, rl) + [eb_val(rl, sl), eb_val(rl, sl) if False else 0.0])]  # replaced below precisely
    def full16(sl, rl):
        v = monthly_vals(sl, rl)
        eb1 = summarize_row_stats(eb[(eb['window_id'] == 0) & (eb['siting_label'] == sl) & (eb['run_label'] == rl)])['on_time_pct'] if len(eb[(eb['window_id'] == 0) & (eb['siting_label'] == sl) & (eb['run_label'] == rl)]) else 0.0
        eb2 = summarize_row_stats(eb[(eb['window_id'] == 1) & (eb['siting_label'] == sl) & (eb['run_label'] == rl)])['on_time_pct'] if len(eb[(eb['window_id'] == 1) & (eb['siting_label'] == sl) & (eb['run_label'] == rl)]) else 0.0
        return [round(x, 2) for x in (v + [eb1, eb2, ec_val(rl, sl), ed_val(rl, sl)])]

    def or_red_of(sl, rl):
        sub = ea[(ea['siting_label'] == sl) & (ea['run_label'] == rl) & (ea['env_tag'] == 'MA')]
        return summarize_row_stats(sub)['or_red_air_pct']

    comp_specs = []
    # Group 1: core strategies under M_robust (base = S2 hourly gate, merge fully identical pairs)
    base_s2_ot = B['ea_core_M_robust']['S2']['on_time_pct']
    base_s2_or = or_red_of('M_robust', 'S2')
    for key_name, sl_rls, rl_show in [
        ('S0与单风', ['S0', 'S_wind10'], 'S0'),
        ('快照S1', ['S1_win', 'S1_day'], 'S1_day'),
        ('逐时S2', ['S2'], 'S2'),
        ('闭环S3', ['S3'], 'S3'),
    ]:
        nv = B['ea_core_M_robust'][rl_show]['on_time_pct']
        comp_specs.append({'name': key_name, 'group': '核心策略（基准：逐时门控 S2）', 'base': round(base_s2_ot, 2), 'new': round(nv, 2),
                           'v0': base_s2_or, 'v1': or_red_of('M_robust', rl_show), 'mini': full16('M_robust', rl_show), 'left_bar': rl_show == 'S3'})
    # Group 2: S3 ablations (base = full S3)
    base_s3 = B['ea_core_M_robust']['S3']['on_time_pct']
    base_s3_or = or_red_of('M_robust', 'S3')
    ab_names = {'S3_no_pre': '去预置', 'S3_no_div': '去备降', 'S3_no_age': '去龄期', 'S3_fix120': '限120m'}
    for rl in ['S3_no_pre', 'S3_no_div', 'S3_no_age', 'S3_fix120']:
        nv = B['ea_ablation_M_robust'][rl]['on_time_pct']
        comp_specs.append({'name': ab_names[rl], 'group': 'S3 模块消融（基准：完整闭环）', 'base': round(base_s3, 2), 'new': round(nv, 2),
                           'v0': base_s3_or, 'v1': or_red_of('M_robust', rl), 'mini': full16('M_robust', rl), 'left_bar': False})
    # Group 3: siting layouts under S3 (base = M_rand1 random siting)
    base_rand = B['ea_siting_under']['M_rand1']['S3']['on_time_pct']
    base_rand_or = or_red_of('M_rand1', 'S3')
    sit_names = {'M_static': 'M静风', 'M_mean': 'M期望', 'M_robust': 'M稳健', 'M_greedy': 'M贪心', 'M_rand1': 'M随机'}
    for sl in ['M_static', 'M_mean', 'M_robust', 'M_greedy', 'M_rand1']:
        nv = B['ea_siting_under'][sl]['S3']['on_time_pct']
        comp_specs.append({'name': sit_names[sl], 'group': '选址布局（S3运行，基准：随机选址）', 'base': round(base_rand, 2), 'new': round(nv, 2),
                           'v0': base_rand_or, 'v1': or_red_of(sl, 'S3'), 'mini': full16(sl, 'S3'), 'left_bar': sl == 'M_robust'})
    B['composite_rows'] = comp_specs

    # Save bundle
    (R / 'paper_stats_bundle.json').write_text(json.dumps(B, ensure_ascii=False, indent=2), encoding='utf-8')
    print('Saved paper_stats_bundle.json OK')

    # Compact console summary for main agent verification
    print('--- E_A M_robust core strategies ---')
    for rl in core_labels:
        s = B['ea_core_M_robust'][rl]
        print(f"{rl:10s} onT={s['on_time_pct']}% comp={s['comp_pct']}% wcan={s['wcancel_pct']}% mMin={s['mean_min']} red={s['red_air_pct']}% orRed={s['or_red_air_pct']}% worst10%onT={s['worst_decile_on_time_pct']}%")
    print('--- E_A M_robust ablations ---')
    for rl in ab_labels:
        s = B['ea_ablation_M_robust'][rl]
        print(f"{rl:12s} onT={s['on_time_pct']}% comp={s['comp_pct']}% orRed={s['or_red_air_pct']}% divA={s['div_abort_mean_n']} mMin={s['mean_min']}")
    print('2x2 factorial on_time:', B['factorial_2x2'])
    print('E_C summary:', {k: v for k, v in B['ec_summary'].items() if k != 'base_rows_by_label'})
    print('E_D weather context:', B['ed_2025']['weather_context'])
    print('E_E M_robust S2 vs S3:', B['ee_cross']['M_robust']['S2']['on_time_pct'], B['ee_cross']['M_robust']['S3']['on_time_pct'])
    print('sankey keys E_A M_robust:', list(B['sankey_E_A_M_robust'].keys()))


if __name__ == '__main__':
    main()
