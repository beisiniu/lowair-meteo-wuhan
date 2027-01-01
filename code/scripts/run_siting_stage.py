# -*- coding: utf-8 -*-
import os, sys, json, time, pickle, shutil
sys.stdout.reconfigure(encoding='utf-8')
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.cluster import KMeans

import os
BASE = Path(os.environ.get("METSIM_ROOT", str(Path(__file__).resolve().parents[2]))).resolve()
sys.path.insert(0, str(BASE / "code"))
lowair_src = os.environ.get("LOWAIR_SRC")
if lowair_src:
    sys.path.insert(0, str(Path(lowair_src).resolve()))
sys.dont_write_bytecode = True

# Public repo stores weather CSVs under data/; unmodified met_ext.weather_loader reads <root>/met_data/.
# Populate a local gitignored met_data/ view (and route cache dir) on first run.
_MET_SHIM = BASE / 'met_data'
(_MET_SHIM / 'routes').mkdir(parents=True, exist_ok=True)
for _sub, _fn in [('era5', 'era5_2016_2025_hourly.csv'), ('metar', 'metar_sim_causal_2016_2025_hourly.csv')]:
    _dst = _MET_SHIM / _fn
    if not _dst.exists():
        shutil.copy2(BASE / 'data' / _sub / _fn, _dst)
for _role in ('main', 'validation'):
    _rc = _MET_SHIM / 'routes' / f'route_lib_{_role}.pkl'
    _alt = BASE / 'route_libraries' / f'route_lib_{_role}.pkl'
    if not _rc.exists() and _alt.exists():
        shutil.copy2(_alt, _rc)

from met_ext.routes_wuhan import build_wuhan_bundle
from met_ext.weather_loader import load_merged_weather, to_w_arrays
from met_ext.scenarios import fit_weather_regimes, regime_table_rows, predict_regime_labels, sample_training_indices_per_regime
from met_ext.pair_table_builder import build_pair_opt_table
from met_ext.risk_rules import FC30_REF
from met_ext.siting_models import solve_siting_model, solve_greedy_coverage, solve_random_baseline

OUT = BASE / 'results'
OUT.mkdir(parents=True, exist_ok=True)

SLA_S = 900.0  # III simulation setting: 15 min delivery SLA (loading + outbound + handover + last_leg)
K_CLUSTERS_DEMAND = 36
PER_REGIME_HOURS = 200

print('Loading weather & bundle...', flush=True)
df = load_merged_weather(BASE)
train_df = df[df['time'] < pd.Timestamp('2022-01-01')].reset_index(drop=True)
val_df = df[(df['time'] >= pd.Timestamp('2022-01-01')) & (df['time'] < pd.Timestamp('2024-01-01'))].reset_index(drop=True)
test_df = df[(df['time'] >= pd.Timestamp('2024-01-01')) & (df['time'] < pd.Timestamp('2025-01-01'))].reset_index(drop=True)

reg = fit_weather_regimes(train_df, k_clusters=8, seed=42)
rdf = pd.DataFrame(regime_table_rows(reg))
rdf.to_csv(OUT / 'weather_regimes_train_table.csv', index=False, encoding='utf-8')

bundle = build_wuhan_bundle(BASE / 'data' / 'geo' / 'wuhan_main_case.json')
_rp = BASE / 'met_data/routes/route_lib_main.pkl'
if not _rp.exists():
    raise FileNotFoundError(f'{_rp} not found; run code/scripts/precompute_wuhan_routes.py first or extract release route bundles into met_data/routes/.')
with open(_rp, 'rb') as f:
    route_pack = pickle.load(f)
route_lib = route_pack['lib']
site_ids = route_pack['site_ids']
M = len(site_ids)

# Demand clusters on all demand cells (x,y from polygon ring mean)
import shapely
# Service demand scope: matched cells with non-null receiver_id (consistent MILP and simulation scope)
service_cells = [c for c in bundle['cells'] if c.receiver_id is not None]
rid_by_cid = {c.cell_id: c.receiver_id for c in bundle['cells']}
w_by_cid = {c.cell_id: float(c.demand_weight) for c in bundle['cells_raw']}
service_cids = [c.cell_id for c in service_cells]
cell_xy = np.array([cell_center[cid] if False else (sum(pt[0] for pt in c.polygon_rd.coordinates[0][:-1])/len(c.polygon_rd.coordinates[0][:-1]),
                                                    sum(pt[1] for pt in c.polygon_rd.coordinates[0][:-1])/len(c.polygon_rd.coordinates[0][:-1]))
                   for c in service_cells], dtype=float)
# cell_center map defined for all cells_raw
cell_center_all = {}
for c in bundle['cells_raw']:
    ring = c.polygon_rd.coordinates[0]
    xs = [pt[0] for pt in ring[:-1]]; ys = [pt[1] for pt in ring[:-1]]
    cell_center_all[c.cell_id] = (sum(xs)/len(xs), sum(ys)/len(ys))
cell_xy = np.array([cell_center_all[cid] for cid in service_cids], dtype=float)
cell_w = np.array([w_by_cid[cid] for cid in service_cids])
km_d = KMeans(n_clusters=K_CLUSTERS_DEMAND, n_init=10, random_state=42).fit(cell_xy, sample_weight=cell_w)
cl_labels_cells = km_d.labels_

D = K_CLUSTERS_DEMAND
w_cl_raw = np.array([cell_w[cl_labels_cells == d].sum() for d in range(D)])
rep_receiver = []
rep_cell_id = []
for d in range(D):
    idxs = np.where(cl_labels_cells == d)[0]
    best_k = max(idxs, key=lambda k: cell_w[k])
    rep_cell_id.append(service_cids[int(best_k)])
    rep_receiver.append(rid_by_cid[rep_cell_id[-1]])

site_roof = {s.site_id: float(s.roof_nap_m) for s in bundle['candidates']}
receiver_roof = {r.receiver_id: float(r.roof_nap_m) for r in bundle['receivers']}
receiver_xy = route_pack['receiver_xy']
site_by_id = {s.site_id: s for s in bundle['candidates']}

matched_weight_frac = float(sum(w_by_cid[cid] for cid in service_cids) / sum(w_by_cid.values()))
print(f'Service cells count={len(service_cids)}, weight frac={matched_weight_frac:.4f}', flush=True)

print('Computing scenario reachability matrices on training clusters...', flush=True)
sample_idx = sample_training_indices_per_regime(train_df, reg['labels'], per_regime=PER_REGIME_HOURS, seed=420)

def compute_matrices_for_hours(hour_indices_df: pd.DataFrame, cluster_labels_df: np.ndarray | None = None, sample_idx_map=None):
    """If sample_idx_map given: dict s -> global/positional indices into hour_indices_df slice."""
    A = np.zeros((8, D, M), dtype=float)
    T = np.zeros((8, D, M), dtype=float)
    # Precompute pair tables only for (site, rep_receiver) pairs: M*D unique pairs = 50*36 = 1800 pairs!
    for s in range(8):
        sub_w_df = hour_indices_df.iloc[sample_idx_map[s]].reset_index(drop=True)
        w = to_w_arrays(sub_w_df)
        n_h = len(w['u120'])
        for ji in range(M):
            sid = site_ids[ji]
            for d in range(D):
                rid = rep_receiver[d]
                opts = route_lib.get((sid, rid), [])
                if not opts:
                    T[s, d, ji] = 2.0 * SLA_S
                    continue
                # last_leg from rep_cell_center to receiver
                cid_rep = rep_cell_id[d]
                cx, cy = cell_center_all[cid_rep]
                rx, ry = receiver_xy[rid]
                import math
                last_leg_s = math.hypot(cx - rx, cy - ry) / 2.0
                t = build_pair_opt_table(opts, w, site_roof[sid], receiver_roof[rid], last_leg_s, FC30_REF,
                                         data_age_penalty_gate=True, default_variant_prefix='z120_short')
                # per hour: best pass time among gate_ok & energy_ok options; delivery_s = out + load + handover + last_leg
                best_deliv = np.full(n_h, np.inf)
                for h in range(n_h):
                    for r in range(t.out_s.shape[1]):
                        if not t.gate_ok[h, r]:
                            continue
                        if t.energy_margin_wh(r, h, 0.2 * FC30_REF.max_payload_kg) < 0:
                            continue
                        dsec = t.out_s[h, r] + FC30_REF.loading_s + FC30_REF.handover_s + t.last_leg_s
                        if dsec < best_deliv[h]:
                            best_deliv[h] = dsec
                ok_mask = np.isfinite(best_deliv) & (best_deliv <= SLA_S)
                A[s, d, ji] = float(ok_mask.mean())
                # bounded time penalty for non-pass hours (2*SLA)
                T[s, d, ji] = float(np.where(ok_mask, np.minimum(best_deliv, 2*SLA_S), 2.0*SLA_S).mean())
        print(f'  scenario {s+1}/8 matrices computed', flush=True)
    return A, T

t0 = time.perf_counter()
A_train, T_train = compute_matrices_for_hours(train_df, sample_idx_map=sample_idx)
np.savez(OUT / 'siting_scenario_matrices_train.npz', A=A_train, T=T_train, w_dem=w_cl_raw/w_cl_raw.sum(), p_train=reg['probs'], A_calm=A_calm1, T_calm=T_calm1) if False else None


# Calm reference matrix (wind 0.5 m/s, T 20 C, vis 10 km, no precip, age 0)
w_calm_dict = {
    'u10': np.array([0.5]), 'u80': np.array([0.6]), 'u120': np.array([0.8]),
    'wd10': np.array([180.0]), 'wd80': np.array([180.0]), 'wd120': np.array([180.0]),
    'gust10': np.array([0.5]), 'precip': np.array([0.0]), 'rain': np.array([0.0]), 't2m': np.array([20.0]),
    'vis_m': np.array([10000.0]), 't_metar': np.array([20.0]), 'fzra': np.array([0.0]), 'fzdz': np.array([0.0]),
    'pl': np.array([0.0]), 'ts': np.array([0.0]), 'refzra': np.array([0.0]), 'snow_flag': np.array([0.0]),
    'fg': np.array([0.0]), 'ra': np.array([0.0]), 'cloud_min_agl_m': np.array([np.nan]), 'cloud_bkn_agl_m': np.array([np.nan]),
    'metar_age_min': np.array([0.0]), 'trend_fzra': np.array([0.0]),
}
A_calm1, T_calm1 = np.zeros((1, D, M)), np.zeros((1, D, M))
for ji in range(M):
    sid = site_ids[ji]
    for d in range(D):
        rid = rep_receiver[d]
        opts = route_lib.get((sid, rid), [])
        if not opts:
            T_calm1[0, d, ji] = 2*SLA_S
            continue
        import math
        cid_rep = rep_cell_id[d]
        cx, cy = cell_center_all[cid_rep]
        rx, ry = receiver_xy[rid]
        last_leg_s = math.hypot(cx - rx, cy - ry) / 2.0
        t = build_pair_opt_table(opts, w_calm_dict, site_roof[sid], receiver_roof[rid], last_leg_s, FC30_REF, default_variant_prefix='z120_short')
        r0 = t.default_idx
        deliv = t.out_s[0, r0] + FC30_REF.loading_s + FC30_REF.handover_s + t.last_leg_s
        ok = (t.gate_ok[0, r0] and deliv <= SLA_S and t.energy_margin_wh(r0, 0, 0.2*FC30_REF.max_payload_kg) >= 0)
        A_calm1[0, d, ji] = 1.0 if ok else 0.0
        T_calm1[0, d, ji] = deliv if ok else 2*SLA_S

np.savez(OUT / 'siting_scenario_matrices_train.npz', A=A_train, T=T_train, w_dem=w_cl_raw/w_cl_raw.sum(), p_train=reg['probs'], A_calm=A_calm1, T_calm=T_calm1)
# Validation scenario weights (frequency of the 8 train regimes in 2022-2023 validation years)
val_labels = predict_regime_labels(reg, val_df)
p_val = np.bincount(val_labels, minlength=8) / len(val_labels)
print('p_train:', np.round(reg['probs'], 4), 'p_val:', np.round(p_val, 4), flush=True)

weights_norm = w_cl_raw / w_cl_raw.sum()
p_train = reg['probs']

# Solve baseline & fixed models at K=6
siting_out = {}
for kind, label in [('static_calm', 'M_static'), ('mean_exp', 'M_mean')]:
    A_in = A_calm1 if kind == 'static_calm' else A_train
    T_in = T_calm1 if kind == 'static_calm' else T_train
    p_in = np.array([1.0]) if kind == 'static_calm' else p_train
    r = solve_siting_model(kind, A_in, T_in, weights_norm, p_in, k_sites=6, time_limit_s=40.0, mip_rel_gap=1e-3)
    siting_out[label] = r.__dict__
    print(label, 'sel indices', r.selected_indices, 'sites', [site_ids[i] for i in r.selected_indices], r.status_label, 'runtime', round(r.runtime_s, 2), flush=True)

# Greedy on calm
greedy_idx = solve_greedy_coverage(A_calm1[0], weights_norm, 6)
siting_out['M_greedy'] = {'selected_indices': greedy_idx, 'k': len(greedy_idx), 'status_label': 'heuristic_greedy', 'runtime_s': 0.0}
print('M_greedy sites', [site_ids[i] for i in greedy_idx], flush=True)

# Random baseline sets (3 fixed random seeds for distribution reference)
rng_b = np.random.default_rng(12345)
rand_sets = [sorted(int(x) for x in rng_b.choice(M, size=6, replace=False)) for _ in range(3)]
siting_out['M_random_sets'] = rand_sets

# Lambda tuning for CVaR on validation period (2022-2023 empirical regime probabilities):
# Objective criterion: minimize validation-weighted tail loss (CVaR_alpha of L over scenarios with p_val renormalized)
lams = [0.0, 0.5, 1.0, 2.0, 4.0]
lam_rows = []
cvar_models = {}
for lam in lams:
    r = solve_siting_model('cvar_robust', A_train, T_train, weights_norm, p_train, k_sites=6,
                           lam_cvar=lam if lam > 0 else 1e-9, cvar_alpha=0.25, time_limit_s=40.0, mip_rel_gap=1e-3)
    sel = r.selected_indices
    # evaluate scenario expected coverage G_s for selected set on original cluster matrix
    G_s = []
    for s in range(8):
        # for each cluster demand d, best A among selected sites
        g = sum(weights_norm[d] * max(A_train[s, d, j] for j in sel) for d in range(D))
        G_s.append(float(g))
    G_s = np.array(G_s)
    L_s = 1.0 - G_s  # service loss
    # CVaR at alpha=0.2 computed from sorted scenarios (deterministic weighted quantile exact helper)
    order = np.argsort(-L_s)  # largest loss first
    loss_sorted = L_s[order]; p_sorted = p_val[order]  # use validation frequencies over scenario labels? Better use training probs for scenario identity loss and p_val reweight:
    # compute worst-case tail expectation under p_val weights: weight losses by p_val scenario weights
    cum = 0.0; tail_val = 0.0
    alpha = 0.25
    for ls_i, ps_i in zip(loss_sorted, p_sorted):
        if ps_i <= 0: continue
        take = min(ps_i, alpha - cum)
        tail_val += ls_i * take
        cum += take
        if cum >= alpha - 1e-12:
            break
    cvar_loss_val = tail_val / alpha
    mean_loss_val = float(np.sum(p_val * L_s))
    lam_rows.append({'lambda': lam, 'val_expected_loss': mean_loss_val, 'val_CVaR25_loss': cvar_loss_val,
                     'n_sites': len(sel), 'sites': [site_ids[i] for i in sel], 'milp_status': r.status_label, 'mip_gap': r.mip_gap, 'G_s': [round(float(x), 5) for x in G_s], 'L_s': [round(float(x), 5) for x in L_s]})
    cvar_models[lam] = (r, sel)
    print(f'lambda={lam}: val E_loss={mean_loss_val:.4f}, val CVaR20_loss={cvar_loss_val:.4f}, sites={[site_ids[i] for i in sel]}', flush=True)

# Pre-specified transparent validation rule:
# candidates whose validation expected loss is within +0.5% (relative) of the minimum expected loss;
# among those candidates choose minimum validation CVaR_0.25 loss (tie-break: smaller lambda).
min_eloss = min(r['val_expected_loss'] for r in lam_rows)
eloss_cap = min_eloss * 1.005
eligible_lam = [r for r in lam_rows if r['val_expected_loss'] <= eloss_cap + 1e-12]
chosen_row = min(eligible_lam, key=lambda r: (round(r['val_CVaR25_loss'], 10), r['lambda']))
best_lam = chosen_row['lambda']
best_r, best_sel = cvar_models[best_lam]
siting_out['M_robust'] = {'selected_indices': best_sel, 'k': len(best_sel), 'lam_cvar': best_lam,
                          'status_label': best_r.status_label, 'mip_gap': best_r.mip_gap, 'runtime_s': best_r.runtime_s}
print('Chosen lambda on validation:', best_lam, 'sites:', [site_ids[i] for i in best_sel], flush=True)

# Save K=4 and K=8 sensitivity models too (M_static, M_mean, M_robust at best_lam) for siting sensitivity experiments
k_sens = {}
for kk in [4, 8]:
    sub_models = {}
    for kind, label in [('static_calm', 'M_static'), ('mean_exp', 'M_mean')]:
        A_in = A_calm1 if kind == 'static_calm' else A_train
        T_in = T_calm1 if kind == 'static_calm' else T_train
        p_in = np.array([1.0]) if kind == 'static_calm' else p_train
        r = solve_siting_model(kind, A_in, T_in, weights_norm, p_in, k_sites=kk, time_limit_s=35.0, mip_rel_gap=1e-3)
        sub_models[label] = r.selected_indices
    r_rb = solve_siting_model('cvar_robust', A_train, T_train, weights_norm, p_train, k_sites=kk,
                              lam_cvar=best_lam, cvar_alpha=0.25, time_limit_s=35.0, mip_rel_gap=1e-3)
    sub_models['M_robust'] = r_rb.selected_indices
    k_sens[str(kk)] = sub_models
    print(f'K={kk} sensitivity siting solved', flush=True)

save_obj = {
    'K_main': 6, 'SLA_S': SLA_S, 'D_clusters': D, 'site_ids': site_ids, 'service_cids': service_cids, 'matched_weight_frac': matched_weight_frac, 'cell_center_all': cell_center_all,
    'weights_norm': weights_norm, 'w_cl_raw': w_cl_raw, 'p_train': p_train, 'p_val': p_val,
    'lam_rows': lam_rows, 'best_lambda': best_lam,
    'siting_K6': {k: (v if isinstance(v, list) else v) for k, v in siting_out.items()},
    'k_sens': k_sens, 'A_train_shape': list(A_train.shape), 'rep_cell_id': rep_cell_id, 'rep_receiver': rep_receiver, 'lambda_rule': {'eloss_rel_cap': 0.005, 'eloss_cap': eloss_cap, 'alpha_cvar': 0.25}, 'cvar_alpha': 0.25,
}
import os
os.makedirs(BASE / 'met_data/regimes', exist_ok=True)
reg_save = {k: reg[k] for k in ('km', 'scaler', 'med', 'probs', 'centers_raw', 'k', 'feature_names')}
with open(BASE / 'met_data/regimes/regime_vec_k8.pkl', 'wb') as rf:
    pickle.dump(reg_save, rf)
with open(OUT / 'siting_models.pkl', 'rb') as _chk:
    pass
with open(OUT / 'siting_models.pkl', 'wb') as f:
    pickle.dump(save_obj, f)
with open(OUT / 'siting_models.pkl', 'rb') as _vf:
    _saved = pickle.load(_vf)
assert np.allclose(np.array(_saved['p_train']), np.array(reg_save['probs'])), 'regime probs mismatch'
pd.DataFrame(lam_rows).drop(columns=['sites', 'G_s', 'L_s']).to_csv(OUT / 'lambda_validation_table.csv', index=False, encoding='utf-8')

# Save cluster assignment mapping for post-selection assignment on all original cells (calm shortest delivery)
# Compute calm best delivery time matrix from selected union sites to all original matched cells (vectorized fast)
union_sites = sorted({site_ids[i] for v in siting_out.values() for i in (v['selected_indices'] if isinstance(v, dict) and 'selected_indices' in v else (v if isinstance(v, list) and v and isinstance(v[0], int) else []))} | {site_ids[i] for ms in k_sens.values() for arr in ms.values() for i in arr})
print('union selected site candidates count:', len(union_sites), flush=True)

with open(OUT / 'siting_stage_done.json', 'w', encoding='utf-8') as f:
    json.dump({'done': True, 'best_lambda': best_lam, 'K6_sites': {k: [site_ids[i] for i in v['selected_indices']] for k, v in siting_out.items() if isinstance(v, dict) and 'selected_indices' in v},
               'union_sites_n': len(union_sites), 'wall_s_siting_stage': time.perf_counter() - t0}, f, ensure_ascii=False, indent=2)
print('SITING STAGE DONE. wall s =', round(time.perf_counter() - t0, 1))
