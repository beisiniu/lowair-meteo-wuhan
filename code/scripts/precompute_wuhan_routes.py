# -*- coding: utf-8 -*-
import os, sys, time, json
sys.stdout.reconfigure(encoding='utf-8')
from pathlib import Path

import os
BASE = Path(os.environ.get("METSIM_ROOT", str(Path(__file__).resolve().parents[2]))).resolve()
sys.path.insert(0, str(BASE / "code"))
lowair_src = os.environ.get("LOWAIR_SRC")
if lowair_src:
    sys.path.insert(0, str(Path(lowair_src).resolve()))
sys.dont_write_bytecode = True

from met_ext.routes_wuhan import build_wuhan_bundle, build_route_library

B_OUT = Path(os.environ.get("METSIM_GEO_INPUT_DIR", str(BASE / "data" / "geo"))).resolve()
C_OUT = Path(os.environ.get("METSIM_ROUTE_CACHE_DIR", str(BASE / "met_data" / "routes"))).resolve()
C_OUT.mkdir(parents=True, exist_ok=True)

summary = {}
for role, fn in [('main', 'wuhan_main_case.json'), ('validation', 'wuhan_validation_case.json')]:
    t0 = time.perf_counter()
    bundle = build_wuhan_bundle(B_OUT / fn, max_receiver_dist_m=150.0, grid_step_m=25.0)
    matched_cells = sum(1 for c in bundle['cells'] if c.receiver_id is not None)
    total_w = sum(c.demand_weight for c in bundle['cells_raw'])
    matched_w = sum(c.demand_weight for c in bundle['cells'] if c.receiver_id is not None)
    print(role, 'cands:', len(bundle['candidates']), 'receivers:', len(bundle['receivers']),
          'matched cells:', matched_cells, 'matched weight frac:', round(matched_w/total_w, 4), flush=True)
    lib = build_route_library(bundle, C_OUT / f'route_lib_{role}.pkl', grid_step_m=25.0)
    empty_pairs = sum(1 for v in lib['lib'].values() if len(v) == 0)
    mean_opts = sum(len(v) for v in lib['lib'].values()) / len(lib['lib'])
    print(role, 'route library done in', round(time.perf_counter()-t0, 1), 's; pairs:', len(lib['lib']),
          'empty pairs:', empty_pairs, 'mean options per pair:', round(mean_opts, 3), flush=True)
    summary[role] = {
        'case_name': bundle['meta']['case_name'],
        'candidates_n': len(bundle['candidates']), 'receivers_n': len(bundle['receivers']),
        'demand_cells_total': len(bundle['cells_raw']), 'demand_cells_matched_receiver': matched_cells,
        'matched_demand_weight_frac': round(matched_w/total_w, 5),
        'bbox_metric': bundle['bbox_rd'], 'proj4': bundle['proj4'],
        'route_pairs_total': len(lib['lib']), 'empty_route_pairs': empty_pairs,
        'mean_route_options_per_pair': round(mean_opts, 4),
        'route_precompute_wall_s': round(lib['wall_s'], 2),
    }

(C_OUT / 'route_library_summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
print('SUMMARY:', json.dumps(summary, ensure_ascii=False, indent=2))
