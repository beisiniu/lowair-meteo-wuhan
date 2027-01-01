# -*- coding: utf-8 -*-
import os, sys, re, json
sys.stdout.reconfigure(encoding='utf-8')
from pathlib import Path
from collections import Counter
import pandas as pd
import numpy as np

REPO_ROOT = Path(os.environ.get("METSIM_ROOT", str(Path(__file__).resolve().parents[2]))).resolve()
OUT = Path(os.environ.get("METSIM_METAR_OUT", str(REPO_ROOT / "data" / "metar"))).resolve()
RAW = Path(os.environ.get("METSIM_NOAA_RAW_DIR", str(REPO_ROOT / "raw_downloads" / "noaa_isd"))).resolve()
RAW.mkdir(parents=True, exist_ok=True)
OUT.mkdir(parents=True, exist_ok=True)
chunks = [(2016, 2017), (2018, 2019), (2020, 2021), (2022, 2023), (2024, 2025)]
nd = pd.concat([pd.read_csv(RAW / f'noaa_isd_{y1}_{y2}.csv', low_memory=False) for y1, y2 in chunks], ignore_index=True)

WX_RE = re.compile(r'^(?:[-+]|VC)?(?:(?:MI|PR|BC|DR|BL|SH|FZ|TS)?(?:DZ|RA|SN|SG|PL|GR|GS|IC|UP){1,2}|(?:FG|BR|HZ|FU|VA|DU|SA|SQ|PO|FC|TS){1,2})$')

def parse_metar_robust(rem):
    s = str(rem)
    i = max(s.find('METAR '), s.find('SPECI '))
    res = {
        'vis_m': np.nan, 't_c': np.nan, 'td_c': np.nan, 'wind_dir_deg': np.nan, 'wind_spd_ms': np.nan, 'gust_ms': np.nan,
        'fzra_cur': 0, 'fzdz_cur': 0, 'pl_cur': 0, 'sn_cur': 0, 'ra_cur': 0, 'ts_cur': 0, 'fg_cur': 0, 'br_cur': 0,
        're_fzra': 0, 'cloud_min_agl_m': np.nan, 'cloud_bkn_agl_m': np.nan, 'wx_tokens_all': '',
    }
    if i < 0:
        return res
    body = s[i:]
    j = body.find('=')
    if j >= 0:
        body = body[:j]
    tokens = body.split()
    cut = len(tokens)
    for k, t in enumerate(tokens):
        if t in ('BECMG', 'TEMPO', 'NOSIG') or t.startswith('PROB') or t == 'RMK':
            cut = k
            break
    main = tokens[:cut]
    dt_idx = -1
    for k, t in enumerate(main):
        if re.fullmatch(r'\d{6}Z', t):
            dt_idx = k
            break
    # visibility: first pure 4-digit after datetime (or anywhere if CAVOK)
    for t in main:
        if t == 'CAVOK':
            res['vis_m'] = 10000.0
            break
        if re.fullmatch(r'\d{4}', t):
            # avoid QNH (starts with Q so not here); pure digits after datetime are vis
            res['vis_m'] = 10000.0 if int(t) == 9999 else float(int(t))
            break
    # wind, temp, cloud, weather
    wx_list = []
    for t in main:
        m_w = re.fullmatch(r'(VRB|\d{3})(\d{2}|P\d{2})(?:G(\d{2,3}))?(MPS|KT|KMH)', t)
        if m_w:
            wd = np.nan if m_w.group(1) == 'VRB' else float(m_w.group(1))
            sp_str = m_w.group(2)
            sp = float(sp_str[1:]) + 50.0 if sp_str.startswith('P') else float(sp_str)
            unit = m_w.group(4)
            conv = 1.0 if unit == 'MPS' else (0.514444 if unit == 'KT' else 1.0 / 3.6)
            res['wind_dir_deg'] = wd
            res['wind_spd_ms'] = sp * conv
            if m_w.group(3):
                res['gust_ms'] = float(m_w.group(3)) * conv
            continue
        m_td = re.fullmatch(r'(M?\d{2})/(M?\d{2}|//)', t)
        if m_td:
            a, b = m_td.group(1), m_td.group(2)
            res['t_c'] = -float(a[1:]) if a.startswith('M') else float(a)
            if b != '//':
                res['td_c'] = -float(b[1:]) if b.startswith('M') else float(b)
            continue
        m_cl = re.fullmatch(r'(FEW|SCT|BKN|OVC)(\d{3})(?:CB|TCU)?', t)
        if m_cl:
            hm = int(m_cl.group(2)) * 100 * 0.3048
            if np.isnan(res['cloud_min_agl_m']) or hm < res['cloud_min_agl_m']:
                res['cloud_min_agl_m'] = hm
            if m_cl.group(1) in ('BKN', 'OVC'):
                if np.isnan(res['cloud_bkn_agl_m']) or hm < res['cloud_bkn_agl_m']:
                    res['cloud_bkn_agl_m'] = hm
            continue
        if t.startswith('RE'):
            if WX_RE.match(t[2:]) and ('FZRA' in t or 'FZDZ' in t):
                res['re_fzra'] = 1
            continue
        if WX_RE.match(t):
            wx_list.append(t)
            if 'FZRA' in t: res['fzra_cur'] = 1
            if 'FZDZ' in t: res['fzdz_cur'] = 1
            core = re.sub(r'^(?:[-+]|VC|SH|FZ|MI|PR|BC|DR|BL)', '', t)
            if 'PL' in t and re.search(r'PL', t):
                # ensure PL refers to ice pellets token, true for matched WX_RE tokens containing PL
                res['pl_cur'] = 1
            if 'SN' in t:
                res['sn_cur'] = 1
            if 'RA' in t and 'FZRA' not in t:
                res['ra_cur'] = 1
            if 'TS' in t:
                res['ts_cur'] = 1
            if t.endswith('FG') or t == 'FG' or 'FG' in t and 'SG' not in t:
                # FG only matched as FG in WX_RE; check exact phenomena core contains FG
                if re.search(r'FG', re.sub(r'^(?:[-+]|VC)', '', t)):
                    res['fg_cur'] = 1
            if t == 'BR' or t.endswith('BR') and t in ('BR',):
                res['br_cur'] = 1
            elif t == 'BR':
                res['br_cur'] = 1
    for w in wx_list:
        if w in ('BR', '-BR', '+BR') or w == 'BR':
            res['br_cur'] = 1
    res['wx_tokens_all'] = ' '.join(wx_list)
    return res

met = nd[nd['REPORT_TYPE'].astype(str).str.startswith('FM-15')].copy()
met['dt_bj'] = pd.to_datetime(met['DATE'], utc=True).dt.tz_convert('Asia/Shanghai').dt.tz_localize(None)
met = met.sort_values('dt_bj').drop_duplicates(subset=['dt_bj']).reset_index(drop=True)
parsed = [parse_metar_robust(x) for x in met['REM'].tolist()]
pdf = pd.concat([met[['dt_bj']].reset_index(drop=True), pd.DataFrame(parsed)], axis=1)
pdf = pdf.rename(columns={'dt_bj': 'obs_dt'})

hours_df = pd.DataFrame({'time': pd.date_range('2016-01-01 00:00', '2025-12-31 23:00', freq='h')})
merged = pd.merge_asof(hours_df.sort_values('time'), pdf.sort_values('obs_dt'),
                       left_on='time', right_on='obs_dt', direction='nearest', tolerance=pd.Timedelta('120min'))
merged['metar_age_min'] = (merged['time'] - merged['obs_dt']).dt.total_seconds().abs() / 60.0
merged['report_time_bj'] = merged['obs_dt'].dt.strftime('%Y-%m-%d %H:%M:%S')
merged['time_str'] = merged['time'].dt.strftime('%Y-%m-%d %H:%M:%S')

# Recompute br cleanly (only token BR exact)
merged['br_cur'] = [int('BR' in str(s).split()) for s in merged['wx_tokens_all'].fillna('')]
cols = ['time_str', 'report_time_bj', 'metar_age_min', 'vis_m', 't_c', 'td_c', 'wind_dir_deg', 'wind_spd_ms', 'gust_ms',
        'fzra_cur', 'fzdz_cur', 'pl_cur', 'sn_cur', 'ra_cur', 'ts_cur', 'fg_cur', 'br_cur', 're_fzra',
        'cloud_min_agl_m', 'cloud_bkn_agl_m', 'wx_tokens_all']
merged = merged[cols].rename(columns={'time_str': 'time'})
merged.to_csv(OUT / 'metar_2016_2025_hourly.csv', index=False, encoding='utf-8')

merged['year'] = pd.to_datetime(merged['time']).dt.year
summary = merged.groupby('year').agg(
    hours=('time', 'count'),
    matched_within_120min=('vis_m', lambda s: int(s.notna().sum())),
    age_le30_h=('metar_age_min', lambda s: int((s <= 30).sum())),
    age_le60_h=('metar_age_min', lambda s: int((s <= 60).sum())),
    fzra_h=('fzra_cur', 'sum'),
    pl_h=('pl_cur', 'sum'),
    ts_h=('ts_cur', 'sum'),
    vis_lt1000_h=('vis_m', lambda s: int((s < 1000).sum())),
).reset_index()
summary.to_json(OUT / 'metar_10y_coverage_by_year.json', orient='records', force_ascii=False, indent=2)
print(summary.to_string())

print('10-year non-causal (nearest within +/-120 min) METAR table saved to', OUT / 'metar_2016_2025_hourly.csv')
