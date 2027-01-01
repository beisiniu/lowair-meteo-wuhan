# -*- coding: utf-8 -*-
import os, sys, json, time
sys.stdout.reconfigure(encoding='utf-8')
from pathlib import Path
from datetime import datetime, timezone
import requests
import pandas as pd

REPO_ROOT = Path(os.environ.get("METSIM_ROOT", str(Path(__file__).resolve().parents[2]))).resolve()
OUT = Path(os.environ.get("METSIM_ERA5_OUT", str(REPO_ROOT / "data" / "era5"))).resolve()
RAW = OUT / 'raw'
RAW.mkdir(parents=True, exist_ok=True)

s = requests.Session()
s.trust_env = False
s.headers.update({'User-Agent': 'AcademicCourseStudy/1.0 (Wuhan low-altitude meteorology simulation)'})

params_base = {
    'latitude': 30.59, 'longitude': 114.30,
    'hourly': 'wind_speed_10m,wind_speed_80m,wind_speed_120m,wind_direction_10m,wind_direction_80m,wind_direction_120m,wind_gusts_10m,temperature_2m,relative_humidity_2m,precipitation,rain,snowfall',
    'models': 'era5', 'wind_speed_unit': 'ms', 'precipitation_unit': 'mm', 'timezone': 'Asia/Shanghai',
}
chunks = [('2016-01-01', '2020-12-31'), ('2021-01-01', '2025-12-31')]
manifest = {'created_utc': datetime.now(timezone.utc).isoformat(), 'requests': []}
frames = []
for sd, ed in chunks:
    p = dict(params_base, start_date=sd, end_date=ed)
    r = s.get('https://archive-api.open-meteo.com/v1/archive', params=p, timeout=120)
    r.raise_for_status()
    j = r.json()
    slug = f'era5_{sd[:4]}_{ed[:4]}'
    (RAW / f'{slug}.json').write_text(json.dumps(j, ensure_ascii=False), encoding='utf-8')
    info = {'slug': slug, 'url': r.url, 'status': r.status_code, 'returned_lat': j['latitude'], 'returned_lon': j['longitude'],
            'elevation': j.get('elevation'), 'units': j.get('hourly_units'), 'n_hours': len(j['hourly']['time'])}
    manifest['requests'].append(info)
    print(slug, 'status', r.status_code, 'grid', j['latitude'], j['longitude'], 'hours', info['n_hours'])
    df = pd.DataFrame({'time': j['hourly']['time'], **{k: v for k, v in j['hourly'].items() if k != 'time'}})
    frames.append(df)
    time.sleep(2)

(OUT / 'manifest_2016_2025.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
full = pd.concat(frames, ignore_index=True)
print('rows total:', len(full), 'nulls per col:', {c: int(full[c].isna().sum()) for c in full.columns if full[c].isna().sum() > 0})
assert len(full) == 10 * 365 * 24 + 3 * 24  # leap years 2016,2020,2024 = 3 extra days
full.to_csv(OUT / 'era5_2016_2025_hourly.csv', index=False, encoding='utf-8')

print('ERA5 10y download & merge OK; saved to', OUT / 'era5_2016_2025_hourly.csv')
