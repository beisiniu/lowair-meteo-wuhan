# -*- coding: utf-8 -*-
"""Cross-district siting solve on Donghu-Guanggu validation case: same weather regimes, same sampled training hours,
lambda transferred from main-district validation selection (not re-tuned on validation geography)."""
import sys, json, time, pickle, math
sys.dont_write_bytecode = True
sys.stdout.reconfigure(encoding='utf-8')
from pathlib import Path
import numpy as np
from sklearn.cluster import KMeans

import os
BASE = Path(os.environ.get('METSIM_ROOT', str(Path(__file__).resolve().parents[2])))
for p in [BASE / 'met_deps', BASE / 'platform_src/src', BASE]:
    sys.path.insert(0, str(p))
sys.dont_write_bytecode = True

from met_ext.weather_loader import load_merged_weather, to_w_arrays
from met_ext.experiment_harness import load_case_context
from met_ext.scenarios import fit_weather_regimes, sample_training_indices_per_regime
from met_ext.pair_table_builder import build_pair_opt_table
from met_ext.risk_rules import FC30_REF
from met_ext.siting_models import solve_siting_model, solve_greedy_coverage

OUT = BASE / 'results'
SLA_S = 900.0
D_CLUST = 36

main_sm = pickle.load(open(OUT / 'siting_models.pkl', 'rb'))
best_lam = float(main_sm['best_lambda'])
cvar_alpha = float(main_sm.get('cvar_alpha', 0.25))

df = load_merged_weather(BASE)
train_df = df[df['time'] < __import__('pandas').Timestamp('2022-01-01')].reset_index(drop=True)
reg = fit_weather_regimes(train_df, k_clusters=8, seed=42)
assert np.allclose(reg['probs'], main_sm['p_train'], atol=1e-9), 'train regime probs mismatch with main stage'

ctx = load_case_context(BASE, 'validation')
service_cids = ctx['service_cids']
cell_xy = np.array([ctx['cell_center'][cid] for cid in service_cids], dtype=float)
cell_w = np.array([ctx['w_by_cid'][cid] for cid in service_cids], dtype=float)
km_d = KMeans(n_clusters=D_CLUST, n_init=10, random_state=42).fit(cell_xy, sample_weight=cell_w)
cl_labels = km_d.labels_

w_cl_raw = np.array([cell_w[cl_labels == d].sum() for d in range(D_CLUST)])
rep_cell_id, rep_receiver = [], []
for d in range(D_CLUST):
    idxs = np.where(cl_labels == d)[0]
    best_k = max(idxs, key=lambda k: cell_w[k])
    rep_cell_id.append(service_cids[int(best_k)])
    rep_receiver.append(ctx['rid_by_cid'][rep_cell_id[-1]])

site_ids = ctx['site_ids']
M = len(site_ids)
sample_idx = sample_training_indices_per_regime(train_df, reg['labels'], per_regime=200, seed=420)
print(f'Validation service cells={len(service_cids)}/{ctx["n_raw_cells"]}, w_frac={ctx["service_weight_frac"]:.4f}', flush=True)

t0 = time.perf_counter()
A_train = np.zeros((8, D_CLUST, M), dtype=float)
T_train = np.zeros((8, D_CLUST, M), dtype=float)
for s in range(8):
    sub_w_df = train_df.iloc[sample_idx[s]].reset_index(drop=True)
    w = to_w_arrays(sub_w_df)
    n_h = len(w['u120'])
    for ji, sid in enumerate(site_ids):
        for d in range(D_CLUST):
            rid = rep_receiver[d]
            opts = ctx['route_lib'].get((sid, rid), [])
            cid_rep = rep_cell_id[d]
            cx, cy = ctx['cell_center'][cid_rep]
            rx, ry = ctx['receiver_xy'][rid]
            last_leg_s = math.hypot(cx - rx, cy - ry) / 2.0
            if not opts:
                T_train[s, d, ji] = 2 * SLA_S
                continue
            t = build_pair_opt_table(opts, w, ctx['site_roof'][sid], ctx['receiver_roof'][rid], last_leg_s, FC30_REF,
                                     data_age_penalty_gate=True, default_variant_prefix='z120_short')
            # vectorized over H: pick min delivery among allowed options per hour
            deliv = t.out_s + FC30_REF.loading_s + FC30_REF.handover_s + t.last_leg_s
            ok = t.gate_ok & (deliv <= SLA_S)
            # energy margin at ref mass
            ref_m = 0.2 * FC30_REF.max_payload_kg
            em = np.array([[t.energy_margin_wh(r, h, ref_m) for r in range(t.out_s.shape[1])] for h in range(n_h)])
            ok = ok & (em >= 0.0)
            deliv_masked = np.where(ok, deliv, np.inf)
            best_deliv = deliv_masked.min(axis=1)
            ok_any = np.isfinite(best_deliv)
            A_train[s, d, ji] = float(ok_any.mean())
            T_train[s, d, ji] = float(np.where(ok_any, np.minimum(best_deliv, 2 * SLA_S), 2.0 * SLA_S).mean())
    print(f'  val scenario {s+1}/8 done ({time.perf_counter()-t0:.1f}s)', flush=True)

# calm matrix
from met_ext.experiment_harness import calm_weather_dict
w_calm = calm_weather_dict(1)
A_calm1, T_calm1 = np.zeros((1, D_CLUST, M)), np.zeros((1, D_CLUST, M))
for ji, sid in enumerate(site_ids):
    for d in range(D_CLUST):
        rid = rep_receiver[d]
        opts = ctx['route_lib'].get((sid, rid), [])
        cid_rep = rep_cell_id[d]
        cx, cy = ctx['cell_center'][cid_rep]
        rx, ry = ctx['receiver_xy'][rid]
        last_leg_s = math.hypot(cx - rx, cy - ry) / 2.0
        if not opts:
            T_calm1[0, d, ji] = 2 * SLA_S
            continue
        t = build_pair_opt_table(opts, w_calm, ctx['site_roof'][sid], ctx['receiver_roof'][rid], last_leg_s, FC30_REF, default_variant_prefix='z120_short')
        r0 = t.default_idx
        deliv = float(t.out_s[0, r0] + FC30_REF.loading_s + FC30_REF.handover_s + t.last_leg_s)
        ok = bool(t.gate_ok[0, r0] and deliv <= SLA_S and t.energy_margin_wh(r0, 0, 0.2 * FC30_REF.max_payload_kg) >= 0)
        A_calm1[0, d, ji] = 1.0 if ok else 0.0
        T_calm1[0, d, ji] = deliv if ok else 2 * SLA_S

weights_norm = w_cl_raw / w_cl_raw.sum()
p_train = reg['probs']
sit = {}
for kind, label in [('static_calm', 'M_static'), ('mean_exp', 'M_mean')]:
    A_in = A_calm1 if kind == 'static_calm' else A_train
    T_in = T_calm1 if kind == 'static_calm' else T_train
    p_in = np.array([1.0]) if kind == 'static_calm' else p_train
    r = solve_siting_model(kind, A_in, T_in, weights_norm, p_in, k_sites=6, time_limit_s=60.0, mip_rel_gap=1e-3)
    sit[label] = r.selected_indices
    print(label, [site_ids[i] for i in r.selected_indices], r.status_label, flush=True)

g = solve_greedy_coverage(A_calm1[0], weights_norm, 6)
sit['M_greedy'] = g
rng_b = np.random.default_rng(12345)
rand_sets = [sorted(int(x) for x in rng_b.choice(M, size=6, replace=False)) for _ in range(3)]
sit['M_rand1'] = rand_sets[0]
sit['M_random_sets'] = rand_sets

r_rb = solve_siting_model('cvar_robust', A_train, T_train, weights_norm, p_train, k_sites=6,
                          lam_cvar=best_lam, cvar_alpha=cvar_alpha, time_limit_s=60.0, mip_rel_gap=1e-3)
sit['M_robust'] = r_rb.selected_indices
print('M_robust (lambda transferred =', best_lam, '):', [site_ids[i] for i in r_rb.selected_indices], flush=True)

save = {
    'K_main': 6, 'SLA_S': SLA_S, 'D_clusters': D_CLUST, 'site_ids': site_ids, 'service_cids': service_cids,
    'matched_weight_frac': ctx['service_weight_frac'], 'weights_norm': weights_norm, 'w_cl_raw': w_cl_raw,
    'p_train': p_train, 'best_lambda_transferred': best_lam, 'cvar_alpha': cvar_alpha,
    'siting_K6': sit, 'A_train': A_train, 'A_calm': A_calm1,
}
with open(OUT / 'siting_models_validation.pkl', 'wb') as f:
    pickle.dump(save, f)
np.savez(OUT / 'siting_scenario_matrices_validation.npz', A=A_train, T=T_train, A_calm=A_calm1, T_calm=T_calm1, w_dem=weights_norm, p_train=p_train)
print('VALIDATION SITING DONE in', round(time.perf_counter() - t0, 1), 's', flush=True)
