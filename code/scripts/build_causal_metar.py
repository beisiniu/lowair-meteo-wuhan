# -*- coding: utf-8 -*-
import os, sys, re
sys.stdout.reconfigure(encoding='utf-8')
from pathlib import Path
import pandas as pd
import numpy as np

REPO_ROOT = Path(os.environ.get("METSIM_ROOT", str(Path(__file__).resolve().parents[2]))).resolve()
OUT = Path(os.environ.get("METSIM_METAR_OUT", str(REPO_ROOT / "data" / "metar"))).resolve()
RAW = Path(os.environ.get("METSIM_NOAA_RAW_DIR", str(REPO_ROOT / "raw_downloads" / "noaa_isd"))).resolve()
RAW.mkdir(parents=True, exist_ok=True)
OUT.mkdir(parents=True, exist_ok=True)
chunks = [(2016, 2017), (2018, 2019), (2020, 2021), (2022, 2023), (2024, 2025)]
nd = pd.concat([pd.read_csv(RAW / f'noaa_isd_{y1}_{y2}.csv', low_memory=False) for y1, y2 in chunks], ignore_index=True)


# reuse parse function by exec only the top definitions (avoid running script main)
src = Path(__file__).resolve().with_name('parse_metar_10y.py').read_text(encoding='utf-8')
cut = src.index('met = nd[nd[')
ns = {'np': np, 're': re}
exec(src[src.index('WX_RE ='):cut], ns)
parse_metar_robust = ns['parse_metar_robust']

met = nd[nd['REPORT_TYPE'].astype(str).str.startswith('FM-15')].copy()
met['dt_bj'] = pd.to_datetime(met['DATE'], utc=True).dt.tz_convert('Asia/Shanghai').dt.tz_localize(None)
met = met.sort_values('dt_bj').drop_duplicates(subset=['dt_bj']).reset_index(drop=True)

parsed = [parse_metar_robust(x) for x in met['REM'].tolist()]
trend_fzra_2h = []
for rem in met['REM'].tolist():
    s = str(rem)
    # slice between BECMG and NOSIG / '=' / TEMPO
    b = s.find('BECMG')
    tf = 0
    if b >= 0:
        seg = s[b:b+80]
        end = len(seg)
        for stop in ['NOSIG', 'TEMPO', 'PROB', '=', 'RMK']:
            j = seg.find(stop)
            if j >= 0:
                end = min(end, j)
        seg = seg[:end]
        if ('FZRA' in seg) or ('FZDZ' in seg):
            tf = 1
    trend_fzra_2h.append(tf)

pdf = pd.concat([met[['dt_bj']].reset_index(drop=True),
                 pd.Series(trend_fzra_2h, name='trend_fzra_in_becmg'),
                 pd.DataFrame(parsed)], axis=1)
pdf['br_cur'] = [int('BR' in str(s).split()) for s in pdf['wx_tokens_all']]

hours_df = pd.DataFrame({'time': pd.date_range('2016-01-01 00:00', '2025-12-31 23:00', freq='h')})
# CAUSAL: only reports with publication (obs) time <= current hour
merged = pd.merge_asof(hours_df, pdf.sort_values('dt_bj'), left_on='time', right_on='dt_bj',
                       direction='backward', tolerance=pd.Timedelta('6h'))
merged['metar_age_min'] = (merged['time'] - merged['dt_bj']).dt.total_seconds() / 60.0
merged['report_time_bj'] = merged['dt_bj'].dt.strftime('%Y-%m-%d %H:%M:%S')
merged['time'] = merged['time'].dt.strftime('%Y-%m-%d %H:%M:%S')
merged.to_csv(OUT / 'metar_sim_causal_2016_2025_hourly.csv', index=False, encoding='utf-8')

y = pd.to_datetime(merged['time']).dt.year
cov = merged.groupby(y).apply(lambda g: pd.Series({
    'age_le60_pct': round(100*float((g['metar_age_min'] <= 60).sum())/len(g), 2),
    'age_gt60_pct': round(100*float((g['metar_age_min'] > 60).sum())/len(g), 2),
    'trend_fzra_h': int(g['trend_fzra_in_becmg'].sum()),
}), include_groups=False)
print(cov.to_string())
print('causal METAR table saved, rows:', len(merged))
