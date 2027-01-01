# -*- coding: utf-8 -*-
"""Vectorized PairOptTable construction (numpy broadcasting over all hours and polyline segments at once)."""
import numpy as np
from .wind import wind_to_uv, ground_speed_triangle
from .risk_rules import state_risk_arrays, lv_ge_arr, XC_CRUISE


def wind_vector_at_height(u80, wd80, u120, wd120, z_c):
    """Wind velocity components (u_e, v_n) at cruise height z_c (native at 80/120 m)."""
    if abs(z_c - 120.0) < 1e-6:
        return wind_to_uv(u120, wd120)
    if abs(z_c - 80.0) < 1e-6:
        return wind_to_uv(u80, wd80)
    u80s = np.maximum(np.asarray(u80, dtype=float), 0.1)
    u120s = np.maximum(np.asarray(u120, dtype=float), 0.1)
    ratio = np.clip(u120s / u80s, 0.7, 2.2)
    alpha_t = np.clip(np.log(ratio) / np.log(120.0 / 80.0), 0.0, 0.8)
    u_z = u80s * ((z_c / 80.0) ** alpha_t)
    f_log = np.clip(np.log(z_c / 80.0) / np.log(120.0 / 80.0), -0.5, 2.0)
    d = (np.asarray(wd120, dtype=float) - np.asarray(wd80, dtype=float) + 180.0) % 360.0 - 180.0
    wd_z = (np.asarray(wd80, dtype=float) + f_log * d) % 360.0
    return wind_to_uv(u_z, wd_z)


def build_pair_opt_table(options: list, w: dict, site_roof_m: float, recv_roof_m: float,
                         last_leg_s: float, env, default_variant_prefix: str = 'z120',
                         allowed_variants: set | None = None, data_age_penalty_gate: bool = True,
                         preposition_fn=None, P_calm_W: float = 6000.0, alpha_p: float = 0.3) -> 'PairOptTable':
    from .sim_engine import PairOptTable
    H = len(w['u120'])
    if allowed_variants is not None:
        opts = [o for o in options if o['variant'] in allowed_variants]
    else:
        opts = list(options)
    if not opts:
        z_c = np.array([120.0])
        inf_arr = np.full((H, 1), 1e5)
        lv3 = np.full((H, 1), 3, dtype=int)
        g0 = np.zeros((H, 1), dtype=bool)
        d_obj = PairOptTable(inf_arr, inf_arr, lv3, np.full((H, 1), -1e6), np.array([0.0]), np.array([0.0]), z_c,
                             default_idx=0, pre_hold=np.ones((H, 1), dtype=bool), gate_ok=g0, last_leg_s=last_leg_s)
        d_obj.polys_xy = [[(0.0, 0.0), (1.0, 1.0)]]
        d_obj.gate_ok_no_age = g0
        d_obj.variants = ['dummy_unroutable']
        return d_obj

    R = len(opts)
    out_s = np.zeros((H, R))
    ret_s = np.zeros((H, R))
    met_lv = np.zeros((H, R), dtype=int)
    gate_ok = np.zeros((H, R), dtype=bool)
    gate_ok_no_age = np.zeros((H, R), dtype=bool)
    p_over_eta = np.zeros((H, R))
    pop_cost = np.array([o['pop_proxy'] for o in opts], dtype=float)
    route_len = np.array([o['horizontal_m'] for o in opts], dtype=float)
    z_c_arr = np.array([o['z_c'] for o in opts], dtype=float)

    exact_pref = [i for i, o in enumerate(opts) if o['variant'] == 'z120_short']
    pref_120 = [i for i, o in enumerate(opts) if str(o['variant']).startswith('z120')]
    pref_any = [i for i, o in enumerate(opts) if o['variant'].startswith(default_variant_prefix)]
    if exact_pref:
        default_idx = exact_pref[0]
    elif pref_120:
        default_idx = pref_120[0]
    elif pref_any:
        default_idx = pref_any[0]
    else:
        default_idx = 0

    t_series = np.asarray(w['t2m'], dtype=float)
    t_met = np.asarray(w.get('t_metar', np.full(H, np.nan)), dtype=float)
    t_eff = np.where(np.isnan(t_met), t_series, t_met)
    eta_t = np.where(t_eff >= 15.0, 1.0, np.where(t_eff >= 0.0, 1.0 - (15.0 - t_eff) * (0.15 / 15.0), 0.85 - (0.0 - t_eff) * (0.07 / 5.0)))
    eta_t = np.clip(eta_t, 0.70, 1.0)
    e_budget_wh = (env.endurance_s * (1.0 - env.reserve_ratio) / 3600.0) * P_calm_W

    u80, wd80, u120, wd120 = (np.asarray(w[k], dtype=float) for k in ('u80', 'wd80', 'u120', 'wd120'))
    g_arrays_cache = {}

    for ri, o in enumerate(opts):
        poly = np.asarray(o['poly_xy'], dtype=float)
        z_c = o['z_c']
        ue, vn = wind_vector_at_height(u80, wd80, u120, wd120, z_c)
        dx = np.diff(poly[:, 0]); dy = np.diff(poly[:, 1])
        Ls = np.hypot(dx, dy)
        azs = (np.rad2deg(np.arctan2(dx, dy)) + 360.0) % 360.0
        if Ls.size == 0:
            out_horiz = np.full(H, 1e6)
            ret_horiz = np.full(H, 1e6)
            wc_max = np.full(H, 999.0)
        else:
            az_col = azs[None, :]                       # (1, S)
            az_rev_col = ((azs + 180.0) % 360.0)[None, :]
            ue_col = ue[:, None]; vn_col = vn[:, None]   # (H, 1) -> broadcast to (H, S)
            vg_o, wc_o, ok_o = ground_speed_triangle(env.cruise_speed_mps, ue_col, vn_col, az_col)
            vg_r, _, ok_r = ground_speed_triangle(env.cruise_speed_mps, ue_col, vn_col, az_rev_col)
            L_row = Ls[None, :]
            # Non-crab-feasible segments (crosswind >= Va or headwind >= Va): finite degraded 1 m/s drift progress
            # (always red-level & negative energy margin, so gated policies never select them).
            out_horiz = np.where(ok_o, L_row / np.where(ok_o, vg_o, 1.0), L_row / 1.0).sum(axis=1)
            ret_horiz = np.where(ok_r, L_row / np.where(ok_r, vg_r, 1.0), L_row / 1.0).sum(axis=1)
            wc_max = wc_o.max(axis=1)

        climb_out = max(0.0, z_c - site_roof_m) + max(0.0, recv_roof_m - z_c)
        desc_out = max(0.0, site_roof_m - z_c) + max(0.0, z_c - recv_roof_m)
        cd_out_s = climb_out / env.climb_rate_mps + desc_out / env.descent_rate_mps + env.takeoff_s + env.landing_s
        cd_ret_s = desc_out / env.climb_rate_mps + climb_out / env.descent_rate_mps + env.takeoff_s + env.landing_s
        out_s[:, ri] = out_horiz + cd_out_s
        ret_s[:, ri] = ret_horiz + cd_ret_s

        dom_az = float((np.rad2deg(np.arctan2(poly[-1, 0] - poly[0, 0], poly[-1, 1] - poly[0, 1])) + 360.0) % 360.0) if Ls.size > 0 else 0.0
        r_arrays = state_risk_arrays(w, dom_az, z_c, z_c, env, use_metar_phase=True,
                                     data_age_penalty=False, wc_override=wc_max)
        met_lv[:, ri] = r_arrays['network_level']

        base_ok = met_lv[:, ri] <= 1
        gate_ok_no_age[:, ri] = base_ok
        if data_age_penalty_gate:
            age_arr = np.asarray(w.get('metar_age_min', np.zeros(H)), dtype=float)
            stale30 = np.isnan(age_arr) | (age_arr > 30.0)
            stale60 = np.isnan(age_arr) | (age_arr > 60.0)
            gate_ok[:, ri] = base_ok & (~stale60)
        else:
            gate_ok[:, ri] = base_ok

        k_drag = 1.0 + 0.08 * (wc_max / max(env.cruise_speed_mps, 1.0)) ** 2
        p_over_eta[:, ri] = P_calm_W * k_drag / eta_t

    pre_hold = np.zeros((H, R), dtype=bool)
    if preposition_fn is not None:
        pre_hold = np.asarray(preposition_fn(opts, out_s, ret_s, w), dtype=bool)
        if pre_hold.ndim == 1:
            pre_hold = np.repeat(pre_hold[:, None], R, axis=1)
        pre_hold = np.broadcast_to(pre_hold, (H, R)).copy()

    m_e_ref = np.zeros((H, R))
    ref_mass = 0.2 * env.max_payload_kg
    for ri in range(R):
        e_req = p_over_eta[:, ri] * (out_s[:, ri] + ret_s[:, ri]) / 3600.0 * (1.0 + alpha_p * ref_mass / env.max_payload_kg)
        m_e_ref[:, ri] = e_budget_wh - 1.1 * e_req

    obj = PairOptTable(out_s, ret_s, met_lv, m_e_ref, pop_cost, route_len, z_c_arr,
                       default_idx=default_idx, pre_hold=pre_hold, gate_ok=gate_ok,
                       last_leg_s=last_leg_s, p_over_eta=p_over_eta, e_budget_wh=e_budget_wh,
                       payload_slope=alpha_p, max_payload_kg=env.max_payload_kg)
    obj.polys_xy = [o['poly_xy'] for o in opts]
    obj.gate_ok_no_age = gate_ok_no_age
    obj.variants = [o['variant'] for o in opts]
    return obj
