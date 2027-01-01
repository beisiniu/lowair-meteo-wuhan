# -*- coding: utf-8 -*-
"""Two-stage lexicographic MILP siting models with multi-weather scenarios and CVaR tail-risk option.

Decision variables:
- x_j binary in {0,1}: open candidate site j (j=0..M-1), sum_j x_j = K.
- y_{s,d,j} continuous in [0,1]: assignment indicator of demand cluster d to site j in scenario s.
  In constraints: sum_j y_{s,d,j} <= 1, y_{s,d,j} <= x_j. Given open set x, linear maximization assigns
  demand to open sites with highest service coefficient A[s,j,d]; x is exact here-and-now siting,
  y is wait-and-see assignment.
Scenario service coefficient A[s,j,d] in [0,1] is the precomputed scenario probability (frequency over
sampled hours of scenario s) that site j serves demand d within SLA and weather rules.

Models:
- 'static_calm' : S=1 calm reachability matrix, max coverage then min delivery time.
- 'mean_exp'    : S weather scenarios with probabilities p_s; max expected coverage sum_s p_s G_s then min expected delivery_s.
- 'cvar_robust' : minimize tail-risk combination with Rockafellar-Uryasev CVaR linearization on service loss L_s = 1 - G_s
                  (fraction of total demand weight unserved): objective = max [ E[G] - lam_cvar * CVaR_alpha(L) ]
                  implemented as stage-1 maximizing composite Z then stage-2 minimizing expected delivery time.
"""
from __future__ import annotations
import time
from dataclasses import dataclass
import numpy as np
import scipy.sparse as sp
from scipy.optimize import Bounds, LinearConstraint, milp


@dataclass
class SitingRunResult:
    model_name: str
    selected_indices: list[int]
    k: int
    stage1_obj: float
    stage2_obj: float | None
    solver_status: int
    status_label: str
    mip_gap: float | None
    runtime_s: float


def _solve_lp_milp(c, integrality, lb_var, ub_var, A_rows, A_lb, A_ub, time_limit_s=60.0, mip_rel_gap=1e-4):
    A = sp.coo_matrix(A_rows).tocsc() if isinstance(A_rows, tuple) else A_rows
    res = milp(
        c=np.asarray(c, dtype=float), integrality=np.asarray(integrality, dtype=int),
        bounds=Bounds(np.asarray(lb_var, dtype=float), np.asarray(ub_var, dtype=float)),
        constraints=LinearConstraint(A, np.asarray(A_lb, dtype=float), np.asarray(A_ub, dtype=float)),
        options={'time_limit': float(time_limit_s), 'mip_rel_gap': float(mip_rel_gap), 'disp': False},
    )
    return res


def solve_siting_model(model_kind: str, A_scen: np.ndarray, time_s: np.ndarray, weights_d: np.ndarray,
                       probs_s: np.ndarray, k_sites: int, lam_cvar: float = 0.0, cvar_alpha: float = 0.2,
                       time_limit_s: float = 60.0, mip_rel_gap: float = 1e-4, weight_scale: int = 1000000) -> SitingRunResult:
    """Solve two-stage siting MILP. A_scen shape (S, D, M) [S scenario, D demand cluster, M candidate site]."""
    t0 = time.perf_counter()
    A = np.asarray(A_scen, dtype=float)
    T = np.asarray(time_s, dtype=float)
    S, D, M = A.shape
    w = np.asarray(weights_d, dtype=float).reshape(D)
    w = w / max(float(w.sum()), 1e-12)  # demand fraction weights sum 1
    p = np.asarray(probs_s, dtype=float).reshape(S)
    p = p / max(float(p.sum()), 1e-12)

    # Variable layout: x_j (M binary), y_{s,d,j} flattened index idx_y(s,d,j), plus (for cvar) u_s (S cont) and eta (1 free cont)
    n_x = M
    n_y = S * D * M
    use_cvar = (model_kind == 'cvar_robust') and lam_cvar > 0.0
    n_aux = (S + 1) if use_cvar else 0
    n_var = n_x + n_y + n_aux

    def ix_x(j): return j
    def ix_y(s, d, j): return n_x + (s * D + d) * M + j
    def ix_u(s): return n_x + n_y + s
    def ix_eta(): return n_x + n_y + S

    rows, cols, vals = [], [], []
    lb_rows, ub_rows = [], []
    r = 0

    def add_row(entries, lo, hi):
        nonlocal r
        for col, val in entries:
            if val != 0.0:
                rows.append(r); cols.append(int(col)); vals.append(float(val))
        lb_rows.append(float(lo)); ub_rows.append(float(hi))
        r += 1

    # sum_j x_j = K
    add_row([(ix_x(j), 1.0) for j in range(M)], float(k_sites), float(k_sites))
    # y <= x_j and sum_j y_{s,d,j} <= 1
    for s in range(S):
        for d in range(D):
            add_row([(ix_y(s, d, j), 1.0) for j in range(M)], -np.inf, 1.0)
            for j in range(M):
                add_row([(ix_y(s, d, j), 1.0), (ix_x(j), -1.0)], -np.inf, 0.0)

    # Expected scenario coverage G_s = sum_{d,j} w_d * A[s,d,j] * y_{s,d,j} in fraction [0,1]
    # Scale G coefficients by weight_scale to integer-ish coverage units so stage1 floor is exact
    if model_kind == 'static_calm':
        # use scenario 0 only; weights p[0] ignored
        pass

    if use_cvar:
        # CVaR_alpha(L) = eta + (1/alpha) sum_s p_s u_s, with L_s = (1 - G_s) in [0,1]
        # u_s >= L_s - eta = (1 - G_s) - eta -> u_s - eta + G_s >= 1
        alpha = float(cvar_alpha)
        for s in range(S):
            # Linearized CVaR constraint: u_s - eta + G_s >= 1, where L_s = 1 - G_s
            add_row([(ix_u(s), 1.0), (ix_eta(), 1.0)] + [(ix_y(s, d, j), w[d] * A[s, d, j]) for d in range(D) for j in range(M)], 1.0, np.inf)

    integrality = np.zeros(n_var, dtype=int)
    integrality[:n_x] = 1
    lb_v = np.zeros(n_var)
    ub_v = np.ones(n_var)
    if use_cvar:
        lb_v[ix_eta()] = -np.inf
        ub_v[ix_eta()] = np.inf

    # Stage 1 objective (minimize -objective since milp minimizes)
    c1 = np.zeros(n_var)
    if model_kind == 'static_calm':
        for d in range(D):
            for j in range(M):
                c1[ix_y(0, d, j)] = -w[d] * A[0, d, j]
    elif model_kind == 'mean_exp':
        for s in range(S):
            for d in range(D):
                for j in range(M):
                    c1[ix_y(s, d, j)] = -p[s] * w[d] * A[s, d, j]
    elif model_kind == 'cvar_robust':
        # min [ - E[G] + lam_cvar * CVaR_alpha(L) ] scaled by weight_scale
        # = -E[G] + lam_cvar * (eta + (1/alpha) sum_s p_s u_s)
        for s in range(S):
            for d in range(D):
                for j in range(M):
                    c1[ix_y(s, d, j)] = -p[s] * w[d] * A[s, d, j]
        if use_cvar:
            c1[ix_eta()] = lam_cvar
            for s in range(S):
                c1[ix_u(s)] = lam_cvar * p[s] / float(cvar_alpha)
    else:
        raise ValueError(f'unknown model_kind {model_kind}')

    A_mat = sp.coo_matrix((vals, (rows, cols)), shape=(r, n_var)).tocsc()
    lb_rows_arr = np.asarray(lb_rows, dtype=float); ub_rows_arr = np.asarray(ub_rows, dtype=float)
    res1 = milp(c=c1, integrality=integrality, bounds=Bounds(lb_v, ub_v),
                constraints=LinearConstraint(A_mat, lb_rows_arr, ub_rows_arr),
                options={'time_limit': float(time_limit_s), 'mip_rel_gap': float(mip_rel_gap), 'disp': False})

    status1 = int(res1.status)
    x1 = res1.x[:M] if res1.x is not None else np.zeros(M)
    sel1 = [int(i) for i in range(M) if x1[i] > 0.5]
    # integer coverage score floor (stage 1 optimal objective value in scaled units)
    stage1_val = float(-res1.fun) if res1.fun is not None else 0.0

    # Stage 2: add constraint (stage1 objective expression) <= -stage1_val (exact scaled floor) + minimize expected delivery time
    # Expected delivery time per assignment weighted by probability that site is serviceable (or conditional time T[s,d,j] pre-scaled)
    rows2, cols2, vals2 = list(rows), list(cols), list(vals)
    r2 = r
    # reuse c1 entries for coverage part (exclude cvar aux in stage2 floor or include full stage1 composite)
    nonz = [(int(i), float(v)) for i, v in enumerate(c1) if v != 0.0]
    for col_i, val_i in nonz:
        rows2.append(r2); cols2.append(col_i); vals2.append(val_i)
    lb2 = list(lb_rows_arr); ub2 = list(ub_rows_arr)
    # c1 . x <= res1.fun + tol preserves stage-1 optimum (c1 is negative of maximization objective)
    lb2.append(-np.inf)
    ub2.append(float(res1.fun) + 1e-7 * max(1.0, abs(float(res1.fun))))
    r2 += 1

    c2 = np.zeros(n_var)
    for s in range(S):
        p_s = p[s] if model_kind != 'static_calm' else 1.0
        for d in range(D):
            for j in range(M):
                # weight assignment time by service probability so unreachable assignments are penalized:
                # time_s[s,d,j] precomputed mean conditional delivery time (s); penalize non-covered fraction slightly via large unreachable time
                c2[ix_y(s, d, j)] = float(p_s * w[d] * T[s, d, j])
    A2 = sp.coo_matrix((vals2, (rows2, cols2)), shape=(r2, n_var)).tocsc()
    res2 = milp(c=c2, integrality=integrality, bounds=Bounds(lb_v, ub_v),
                constraints=LinearConstraint(A2, np.asarray(lb2, dtype=float), np.asarray(ub2, dtype=float)),
                options={'time_limit': float(time_limit_s), 'mip_rel_gap': float(mip_rel_gap), 'disp': False})

    res_best = res2 if (res2.x is not None and res2.status in (0, 1)) else res1
    xb = res_best.x[:M]
    sel = [int(i) for i in range(M) if xb[i] > 0.5]
    if len(sel) != k_sites and res1.x is not None:
        sel = sel1
    # stage status from scipy milp: 0 optimal, 1 limit reached (time or node) with feasible solution, 2 infeasible
    label_map = {0: 'optimal', 1: 'time_or_gap_limit_feasible', 2: 'infeasible', 3: 'unbounded', 4: 'numerical_or_other'}
    gap = None
    try:
        if hasattr(res_best, 'mip_gap') and res_best.mip_gap is not None:
            gap = float(res_best.mip_gap)
    except Exception:
        pass
    return SitingRunResult(
        model_name=model_kind, selected_indices=sorted(sel), k=len(sel),
        stage1_obj=stage1_val, stage2_obj=float(res2.fun) if (res2.fun is not None and res_best is res2) else None,
        solver_status=int(res_best.status), status_label=label_map.get(int(res_best.status), 'other'),
        mip_gap=gap, runtime_s=time.perf_counter() - t0,
    )


def solve_random_baseline(selected_pool_indices: list[int], k_sites: int, rng) -> list[int]:
    return sorted(int(i) for i in rng.choice(selected_pool_indices, size=k_sites, replace=False))


def solve_greedy_coverage(A_eff: np.ndarray, weights_d: np.ndarray, k_sites: int) -> list[int]:
    """Classic greedy max-coverage on effective reachability A_eff shape (D, M)."""
    A_eff = np.asarray(A_eff, dtype=float)
    D, M = A_eff.shape
    chosen = []
    covered = np.zeros(D, dtype=float)  # best A so far per demand
    w = np.asarray(weights_d, dtype=float)
    for _ in range(k_sites):
        best_j = None
        best_gain = -1.0
        for j in range(M):
            if j in chosen:
                continue
            gain = float(np.sum(w * np.maximum(0.0, A_eff[:, j] - covered)))
            if gain > best_gain + 1e-12:
                best_gain = gain
                best_j = j
        if best_j is None:
            break
        chosen.append(best_j)
        covered = np.maximum(covered, A_eff[:, best_j])
    return sorted(chosen)
