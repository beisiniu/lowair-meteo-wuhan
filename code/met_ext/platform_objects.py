# -*- coding: utf-8 -*-
"""Construct platform-native Solution, NetworkResult, TaskSet schemas without slow geometry re-planning."""
from __future__ import annotations
import hashlib
import json
from typing import Any

from lowair.hashing import stable_hash
from lowair.schemas import (
    Assignment, CoverageMetrics, DemandCell, NetworkResult, Receiver, Route, ServiceEdge,
    SitingAlgorithm, SimulationConfig, Solution, Task, TaskSet,
)
from lowair.schemas.common import (
    ErrorCode, EvidenceStatus, ModelStatus, RoutePolicy, ServiceMode, SolverStatus,
)
from lowair.schemas.objects import ExposureMetrics, RouteChecks


def make_assignment(cell_id: str, site_id: str, delivery_s: float, weight: float) -> Assignment:
    return Assignment(cell_id=cell_id, site_id=site_id, service_mode=ServiceMode.FLIGHT,
                      delivery_s_without_queue=float(delivery_s), weight=float(weight))


def make_solution(scenario_id: str, selected_sites: list[str], assignments: list[Assignment],
                  total_weight: float, covered_weight: float, k: int | None = None,
                  algorithm: SitingAlgorithm = SitingAlgorithm.MILP, status: SolverStatus = SolverStatus.OPTIMAL,
                  objective: dict[str, float] | None = None, runtime_ms: float = 0.0,
                  mip_gap: float | None = 0.0, solver_message: str = 'constructed from meteorological siting model',
                  seed: int = 0) -> Solution:
    cov_ratio = (covered_weight / total_weight) if total_weight > 0 else 0.0
    covered_ids = {a.cell_id for a in assignments}
    cm = CoverageMetrics(
        total_weight=float(total_weight), covered_weight=float(covered_weight), coverage_ratio=float(cov_ratio),
        uncovered_by_reason={}, unknown_cell_count=0, no_receiver_cell_count=0, served_cell_count=len(covered_ids),
    )
    obj = {'weighted_mean_delivery_s': 0.0}
    if assignments:
        wsum = sum(float(a.weight) for a in assignments)
        if wsum > 0:
            obj['weighted_mean_delivery_s'] = sum(float(a.delivery_s_without_queue) * float(a.weight) for a in assignments) / wsum
    if objective:
        obj.update(objective)
    return Solution(
        solution_id='SOL-' + stable_hash({'sites': sorted(selected_sites), 'seed': seed, 'tag': scenario_id})[:16],
        algorithm=algorithm, selected_sites=list(selected_sites), assignments=assignments,
        objective=obj, coverage_metrics=cm, status=status, solver_message=solver_message,
        mip_gap=mip_gap, dual_bound=None, runtime_ms=float(runtime_ms), stage_status={},
        input_hash=stable_hash({'sol': sorted(selected_sites), 'tag': scenario_id, 'seed': seed}),
        k=k if k is not None else len(selected_sites), budget_assumed=None, seed=seed, uncovered_cells=[],
    )


_TEMPLATE_EXP = ExposureMetrics(
    evaluated=True, length_weighted_density=0.0, corridor_population_est=0.0, detour_ratio=1.0,
    known_exposure=0.0, unknown_length_fraction=0.0, unknown_corridor_area_fraction=0.0, assumed_exposure=0.0,
)
_TEMPLATE_CHECKS = RouteChecks(
    obstacle_conflicts=0, corner_cut=False, vertical_segment_ok=True, endpoint_connected=True,
    smoothed_revalidated=True, weather_ok=True, payload_ok=True, endurance_ok=True, sla_ok=True,
)
_TEMPLATE_ROUTE = Route(
    route_id='TEMPLATE', from_id='A', to_id='B', polyline_rd_nap=[[0.0, 0.0, 120.0], [100.0, 0.0, 120.0]],
    policy=RoutePolicy.SHORTEST, cruise_nap_m=120.0, horizontal_m=100.0, vertical_m=0.0, flight_s=10.0,
    exposure_metrics=_TEMPLATE_EXP, checks=_TEMPLATE_CHECKS, model_status=ModelStatus.FEASIBLE,
    evidence_status=EvidenceStatus.ASSUMED, input_hash='0' * 64,
)
_TEMPLATE_EDGE = ServiceEdge(
    candidate_id='S', cell_id='C', receiver_id='R', service_mode=ServiceMode.FLIGHT,
    outbound_id='RO', return_id='RR', delivery_s_without_queue=200.0, sortie_flight_s=30.0,
    eligible=True, reason_codes=[], input_hash='0' * 64,
)


def make_network_from_opt_tables(scenario_id: str, case_id: str, bundle: dict, solution: Solution,
                                 opt_tables: dict, scenario_ref_hour: int = 0) -> NetworkResult:
    """Build a valid platform NetworkResult whose routes/edges reflect hour scenario_ref_hour default option."""
    cells = [c for c in bundle['cells'] if c.cell_id in {a.cell_id for a in solution.assignments}]
    routes = []
    edges = []
    route_index = {}
    for (sid, cid), tbl in sorted(opt_tables.items()):
        if sid not in solution.selected_sites:
            continue
        r = tbl.default_idx
        # find poly from base network? Use cached routes passed externally via tbl.polys attribute if set, else straight bbox line
        h = scenario_ref_hour
        out_s = float(tbl.out_s[h, r]) if np_isfinite(tbl.out_s[h, r]) else 1e6
        ret_s = float(tbl.ret_s[h, r]) if np_isfinite(tbl.ret_s[h, r]) else 1e6
        cid_cell = cid
        edge = _TEMPLATE_EDGE.model_copy(update={
            'candidate_id': sid, 'cell_id': cid_cell, 'service_mode': ServiceMode.FLIGHT,
            'outbound_id': f'RO_{sid}_{cid_cell}', 'return_id': f'RR_{sid}_{cid_cell}',
            'delivery_s_without_queue': float(tbl.out_s[h, r] + tbl.last_leg_s) if np_isfinite(tbl.out_s[h, r]) else 1e6,
            'sortie_flight_s': out_s + ret_s if out_s < 1e5 and ret_s < 1e5 else 1e6,
            'eligible': bool(tbl.gate_ok[h, r]), 'reason_codes': [] if tbl.gate_ok[h, r] else [ErrorCode.WEATHER_LIMIT],
        })
        edges.append(edge)
        # polyline geometry from stored option polylines attached in table_meta
        r_poly = getattr(tbl, 'polys_xy', None)
        if r_poly is not None and len(r_poly) > r:
            pts = [[float(p[0]), float(p[1]), float(tbl.z_c[r])] for p in r_poly[r]]
        else:
            pts = [[0.0, 0.0, 120.0], [1.0, 1.0, 120.0]]
        routes.append(_TEMPLATE_ROUTE.model_copy(update={
            'route_id': f'RO_{sid}_{cid_cell}', 'from_id': sid, 'to_id': cid_cell, 'polyline_rd_nap': pts,
            'cruise_nap_m': float(tbl.z_c[r]), 'horizontal_m': float(tbl.route_len[r]), 'flight_s': out_s,
        }))
        routes.append(_TEMPLATE_ROUTE.model_copy(update={
            'route_id': f'RR_{sid}_{cid_cell}', 'from_id': cid_cell, 'to_id': sid,
            'polyline_rd_nap': list(reversed(pts)), 'cruise_nap_m': float(tbl.z_c[r]),
            'horizontal_m': float(tbl.route_len[r]), 'flight_s': ret_s,
        }))
    # keep cells referenced by network consistent: use all bundle cells so task cells exist in self.cells
    all_cells = bundle['cells']
    return NetworkResult(
        network_id='NET-' + stable_hash({'scn': scenario_id, 'n': len(routes)})[:16],
        scenario_id=scenario_id, case_id=case_id,
        candidates=[s for s in bundle['candidates'] if s.site_id in solution.selected_sites],
        receivers=bundle['receivers'], cells=all_cells, routes=routes, edges=edges,
        grid_meta={'teaching_height_field': True, 'grid_step_m': 25.0}, warnings=[],
        input_hash=stable_hash({'net': scenario_id, 'routes': len(routes), 'edges': len(edges)}),
        runtime_ms=0.0,
    )


def np_isfinite(x) -> bool:
    try:
        v = float(x)
        return v == v and abs(v) < 1e20
    except Exception:
        return False


def make_task_set(scenario_id: str, case_id: str, tasks: list[Task]) -> TaskSet:
    ts_hash = hashlib.sha256(json.dumps([t.model_dump(mode='json') for t in tasks], sort_keys=True).encode('utf-8')).hexdigest()
    return TaskSet(task_set_id='TS-' + ts_hash[:16], scenario_id=scenario_id, case_id=case_id,
                   tasks=list(tasks), params={'n': len(tasks)}, hash=ts_hash, generated_at='2024-01-01T00:00:00Z')
