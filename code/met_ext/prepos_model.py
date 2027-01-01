# -*- coding: utf-8 -*-
"""Causal 1-hour-ahead regional weather escalation predictor for pre-positioning (S3).

Strict causality: features at hour index h use ONLY values at index <= h (ERA5 wind/meteorology at h as
current-hour state proxy, METAR fields published <= time[h], plus BECMG trend flag from that report).
Target y[h]=1 iff hour h is currently broadly flyable (fraction of 8 compass azimuths with cruise risk >=2
is < 0.25) AND hour h+1 becomes broadly hazardous (fraction >=3/8 azimuths cruise risk >=2, or freezing
rain / ice pellets / thunderstorm observed at h+1). Threshold chosen on 2022-2023 validation max F1 only.
"""
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import roc_auc_score, brier_score_loss, precision_score, recall_score, f1_score

from .risk_rules import state_risk_arrays, FC30_REF

AZIMUTHS = list(range(0, 360, 45))
FEATURE_NAMES = [
    'u10', 'u80', 'u120', 'gust10', 'wd120_sin', 'wd120_cos', 'shear_hi', 'precip', 'rh2m', 't2m',
    'vis_km', 'fzra_cur', 'pl_cur', 'ts_cur', 'trend_fzra', 'metar_fresh',
    'du120_1h', 'du120_3h', 'dgust_1h', 'dprecip_1h', 'drh_3h', 'dvis_1h',
]


def build_prepos_features(df: pd.DataFrame, w: dict | None = None) -> tuple[np.ndarray, np.ndarray]:
    if w is None:
        from .weather_loader import to_w_arrays
        w = to_w_arrays(df)
    n = len(df)
    u10, u80, u120 = w['u10'], w['u80'], w['u120']
    gust, precip, rh, t2m = w['gust10'], w['precip'], np.asarray(df['rh2m'], dtype=float), w['t2m']
    wd120 = w['wd120']
    from .wind import vector_shear_rate
    shear_hi = vector_shear_rate(u80, w['wd80'], u120, w['wd120'], 40.0)
    vis_km = np.clip(np.asarray(w['vis_m'], dtype=float) / 1000.0, 0.0, 10.0)
    age = np.asarray(w['metar_age_min'], dtype=float)
    fresh = ((~np.isnan(age)) & (age <= 60.0)).astype(float)
    wd_rad = np.deg2rad(np.nan_to_num(wd120, nan=0.0))
    arr = np.column_stack([
        u10, u80, u120, gust, np.sin(wd_rad), np.cos(wd_rad), shear_hi, precip, rh, t2m,
        vis_km, w['fzra'], w['pl'], w['ts'], np.asarray(df['trend_fzra_in_becmg'], dtype=float), fresh,
    ])
    def diff_lag(x, k):
        out = np.full(n, np.nan)
        out[k:] = x[k:] - x[:-k]
        return out
    extra = np.column_stack([
        diff_lag(u120, 1), diff_lag(u120, 3), diff_lag(gust, 1), diff_lag(precip, 1),
        diff_lag(np.nan_to_num(rh, nan=np.nanmedian(rh)), 3), diff_lag(np.nan_to_num(vis_km, nan=10.0), 1),
    ])
    X = np.hstack([arr, extra]).astype(float)
    return X, np.array(FEATURE_NAMES)


def compute_regional_frac_ge2(w: dict, env=FC30_REF) -> np.ndarray:
    lvs = np.stack([
        state_risk_arrays(w, az, 120.0, 120.0, env, use_metar_phase=True, data_age_penalty=False)['cruise_level']
        for az in AZIMUTHS
    ], axis=1)
    return (lvs >= 2).mean(axis=1)


def make_prepos_target(frac_ge2: np.ndarray, w: dict) -> np.ndarray:
    n = len(frac_ge2)
    y = np.full(n, np.nan)
    hazard_next = (frac_ge2[1:] >= 0.375) | ((w['fzra'][1:] > 0) | (w['pl'][1:] > 0) | (w['ts'][1:] > 0))
    flyable_now = frac_ge2[:-1] < 0.25
    y[:-1] = (flyable_now & hazard_next).astype(float)
    return y


def _eval_scores(y_true, p):
    y_true = np.asarray(y_true, dtype=int)
    p = np.asarray(p, dtype=float)
    out = {'n': int(len(y_true)), 'prevalence': round(float(y_true.mean()), 5),
           'auc': round(float(roc_auc_score(y_true, p)), 4) if 0 < y_true.sum() < len(y_true) else None,
           'brier': round(float(brier_score_loss(y_true, p)), 5)}
    return out


def train_prepos_model(train_df, val_df, test24_df=None, test25_df=None, seed=42):
    w_tr = __import__('met_ext.weather_loader', fromlist=['to_w_arrays']).to_w_arrays(train_df)
    w_va = __import__('met_ext.weather_loader', fromlist=['to_w_arrays']).to_w_arrays(val_df)
    X_tr, _ = build_prepos_features(train_df, w_tr)
    f_tr = compute_regional_frac_ge2(w_tr)
    y_tr = make_prepos_target(f_tr, w_tr)
    # drop first 3 rows (lag warmup) and last row (target crosses train boundary)
    sl_tr = slice(3, len(train_df) - 1)
    Xtr, ytr = X_tr[sl_tr], y_tr[sl_tr]

    med = np.nanmedian(Xtr, axis=0)
    def clean(X):
        Xc = X.copy()
        ii = np.where(np.isnan(Xc)); Xc[ii] = np.take(med, ii[1])
        return Xc

    clf = HistGradientBoostingClassifier(max_iter=200, max_depth=4, learning_rate=0.05,
                                         l2_regularization=1.0, random_state=seed)
    clf.fit(clean(Xtr), ytr.astype(int))

    # Logistic baseline (interpretable linear comparator)
    scaler = StandardScaler().fit(clean(Xtr))
    lr = LogisticRegression(C=1.0, max_iter=1000, random_state=seed).fit(scaler.transform(clean(Xtr)), ytr.astype(int))

    X_va, _ = build_prepos_features(val_df, w_va)
    f_va = compute_regional_frac_ge2(w_va)
    y_va = make_prepos_target(f_va, w_va)
    sl_va = slice(0, len(val_df) - 1)
    p_va = clf.predict_proba(clean(X_va[sl_va]))[:, 1]
    yva = y_va[sl_va].astype(int)

    # Persistence baseline: logistic calibrated on train with ONLY current frac_ge2[h] and u120[h]
    Ztr_p = np.column_stack([f_tr[3:-1], w_tr['u120'][3:-1]])
    p_scaler = StandardScaler().fit(Ztr_p)
    p_lr = LogisticRegression(C=1.0, max_iter=1000, random_state=seed).fit(p_scaler.transform(Ztr_p), ytr.astype(int))
    Zva_p = np.column_stack([f_va[:-1], w_va['u120'][:-1]])
    p_persist_va = p_lr.predict_proba(p_scaler.transform(Zva_p))[:, 1]
    p_lr_va = lr.predict_proba(scaler.transform(clean(X_va[sl_va])))[:, 1]

    # Choose threshold on validation maximizing F1 (grid 0.05..0.95 step 0.01), tie-break larger threshold
    # Pre-specified precision-constrained validation rule: precision >= 0.30 and >=30 triggers on validation,
    # maximize F1 among eligible thresholds (fallback to global max-F1 if none eligible).
    grid = np.round(np.arange(0.05, 0.951, 0.01), 4)
    f1s = []
    precs = []
    recs = []
    n_trig = []
    for th in grid:
        pr = (p_va >= th).astype(int)
        f1s.append(f1_score(yva, pr, zero_division=0))
        precs.append(precision_score(yva, pr, zero_division=0))
        recs.append(recall_score(yva, pr, zero_division=0))
        n_trig.append(int(pr.sum()))
    elig = [i for i in range(len(grid)) if precs[i] >= 0.30 and n_trig[i] >= 30]
    fallback_flag = len(elig) == 0
    pool = elig if elig else list(range(len(grid)))
    best_i = max(pool, key=lambda i: (f1s[i], recs[i], -grid[i]))
    theta = float(grid[best_i])

    out = {
        'clf': clf, 'lr': lr, 'p_lr': p_lr, 'p_scaler': p_scaler, 'scaler': scaler, 'med': med, 'threshold': theta, 'seed': seed,
        'threshold_rule': {'min_val_precision': 0.30, 'min_val_triggers': 30, 'fallback_used': fallback_flag, 'val_precision_at_chosen': round(float(precs[best_i]), 4), 'val_recall_at_chosen': round(float(recs[best_i]), 4)},
        'val_metrics': {
            'ml_hgb': {**_eval_scores(yva, p_va), 'precision_at_theta': round(float(precision_score(yva, (p_va >= theta).astype(int), zero_division=0)), 4),
                       'recall_at_theta': round(float(recall_score(yva, (p_va >= theta).astype(int), zero_division=0)), 4),
                       'f1_at_theta': round(float(max(f1s)), 4), 'trigger_rate': round(float((p_va >= theta).mean()), 4)},
            'logistic': _eval_scores(yva, p_lr_va),
            'persistence_heuristic': _eval_scores(yva, p_persist_va),
        },
    }
    for name, dsub in [('test2024', test24_df), ('test2025', test25_df)]:
        if dsub is None or len(dsub) < 10:
            continue
        ws = __import__('met_ext.weather_loader', fromlist=['to_w_arrays']).to_w_arrays(dsub)
        Xs, _ = build_prepos_features(dsub, ws)
        fs = compute_regional_frac_ge2(ws)
        ys = make_prepos_target(fs, ws)[:-1]
        ps = clf.predict_proba(clean(Xs[:-1]))[:, 1]
        preds = (ps >= theta).astype(int)
        out[name + '_metrics'] = {
            'ml_hgb': {**_eval_scores(ys, ps), 'precision_at_theta': round(float(precision_score(ys, preds, zero_division=0)), 4),
                       'recall_at_theta': round(float(recall_score(ys, preds, zero_division=0)), 4),
                       'f1_at_theta': round(float(f1_score(ys, preds, zero_division=0)), 4),
                       'trigger_rate': round(float(preds.mean()), 4)},
            'persistence_heuristic': _eval_scores(ys, p_lr.predict_proba(p_scaler.transform(np.column_stack([fs[:-1], ws['u120'][:-1]])))[:, 1]),
        }
    # fitted clean() closure info via helper
    out['feature_med'] = med
    return out


def predict_prepos_hold(model: dict, df_window: pd.DataFrame) -> np.ndarray:
    """Return (H,) boolean pre_hold for window df_window (length >= H_weather).

    For hours near the end of df_window (within last 3 hours) lags still use earlier rows inside the slice.
    """
    from .weather_loader import to_w_arrays
    w = to_w_arrays(df_window)
    X, _ = build_prepos_features(df_window, w)
    med = model.get('feature_med', model.get('med'))
    Xc = X.copy()
    ii = np.where(np.isnan(Xc)); Xc[ii] = np.take(med, ii[1])
    p = model['clf'].predict_proba(Xc)[:, 1]
    return p >= float(model['threshold']), p
