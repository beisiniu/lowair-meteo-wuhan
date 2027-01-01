import os
# -*- coding: utf-8 -*-
import sys, pickle, json
from pathlib import Path
import pandas as pd

BASE = Path(os.environ.get('METSIM_ROOT', str(Path(__file__).resolve().parents[2])))
sys.dont_write_bytecode = True
for p in [BASE / 'met_deps', BASE / 'platform_src/src', BASE]:
    sys.path.insert(0, str(p))

from met_ext.weather_loader import load_merged_weather
from met_ext.prepos_model import train_prepos_model

df = load_merged_weather(BASE)
tr = df[df['time'] < pd.Timestamp('2022-01-01')].reset_index(drop=True)
va = df[(df['time'] >= pd.Timestamp('2022-01-01')) & (df['time'] < pd.Timestamp('2024-01-01'))].reset_index(drop=True)
te24 = df[(df['time'] >= pd.Timestamp('2024-01-01')) & (df['time'] < pd.Timestamp('2025-01-01'))].reset_index(drop=True)
te25 = df[df['time'] >= pd.Timestamp('2025-01-01')].reset_index(drop=True)
m = train_prepos_model(tr, va, te24, te25)
out_m = {k: m[k] for k in ('clf', 'lr', 'p_lr', 'p_scaler', 'scaler', 'med', 'threshold', 'seed')}
with open(BASE / 'results/prepos_model.pkl', 'wb') as f:
    pickle.dump(out_m, f)
summary = {k: m[k] for k in ('threshold', 'threshold_rule', 'val_metrics', 'test2024_metrics', 'test2025_metrics')}
(BASE / 'results/prepos_metrics.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps(summary, ensure_ascii=False, indent=2))
