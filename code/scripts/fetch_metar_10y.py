# -*- coding: utf-8 -*-
import os, sys, json, time
sys.stdout.reconfigure(encoding='utf-8')
from pathlib import Path
import requests
import pandas as pd
import numpy as np

REPO_ROOT = Path(os.environ.get("METSIM_ROOT", str(Path(__file__).resolve().parents[2]))).resolve()
OUT = Path(os.environ.get("METSIM_METAR_OUT", str(REPO_ROOT / "data" / "metar"))).resolve()
RAW = Path(os.environ.get("METSIM_NOAA_RAW_DIR", str(REPO_ROOT / "raw_downloads" / "noaa_isd"))).resolve()
RAW.mkdir(parents=True, exist_ok=True)
OUT.mkdir(parents=True, exist_ok=True)

s = requests.Session()
s.trust_env = False
s.headers.update({'User-Agent': 'AcademicCourseStudy/1.0 (Wuhan meteorological data download)'})

chunks = [(2016, 2017), (2018, 2019), (2020, 2021), (2022, 2023), (2024, 2025)]
meta = {'created_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'requests': []}
for y1, y2 in chunks:
    fpath = RAW / f'noaa_isd_{y1}_{y2}.csv'
    if fpath.exists() and fpath.stat().st_size > 100000:
        txt = fpath.read_text(encoding='utf-8')
        meta['requests'].append({'chunk': f'{y1}-{y2}', 'status': 'cached_local', 'file': str(fpath), 'bytes': fpath.stat().st_size})
        continue
    r = s.get('https://www.ncei.noaa.gov/access/services/data/v1', params={
        'dataset': 'global-hourly', 'stations': '57494099999',
        'startDate': f'{y1}-01-01', 'endDate': f'{y2}-12-31',
        'format': 'csv', 'includeStationName': 'true',
    }, timeout=120)
    print(f'{y1}-{y2} status={r.status_code} bytes={len(r.content)}')
    r.raise_for_status()
    fpath.write_text(r.text, encoding='utf-8')
    meta['requests'].append({'chunk': f'{y1}-{y2}', 'status': r.status_code, 'url': r.url, 'bytes': len(r.content)})
    time.sleep(2)

(OUT / 'noaa_manifest_2016_2025.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')

print('Raw NOAA ISD CSV chunks downloaded to', RAW)
print('Next run: parse_metar_10y.py, then build_causal_metar.py to build hourly METAR tables.')
