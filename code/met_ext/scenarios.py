# -*- coding: utf-8 -*-
"""Wind-vector weather-regime clustering on training years (physical vector components, no wind-speed-only loss of direction)."""
import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.preprocessing import StandardScaler

from .wind import vector_shear_rate, wind_to_uv

FEATURE_NAMES = ['u_e120', 'v_n120', 'u10', 'gust10', 'shear_hi_s', 'precip', 't2m', 'vis_capped_km', 'rh2m']


def weather_feature_matrix(df: pd.DataFrame) -> np.ndarray:
    ue, vn = wind_to_uv(df['u120'].values, df['wd120'].values)
    s_hi = vector_shear_rate(df['u80'].values, df['wd80'].values, df['u120'].values, df['wd120'].values, 40.0)
    vis = pd.to_numeric(df['vis_m'], errors='coerce').values.astype(float) / 1000.0
    arr = np.column_stack([
        ue, vn, df['u10'].values.astype(float), df['gust10'].values.astype(float), s_hi,
        df['precip'].values.astype(float), df['t2m'].values.astype(float), np.clip(vis, 0.0, 10.0),
        df['rh2m'].values.astype(float),
    ])
    return arr


def fit_weather_regimes(train_df: pd.DataFrame, k_clusters: int = 8, seed: int = 42):
    X = weather_feature_matrix(train_df)
    med = np.nanmedian(X, axis=0)
    inds = np.where(np.isnan(X)); X[inds] = np.take(med, inds[1])
    scaler = StandardScaler().fit(X)
    km = KMeans(n_clusters=k_clusters, n_init=15, max_iter=300, random_state=seed).fit(scaler.transform(X))
    labels = km.labels_
    probs = np.bincount(labels, minlength=k_clusters) / len(labels)
    centers_raw = np.zeros((k_clusters, X.shape[1]))
    for s in range(k_clusters):
        centers_raw[s] = X[labels == s].mean(axis=0)
    return {
        'km': km, 'scaler': scaler, 'med': med, 'labels': labels, 'probs': probs,
        'centers_raw': centers_raw, 'k': k_clusters, 'feature_names': FEATURE_NAMES,
    }


def regime_table_rows(reg: dict) -> list[dict]:
    rows = []
    for s in range(reg['k']):
        c = reg['centers_raw'][s]
        wd_from = (np.rad2deg(np.arctan2(-c[0], -c[1])) + 360.0) % 360.0
        u120_mag = float(np.hypot(c[0], c[1]))
        rows.append({
            'cluster_index': s, 'prob': round(float(reg['probs'][s]), 4),
            'u_e120_ms': round(float(c[0]), 2), 'v_n120_ms': round(float(c[1]), 2),
            'wd_from_mean_deg': round(float(wd_from), 0), 'u120_mag_ms': round(u120_mag, 2),
            'u10_ms': round(float(c[2]), 2), 'gust10_ms': round(float(c[3]), 2), 'shear_hi_s': round(float(c[4]), 4),
            'precip_mmh': round(float(c[5]), 3), 't2m_c': round(float(c[6]), 2),
            'vis_capped_km': round(float(c[7]), 2), 'rh_pct': round(float(c[8]), 1),
        })
    return sorted(rows, key=lambda r: r['u120_mag_ms'])


def predict_regime_labels(reg: dict, df: pd.DataFrame) -> np.ndarray:
    X = weather_feature_matrix(df)
    med = reg['med']
    inds = np.where(np.isnan(X)); X[inds] = np.take(med, inds[1])
    return reg['km'].predict(reg['scaler'].transform(X))


def sample_training_indices_per_regime(train_df: pd.DataFrame, labels: np.ndarray, per_regime: int = 200, seed: int = 42):
    """Unbiased simple uniform random sampling without replacement within each cluster."""
    rng = np.random.default_rng(seed)
    out = {}
    for s in range(int(labels.max()) + 1):
        idx = np.where(labels == s)[0]
        if len(idx) <= per_regime:
            chosen = np.sort(idx.copy())
        else:
            chosen = np.sort(rng.choice(idx, size=per_regime, replace=False))
        out[s] = chosen
    return out
