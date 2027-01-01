# -*- coding: utf-8 -*-
"""Load aligned 2016-2025 ERA5 hourly and strictly causal METAR tables into unified DataFrame & risk dicts."""
from pathlib import Path
import numpy as np
import pandas as pd


def load_merged_weather(base_dir: str | Path) -> pd.DataFrame:
    base = Path(base_dir)
    era = pd.read_csv(base / 'met_data/era5_2016_2025_hourly.csv', parse_dates=['time'])
    met = pd.read_csv(base / 'met_data/metar_sim_causal_2016_2025_hourly.csv', parse_dates=['time'])
    era = era.rename(columns={'wind_speed_10m': 'u10', 'wind_speed_80m': 'u80', 'wind_speed_120m': 'u120',
                              'wind_direction_10m': 'wd10', 'wind_direction_80m': 'wd80', 'wind_direction_120m': 'wd120',
                              'wind_gusts_10m': 'gust10', 'temperature_2m': 't2m', 'relative_humidity_2m': 'rh2m',
                              'precipitation': 'precip', 'rain': 'rain'})
    mcols = ['time', 'metar_age_min', 'vis_m', 't_c', 'td_c', 'fzra_cur', 'fzdz_cur', 'pl_cur', 'sn_cur', 'ra_cur',
             'ts_cur', 'fg_cur', 're_fzra', 'cloud_min_agl_m', 'cloud_bkn_agl_m', 'trend_fzra_in_becmg']
    m = met[mcols].copy()
    df = era.merge(m, on='time', how='left', validate='one_to_one')
    df = df.sort_values('time').reset_index(drop=True)
    df['metar_age_min'] = np.where(df['metar_age_min'].isna(), 9999.0, df['metar_age_min'])
    return df


def to_w_arrays(df_slice: pd.DataFrame) -> dict:
    """Convert DataFrame slice (ordered by time) to risk_rules input dict (numpy arrays)."""
    def col(name, default=np.nan):
        if name in df_slice.columns:
            return pd.to_numeric(df_slice[name], errors='coerce').values.astype(float)
        n = len(df_slice)
        return np.full(n, default, dtype=float)

    n = len(df_slice)
    vis = col('vis_m')
    t_metar = col('t_c')
    age = col('metar_age_min', 9999.0)
    age = np.where(np.isnan(age), 9999.0, age)
    return {
        'u10': col('u10'), 'u80': col('u80'), 'u120': col('u120'),
        'wd10': col('wd10'), 'wd80': col('wd80'), 'wd120': col('wd120'),
        'gust10': col('gust10'), 'precip': col('precip'), 'rain': col('rain'), 't2m': col('t2m'),
        'vis_m': vis, 't_metar': t_metar,
        'fzra': col('fzra_cur', 0.0), 'fzdz': col('fzdz_cur', 0.0), 'pl': col('pl_cur', 0.0),
        'ts': col('ts_cur', 0.0), 'refzra': col('re_fzra', 0.0), 'ra': col('ra_cur', 0.0),
        'snow_flag': col('sn_cur', 0.0), 'fg': col('fg_cur', 0.0),
        'cloud_min_agl_m': col('cloud_min_agl_m'), 'cloud_bkn_agl_m': col('cloud_bkn_agl_m'),
        'metar_age_min': age, 'trend_fzra': col('trend_fzra_in_becmg', 0.0),
    }


def interpolate_w_arrays(w: dict, factor: int = 6) -> dict:
    """Linear time interpolation of hourly fields treated as hour-center values to 10-min bins.

    Hour h covers [h, h+1) with center h+0.5. Sub-bin j covers [j/factor, (j+1)/factor) with center (j+0.5)/factor.
    Wind directions are interpolated circularly via unit-vector sin/cos components (never raw degrees).
    Phase/weather flags interpolate linearly and threshold at >=0.5 (present over half the bin transition).
    METAR age NaN is mapped to 9999 min (no report within 6h) before interpolation so missing stays stale.
    """
    n = len(w['u120'])
    m = n * factor
    centers_sub = (np.arange(m) + 0.5) / factor
    centers_orig = np.arange(n) + 0.5
    out = {}
    deg_keys = {'wd10', 'wd80', 'wd120'}
    flag_keys = {'fzra', 'fzdz', 'pl', 'ts', 'refzra', 'ra', 'snow_flag', 'fg', 'trend_fzra'}
    for k, v in w.items():
        arr = np.asarray(v, dtype=float)
        if len(arr) != n:
            out[k] = arr
            continue
        if k in deg_keys:
            valid = np.isfinite(arr)
            rad = np.deg2rad(np.where(valid, arr, 0.0))
            # fill missing angle by nearest valid before trig so interp weights valid neighbors
            if valid.any():
                idx_valid = np.where(valid)[0]
                filled = np.interp(np.arange(n), idx_valid, arr[idx_valid])
            else:
                filled = np.zeros(n)
            rr = np.deg2rad(filled)
            s = np.interp(centers_sub, centers_orig, np.sin(rr))
            c = np.interp(centers_sub, centers_orig, np.cos(rr))
            ang = (np.rad2deg(np.arctan2(s, c)) + 360.0) % 360.0
            if not valid.all():
                # nearest neighbor missing mask for calm/VRB wind direction missingness
                nn_idx = np.clip(np.round(centers_sub - 0.5).astype(int), 0, n - 1)
                ang = np.where(valid[nn_idx], ang, np.nan)
            out[k] = ang
        elif k == 'metar_age_min':
            a = np.where(np.isnan(arr), 9999.0, arr)
            out[k] = np.interp(centers_sub, centers_orig, a)
        elif k in flag_keys:
            a = np.nan_to_num(arr, nan=0.0)
            out[k] = (np.interp(centers_sub, centers_orig, a) >= 0.5).astype(float)
        else:
            a = np.asarray(arr, dtype=float)
            if np.isnan(a).any():
                # cloud bases: NaN means no BKN/OVC ceiling -> preserve NaN via nearest valid check
                valid = np.isfinite(a)
                if valid.any():
                    idx_valid = np.where(valid)[0]
                    filled = np.interp(np.arange(n), idx_valid, a[idx_valid])
                    interp_v = np.interp(centers_sub, centers_orig, filled)
                    nn_idx = np.clip(np.round(centers_sub - 0.5).astype(int), 0, n - 1)
                    out[k] = np.where(valid[nn_idx], interp_v, np.nan)
                else:
                    out[k] = np.full(m, np.nan)
            else:
                out[k] = np.interp(centers_sub, centers_orig, a)
    return out
