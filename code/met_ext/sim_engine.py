# -*- coding: utf-8 -*-
"""Dynamic meteorological discrete-event engine extending platform lowair.simulation.engine._Engine.

Design principles (validated by tests):
- Never modifies lowair source files; subclasses platform _Engine and reuses its dispatchers,
  queue discipline, metrics builder, event schema and finalization rules.
- Physics consistency: given the same route geometry and same hour's wind, all strategies share
  the same wind-triangle travel-time model. Strategies differ ONLY in their decision rules:
  gate at release/dispatch, whether they re-select corridors/altitudes, forecast pre-positioning,
  and whether they divert in flight when conditions turn hazardous.
- Fair exposure audit: airborne seconds spent in orange/red route-weather states are integrated
  AFTER the run from platform TAKEOFF and LANDED event timestamps, identically for every strategy.
"""
import time
from collections import Counter
from typing import Any, Sequence

import numpy as np

from lowair.schemas import (
    AircraftConfig, Assignment, NetworkResult, SimulationConfig, SimulationResult,
    Solution, TaskSet,
)
from lowair.schemas.common import ErrorCode, EventType, ServiceMode, TaskStatus
from lowair.simulation.engine import HORIZON_EPS, _Engine, rec_task
from lowair.simulation.metrics import build_metrics


class PairOptTable:
    """Precomputed hourly arrays for one (site_id, cell_id) pair across R candidate route options."""
    def __init__(self, out_s, ret_s, level, m_e_wh, pop_cost, route_len, z_c, default_idx=0,
                 pre_hold=None, node_land_ok=None, gate_ok=None, last_leg_s=0.0, p_over_eta=None, e_budget_wh=2500.0,
                 payload_slope=0.3, max_payload_kg=30.0):
        self.out_s = np.asarray(out_s, dtype=float)
        self.ret_s = np.asarray(ret_s, dtype=float)
        self.level = np.asarray(level, dtype=int)            # physical meteorological route risk level (for audit)
        self.gate_ok = np.ones_like(self.level, dtype=bool) if gate_ok is None else np.asarray(gate_ok, dtype=bool)
        self.m_e_wh = np.asarray(m_e_wh, dtype=float)        # reference-payload energy margin (compat/fallback)
        self.p_over_eta = None if p_over_eta is None else np.asarray(p_over_eta, dtype=float)
        self.e_budget_wh = float(e_budget_wh)
        self.payload_slope = float(payload_slope)
        self.max_payload_kg = float(max_payload_kg)
        self.last_leg_s = float(last_leg_s)
        self.pop_cost = np.asarray(pop_cost, dtype=float)
        self.route_len = np.asarray(route_len, dtype=float)
        self.z_c = np.asarray(z_c, dtype=float)
        self.default_idx = int(default_idx)
        self.pre_hold = np.zeros_like(self.level, dtype=bool) if pre_hold is None else np.asarray(pre_hold, dtype=bool)
        self.allowed_alt_band = np.ones(len(self.z_c), dtype=bool)

    def energy_margin_wh(self, r: int, h: int, mass_kg: float | None = None) -> float:
        if mass_kg is None or self.p_over_eta is None:
            return float(self.m_e_wh[h, r])
        pf = 1.0 + self.payload_slope * (float(mass_kg) / max(self.max_payload_kg, 1e-6))
        e_req = self.p_over_eta[h, r] * (self.out_s[h, r] + self.ret_s[h, r]) / 3600.0 * pf
        return float(self.e_budget_wh - (1.0 + 0.1) * e_req)


class DynamicMeteoEngine(_Engine):
    def __init__(
        self,
        scenario_id: str,
        solution: Solution,
        network: NetworkResult,
        task_set: TaskSet,
        config: SimulationConfig,
        aircraft: AircraftConfig,
        env_spec,
        opt_tables: dict[tuple[str, str], PairOptTable],
        weather_arrays: dict,
        policy: str = 'S2_hourly_gate',
        hour_len_s: float = 3600.0,
        meteo_bin_s: float = 600.0,
        max_hold_s: float = 7200.0,
        tick_s: float = 60.0,
        # weights for S3 option selection (generalized seconds)
        w_pop_s_per_unit: float = 0.0,
        w_risk_s_per_level: float = 180.0,
        static_snapshot_ok: bool = True,
        hourly_static_ok: np.ndarray | None = None,
        alt_diversion_s: dict | None = None,
        diversion_recovery_s: float = 600.0,
        ground_recovery_after_alt_s: float = 900.0,
        allowed_variants_set=None,
        use_age_gate: bool = True,
        use_preposition_flag: bool = True,
    ) -> None:
        self._opt_tables = opt_tables
        self._weather_arrays = weather_arrays
        self._env_spec = env_spec
        self.policy = str(policy)
        self._hour_len = float(hour_len_s)
        self._bin_len = float(meteo_bin_s)
        self._s2_gate_cache: dict[int, bool] = {}
        self._max_hold_s = float(max_hold_s)
        self._tick_s = float(tick_s)
        self.w_pop_s = float(w_pop_s_per_unit)
        self.w_risk_s = float(w_risk_s_per_level)
        self._static_snapshot_ok = bool(static_snapshot_ok)
        self._hourly_static_ok = hourly_static_ok  # optional array (H,) for daily static variant
        self._alt_diversion_s = alt_diversion_s or {}  # (task-independent) or per (site_id, cell_id, h, r) fallback computed below
        self._diversion_recovery_s = float(diversion_recovery_s)
        self._ground_recovery_after_alt_s = float(ground_recovery_after_alt_s)
        self._allowed_variants_set = allowed_variants_set
        self._use_age_gate = bool(use_age_gate)
        self._use_preposition_flag = bool(use_preposition_flag)

        super().__init__(scenario_id, solution, network, task_set, config, aircraft)
        self._rec_opt: dict[str, int] = {}           # task_id -> chosen option index r
        self._rec_level_idx: dict[str, int] = {}     # task_id -> opt table for post-run audit
        self._hold_since: dict[str, float] = {}
        self.diversion_abort_count = 0
        self.diversion_return_land_count = 0
        self.diverted_task_ids: set[str] = set()
        self.preposition_block_count = 0
        self.requeue_precheck_count = 0
        self.pretakeoff_switch_count = 0

    def _hour_index(self, t: float) -> int:
        # indexes 10-min (or meteo_bin_s) meteorological bins along first axis of PairOptTable arrays
        h = int(float(t) // self._bin_len)
        return max(0, min(self._n_hours_max(), h))

    def _n_hours_max(self) -> int:
        return max(0, len(self._weather_arrays['u120']) - 1)

    def _resolve(self, rec) -> ErrorCode | None:
        # Geometry & assignment resolution only; weather eligibility is evaluated dynamically at release/dispatch.
        assignment = self.assignments.get(rec.cell_id)
        if assignment is None:
            return ErrorCode.NO_RECEIVER if rec.cell_id in self.cells else ErrorCode.NO_PATH
        rec.site_id = assignment.site_id
        rec.service_mode = assignment.service_mode
        edge = self.edges_by_pair.get((rec.site_id, rec.cell_id))
        if assignment.service_mode is ServiceMode.FLIGHT:
            if edge is None:
                return ErrorCode.NO_PATH
            if rec.mass_kg_assumed > float(self.aircraft.max_payload_kg):
                return ErrorCode.PAYLOAD_LIMIT
        rec.loading_s = float(self.aircraft.loading_s)
        rec.handover_s = float(self.aircraft.handover_s)
        rec.turnaround_s = float(self.aircraft.turnaround_s)
        rec.last_leg_s = 0.0
        # derive last_leg_s from assignment and base calm flight durations in edge/network routes
        out_r = self.routes.get(edge.outbound_id) if (edge and edge.outbound_id) else None
        in_r = self.routes.get(edge.return_id) if (edge and edge.return_id) else None
        base_out = float(out_r.flight_s) if out_r is not None else 120.0
        base_ret = float(in_r.flight_s) if in_r is not None else 120.0
        rec.outbound_s = base_out
        rec.return_s = base_ret
        planned = float(assignment.delivery_s_without_queue) if assignment.delivery_s_without_queue is not None else (
            rec.loading_s + base_out + rec.handover_s
        )
        rec.last_leg_s = max(0.0, planned - (rec.loading_s + base_out + rec.handover_s))
        tpair = self._opt_tables.get((rec.site_id, rec.cell_id))
        if tpair is not None:
            rec.last_leg_s = tpair.last_leg_s
        rec.service_s = rec.loading_s + base_out + rec.handover_s + rec.last_leg_s
        rec.sortie_s = base_out + base_ret
        return None

    def _option_allowed(self, t: PairOptTable, r: int, h: int, rec=None) -> bool:
        if self._allowed_variants_set is not None and hasattr(t, 'variants') and t.variants[r] not in self._allowed_variants_set:
            return False
        if float(t.out_s[h, r]) >= 9e4:
            return False
        ok_arr = t.gate_ok if self._use_age_gate else getattr(t, 'gate_ok_no_age', t.gate_ok)
        if not ok_arr[h, r]:
            return False
        mass_kg = rec.mass_kg_assumed if rec is not None else None
        if t.energy_margin_wh(r, h, mass_kg) < 0.0:
            return False
        if not t.allowed_alt_band[r]:
            return False
        if self._use_preposition() and self._use_preposition_flag and t.pre_hold[h, r]:
            return False
        return True

    def _use_preposition(self) -> bool:
        return self.policy.startswith('S3')

    def _static_ok_for(self, rec, h: int) -> bool:
        s = self._static_snapshot_ok
        if isinstance(s, dict):
            return bool(s.get((rec.site_id, rec.cell_id), True))
        return bool(s)

    def _daily_ok_for(self, rec, h: int) -> bool:
        s = self._hourly_static_ok
        if s is None:
            return self._static_ok_for(rec, h)
        if isinstance(s, (list, tuple)):
            d_idx = int((h * self._bin_len) // 86400.0)
            d_idx = max(0, min(len(s) - 1, d_idx))
            d = s[d_idx]
            if isinstance(d, dict):
                return bool(d.get((rec.site_id, rec.cell_id), True))
            return bool(d)
        return bool(s[h])

    def _allowed_for_dispatch(self, rec, now: float) -> bool:
        t = self._opt_tables.get((rec.site_id, rec.cell_id))
        if t is None:
            return False
        h = self._hour_index(now)
        if self.policy == 'S0_no_wx':
            r0 = t.default_idx
            return (float(t.out_s[h, r0]) < 9e4) and (t.energy_margin_wh(r0, h, rec.mass_kg_assumed if rec is not None else None) >= 0.0)
        if self.policy in ('S1_platform_static', 'S1_static_window'):
            return self._static_ok_for(rec, h)
        if self.policy == 'S1_daily_static':
            return self._daily_ok_for(rec, h)
        if self.policy in ('S2_hourly_gate', 'S2_fixed_gate'):
            hr_key = int(float(now) // self._hour_len)
            key3 = (rec.site_id if rec is not None else None, rec.cell_id if rec is not None else None, hr_key)
            if key3 not in self._s2_gate_cache:
                r0 = t.default_idx
                ok_arr = t.gate_ok if self._use_age_gate else getattr(t, 'gate_ok_no_age', t.gate_ok)
                pre_ok = not (self._use_preposition() and self._use_preposition_flag and t.pre_hold[h, r0])
                self._s2_gate_cache[key3] = bool(ok_arr[h, r0] and float(t.out_s[h, r0]) < 9e4 and pre_ok and t.allowed_alt_band[r0])
            r0 = t.default_idx
            mass_kg = rec.mass_kg_assumed if rec is not None else None
            return bool(self._s2_gate_cache[key3] and t.energy_margin_wh(r0, h, mass_kg) >= 0.0)
        if self.policy == 'S_wind10_only':
            r0 = t.default_idx
            mass_kg = rec.mass_kg_assumed if rec is not None else None
            u10_now = float(self._weather_arrays['u10'][min(h, len(self._weather_arrays['u10']) - 1)])
            return bool(u10_now <= float(self._env_spec.max_wind_mps) and float(t.out_s[h, r0]) < 9e4
                        and t.energy_margin_wh(r0, h, mass_kg) >= 0.0)
        # S3 family: corridor/altitude re-selection across all route options
        for r in range(len(t.z_c)):
            if self._option_allowed(t, r, h, rec):
                return True
        return False

    def _select_option(self, rec, now: float) -> int:
        t = self._opt_tables[(rec.site_id, rec.cell_id)]
        h = self._hour_index(now)
        if self.policy in ('S0_no_wx', 'S1_platform_static', 'S1_static_window', 'S1_daily_static', 'S2_hourly_gate', 'S2_fixed_gate', 'S_wind10_only'):
            return t.default_idx
        best_r = t.default_idx
        best_cost = float('inf')
        for r in range(len(t.z_c)):
            if not self._option_allowed(t, r, h, rec):
                continue
            horiz_t = float(t.out_s[h, r] + t.ret_s[h, r])
            cost = horiz_t + self.w_pop_s * float(t.pop_cost[r]) + self.w_risk_s * float(t.level[h, r])
            # deterministic tie-break by smaller option index
            if cost < best_cost - 1e-9:
                best_cost = cost
                best_r = r
        return best_r

    def _refresh_rec_times(self, rec, r: int, now: float) -> None:
        t = self._opt_tables[(rec.site_id, rec.cell_id)]
        h = self._hour_index(now)
        rec.outbound_s = float(t.out_s[h, r])
        rec.return_s = float(t.ret_s[h, r])
        rec.loading_s = float(self.aircraft.loading_s)
        rec.handover_s = float(self.aircraft.handover_s)
        rec.turnaround_s = float(self.aircraft.turnaround_s)
        rec.last_leg_s = t.last_leg_s
        rec.service_s = rec.loading_s + rec.outbound_s + rec.handover_s + rec.last_leg_s
        rec.sortie_s = rec.outbound_s + rec.return_s
        self._rec_opt[rec.task_id] = r
        self._rec_level_idx[rec.task_id] = r

    def _on_release(self, rec) -> None:
        # Cells without assignment or non-weather reject: delegate directly to platform native release handling
        if rec.reject_reason is not None or rec.site_id is None or (rec.site_id, rec.cell_id) not in self._opt_tables:
            super()._on_release(rec)
            return
        r = self._select_option(rec, self.env.now) if self.policy.startswith('S3') else self._opt_tables[(rec.site_id, rec.cell_id)].default_idx
        if (rec.site_id, rec.cell_id) in self._opt_tables:
            self._refresh_rec_times(rec, r, self.env.now)
            # For non-S0 policies, rec.reject_reason only non-weather reasons (payload/geometry); weather gate at dispatch
            hh_rel = self._hour_index(self.env.now)
            if self.policy in ('S1_platform_static', 'S1_static_window') and not self._static_ok_for(rec, hh_rel):
                rec.reject_reason = ErrorCode.WEATHER_LIMIT
            elif self.policy == 'S1_daily_static' and not self._daily_ok_for(rec, hh_rel):
                rec.reject_reason = ErrorCode.WEATHER_LIMIT
            elif self.policy != 'S0_no_wx':
                if rec.reject_reason in (ErrorCode.WEATHER_LIMIT, ErrorCode.ENDURANCE_LIMIT):
                    rec.reject_reason = None
        super()._on_release(rec)

    def dispatchable(self, rec, now: float) -> bool:
        return self._allowed_for_dispatch(rec, now)

    def next_expiry(self, dispatcher, now: float) -> float | None:
        if not dispatcher.queue:
            return None
        # Wake at next meteorological bin boundary to re-check weather-held queue
        rem = self._bin_len - (float(now) % self._bin_len)
        return max(1.0, min(rem, self._bin_len))

    def expire(self, dispatcher, now: float) -> None:
        # Cancel tasks still queued and gated off at `now` once cumulative wait since release reaches max_hold_s.
        # Timer is measured from release_s (never reset by transient gate-open intervals).
        for rec in list(dispatcher.queue):
            allowed = self._allowed_for_dispatch(rec, now)
            if (not allowed) and (float(now) - float(rec.release_s) >= self._max_hold_s):
                self._reject(rec, ErrorCode.WEATHER_LIMIT)

    def serve(self, rec, drone_id: str):
        # Re-check gate at actual serve start; if gate closed since pick, re-queue cleanly.
        now = float(self.env.now)
        if not self._allowed_for_dispatch(rec, now):
            self.requeue_precheck_count += 1
            rec.in_queue = True
            self.dispatchers[rec.site_id].enqueue(rec)
            self.dispatchers[rec.site_id].release(drone_id)
            self.observe_queue()
            return

        # Ensure site assignment & service_mode set correctly
        if rec.site_id is None:
            assignment = self.assignments.get(rec.cell_id)
            if assignment is not None:
                rec.site_id = assignment.site_id
        r = self._select_option(rec, now)
        self._refresh_rec_times(rec, r, now)
        rec.drone_id = drone_id

        if self.policy in ('S0_no_wx', 'S1_platform_static', 'S1_static_window', 'S1_daily_static', 'S2_hourly_gate', 'S2_fixed_gate', 'S_wind10_only'):
            # Use platform native serve unchanged -> bit-for-bit native semantics given these leg times
            yield from super().serve(rec, drone_id)
            return

        # S3 family custom serve with en-route monitoring and nearest safe diversion
        enroute_divert = (self.policy != 'S3_no_diversion')
        rec.status = TaskStatus.LOADING
        rec.loading_at = now
        self._emit(EventType.LOADING, rec=rec, payload={'loading_s': rec.loading_s, 'policy': self.policy})
        if not (yield from self._sleep(rec.loading_s)):
            self.dispatchers[rec.site_id].release(drone_id)
            return

        # Pre-takeoff weather re-check after ground loading: try re-selecting another feasible corridor/height first
        t = self._opt_tables[(rec.site_id, rec.cell_id)]
        hh_now = self._hour_index(self.env.now)
        if not self._option_allowed(t, r, hh_now, rec):
            best_alt_r, best_alt_cost = None, float('inf')
            for r_alt in range(len(t.z_c)):
                if self._option_allowed(t, r_alt, hh_now, rec):
                    c_alt = float(t.out_s[hh_now, r_alt] + t.ret_s[hh_now, r_alt]) + self.w_pop_s * float(t.pop_cost[r_alt]) + self.w_risk_s * float(t.level[hh_now, r_alt])
                    if c_alt < best_alt_cost - 1e-9:
                        best_alt_cost, best_alt_r = c_alt, r_alt
            if best_alt_r is not None:
                self.pretakeoff_switch_count += 1
                r = best_alt_r
                self._refresh_rec_times(rec, r, self.env.now)
            else:
                self.requeue_precheck_count += 1
                rec.status = TaskStatus.QUEUED
                self.dispatchers[rec.site_id].enqueue(rec)
                self.dispatchers[rec.site_id].release(drone_id)
                self.observe_queue()
                return

        # OUTBOUND flight with sub-interval checks
        rec.status = TaskStatus.OUTBOUND
        rec.takeoff_at = float(self.env.now)
        self._emit(EventType.TAKEOFF, rec=rec, payload={'outbound_s': rec.outbound_s, 'opt': r, 'z_c': float(t.z_c[r])})
        outcome = yield from self._fly_segment(rec, r, rec.outbound_s, enroute_divert, phase='outbound')
        if outcome == 'stopped':
            self.dispatchers[rec.site_id].release(drone_id)
            return
        if outcome == 'diverted_abort':
            # Undelivered customer task aborted due to severe en-route weather; aircraft landed at alternate
            self.diversion_abort_count += 1
            self.diverted_task_ids.add(rec.task_id)
            self._reject(rec, ErrorCode.WEATHER_LIMIT)
            rec.status = TaskStatus.REJECTED
            self._emit(EventType.LANDED, rec=rec, payload={'reason': 'emergency_divert_landed', 'alt_landing': True})
            yield from self._sleep(self._turnaround_plus_recovery(alt=True))
            self.dispatchers[rec.site_id].release(drone_id)
            self.observe_queue()
            return

        # Handover and ground last-leg proxy (aircraft waits on ground)
        rec.status = TaskStatus.HANDOVER
        rec.handover_at = float(self.env.now)
        self._emit(EventType.HANDOVER, rec=rec, payload={'handover_s': rec.handover_s, 'last_leg_s': rec.last_leg_s})
        if not (yield from self._sleep(rec.handover_s)):
            self.dispatchers[rec.site_id].release(drone_id)
            return
        if not (yield from self._sleep(rec.last_leg_s)):
            self.dispatchers[rec.site_id].release(drone_id)
            return

        self._mark_delivered(rec)
        rec.status = TaskStatus.RETURNING
        rec.returning_at = float(self.env.now)
        self._emit(EventType.RETURNING, rec=rec, payload={'return_s': rec.return_s, 'opt': r})

        outcome = yield from self._fly_segment(rec, r, rec.return_s, enroute_divert, phase='return')
        if outcome == 'stopped':
            self.dispatchers[rec.site_id].release(drone_id)
            return
        if outcome == 'diverted_return':
            self.diversion_return_land_count += 1
            self.diverted_task_ids.add(rec.task_id)
            self._emit(EventType.LANDED, rec=rec, payload={'reason': 'aircraft_divert_after_delivery', 'alt_landing': True})
            yield from self._sleep(self._turnaround_plus_recovery(alt=True))
            self.dispatchers[rec.site_id].release(drone_id)
            self.observe_queue()
            return

        rec.landed_at = float(self.env.now)
        self._emit(EventType.LANDED, rec=rec, payload={'alt_landing': False})
        yield from self._sleep(rec.turnaround_s)
        rec.status = TaskStatus.TURNAROUND_COMPLETE
        self.dispatchers[rec.site_id].release(drone_id)
        self.observe_queue()

    def _turnaround_plus_recovery(self, alt: bool = True) -> float:
        base_t = float(self.aircraft.turnaround_s)
        return base_t + (self._ground_recovery_after_alt_s if alt else self._diversion_recovery_s)

    def _fly_segment(self, rec, r: int, duration_s: float, enable_divert: bool, phase: str):
        """Advance flight in tick_s steps; returns 'done', 'stopped', 'diverted_abort', 'diverted_return'."""
        rem = float(duration_s)
        total = max(float(duration_s), 1.0)
        t = self._opt_tables[(rec.site_id, rec.cell_id)]
        while rem > 1e-6:
            dt = min(self._tick_s, rem)
            ok = yield from self._sleep(dt)
            if not ok:
                return 'stopped'
            rem -= dt
            if not enable_divert:
                continue
            now = float(self.env.now)
            h = self._hour_index(now)
            lv = int(t.level[h, r])
            energy_bad = (t.energy_margin_wh(r, h, rec.mass_kg_assumed) < 0.0)
            if lv >= 2 or energy_bad:
                frac_done = max(0.0, min(1.0, 1.0 - rem / total))
                div_s = self._estimate_diversion_s(rec, r, h, phase, frac_done)
                if div_s > 0:
                    yield from self._sleep(div_s)
                return ('diverted_abort' if phase == 'outbound' else 'diverted_return')
        return 'done'

    def _estimate_diversion_s(self, rec, r: int, h: int, phase: str, frac_done: float) -> float:
        key = (rec.site_id, rec.cell_id, r)
        base_div = self._alt_diversion_s.get(key)
        if base_div is not None:
            arr = base_div
            hh = min(max(0, int(h)), len(arr) - 1)
            ref_s = float(arr[hh, 0 if phase == 'outbound' else 1])
            scale = (0.45 + 0.55 * frac_done) if phase == 'outbound' else (0.4 + 0.6 * frac_done)
            return max(15.0, ref_s * scale)
        leg_s = rec.outbound_s if phase == 'outbound' else rec.return_s
        return max(20.0, leg_s * (0.5 if phase == 'outbound' else 0.35))


def run_dynamic_simulation(
    scenario_id: str,
    solution: Solution,
    network: NetworkResult,
    task_set: TaskSet,
    config: SimulationConfig,
    aircraft: AircraftConfig,
    env_spec,
    opt_tables: dict,
    weather_arrays: dict,
    policy: str,
    meteo_bin_s: float = 600.0,
    **engine_kwargs,
) -> tuple[SimulationResult, dict]:
    started = time.perf_counter()
    eng = DynamicMeteoEngine(
        scenario_id, solution, network, task_set, config, aircraft, env_spec,
        opt_tables, weather_arrays, policy=policy, meteo_bin_s=meteo_bin_s, **engine_kwargs,
    )
    eng._prepare()
    for rec in eng.records:
        eng.env.process(eng._release_process(rec))
    for site_id in sorted(eng.dispatchers):
        eng.env.process(eng.dispatchers[site_id].run())

    n_hours = int(np.ceil(float(eng.config.horizon_s) / eng._hour_len))
    cursor = 0
    hourly_rows = []
    L = eng._hour_len
    for h in range(n_hours):
        target = min(eng.stop_s + HORIZON_EPS, (h + 1) * L)
        eng.env.run(until=target)
        window_events = [ev for ev in eng.events[cursor:] if h * L <= ev.time_s < (h + 1) * L]
        cursor = len(eng.events)
        hourly_rows.append({
            'hour': h,
            'delivered_events': sum(1 for ev in window_events if getattr(ev.type, 'value', str(ev.type)) == 'delivered'),
            'rejected_events': sum(1 for ev in window_events if getattr(ev.type, 'value', str(ev.type)) == 'rejected'),
            'queue_at_hour_end': sum(len(d.queue) for d in eng.dispatchers.values()),
        })
        if target >= eng.stop_s:
            break
        for d in eng.dispatchers.values():
            d.wake()
    eng.env.run(until=eng.stop_s + HORIZON_EPS)
    eng._finalize()
    eng.events.sort(key=lambda e: (e.time_s, e.sequence))

    delivered = [r for r in eng.records if r.delivered]
    on_time = [r for r in delivered if r.delivered_at is not None and r.delivered_at <= r.due_s]
    local_delivered = [r for r in delivered if r.service_mode is ServiceMode.LOCAL]
    flight_delivered = [r for r in delivered if r.service_mode is ServiceMode.FLIGHT]
    released_records = [r for r in eng.records if r.released]
    unfinished_records = [r for r in released_records if not r.delivered and not r.rejected]
    metrics = build_metrics(
        released=len(released_records),
        not_released=sum(1 for r in eng.records if not r.released),
        delivered=len(delivered),
        on_time=len(on_time),
        rejected=sum(1 for r in eng.records if r.rejected),
        unfinished=len(unfinished_records),
        local_delivered=len(local_delivered),
        flight_delivered=len(flight_delivered),
        delivery_times=[float(r.delivered_at) - r.release_s for r in delivered if r.delivered_at is not None],
        total_drones=eng.total_drones,
        peak_queue=eng.peak_queue,
    )
    result = SimulationResult(
        result_id=eng.result_id, solution_id=solution.solution_id, task_set_id=task_set.task_set_id,
        scenario_id=scenario_id, events=eng.events, task_states=[rec_task(r) for r in eng.records],
        metrics=metrics, config=config, input_hash=eng.input_hash,
        runtime_ms=(time.perf_counter() - started) * 1000.0, warnings=list(eng.warnings),
    )

    exposure = _audit_airborne_exposure(
        eng.events, eng.records, eng._rec_opt, opt_tables, eng._bin_len,
        len(weather_arrays['u120']), eng.stop_s, weather_arrays.get('metar_age_min'),
    )
    hx = exposure.pop('_hourly_lists', None)
    if hx is not None:
        for h_row in hourly_rows:
            hh = int(h_row['hour'])
            h_row['red_air_s'] = round(hx['red'][hh], 2) if hh < len(hx['red']) else 0.0
            h_row['or_red_air_s'] = round(hx['or_red'][hh], 2) if hh < len(hx['or_red']) else 0.0
            h_row['unobs_air_s'] = round(hx['unobs'][hh], 2) if hh < len(hx['unobs']) else 0.0
    extra = {
        'policy': policy,
        'metrics': metrics.model_dump(mode='json'),
        'reason_code_counts': dict(Counter(str(r.reason) for r in eng.records if r.reason is not None)),
        'diversion_abort_delivery_count': eng.diversion_abort_count,
        'diversion_return_land_count': eng.diversion_return_land_count,
        'diverted_task_total': len(eng.diverted_task_ids),
        'requeue_precheck_count': eng.requeue_precheck_count,
        'pretakeoff_switch_count': eng.pretakeoff_switch_count,
        'airborne_exposure': exposure,
        'rec_opt_by_task': dict(eng._rec_opt),
        'hourly_rows': hourly_rows,
        'total_tasks': len(eng.records),
        'wall_ms': (time.perf_counter() - started) * 1000.0,
    }
    return result, extra


def _audit_airborne_exposure(events, records, rec_opt, opt_tables, bin_len_s, n_bins, stop_s, metar_age_min=None):
    """Integrate pure-flight intervals [TAKEOFF->HANDOVER] and [RETURNING->LANDED] against route risk bins.

    Excludes ground handover/last-leg waiting identically for native serve and S3 custom serve.
    Unobserved airborne time = flight time in bins whose causal METAR age > 60 min or missing.
    """
    rec_by_id = {r.task_id: r for r in records}
    open_seg = {}
    intervals = []
    for ev in sorted(events, key=lambda e: (e.time_s, e.sequence)):
        val = getattr(ev.type, 'value', str(ev.type))
        tid = ev.task_id
        if tid is None:
            continue
        if val == 'takeoff':
            open_seg[tid] = float(ev.time_s)
        elif val == 'handover' and tid in open_seg:
            t0 = open_seg.pop(tid)
            t1 = min(float(ev.time_s), float(stop_s))
            if t1 > t0:
                intervals.append((t0, t1, tid))
        elif val == 'returning':
            open_seg[tid] = float(ev.time_s)
        elif val == 'landed' and tid in open_seg:
            t0 = open_seg.pop(tid)
            t1 = min(float(ev.time_s), float(stop_s))
            if t1 > t0:
                intervals.append((t0, t1, tid))
    for tid, t0 in open_seg.items():
        t1 = float(stop_s)
        if t1 > t0:
            intervals.append((t0, t1, tid))

    max_clock_h = int(float(stop_s) // 3600.0) + 3
    hr_red = [0.0] * max_clock_h
    hr_or = [0.0] * max_clock_h
    hr_un = [0.0] * max_clock_h

    total_air_s = 0.0
    red_s = 0.0
    or_red_s = 0.0
    unobs_s = 0.0
    sorties_by_tid = {}
    for (t0, t1, tid) in intervals:
        rec = rec_by_id.get(tid)
        if rec is None or rec.site_id is None:
            continue
        t = opt_tables.get((rec.site_id, rec.cell_id))
        if t is None:
            continue
        r = rec_opt.get(tid, t.default_idx)
        r = min(max(0, r), t.level.shape[1] - 1)
        total_air_s += (t1 - t0)
        st = sorties_by_tid.setdefault(tid, [False, False, False])
        b_start = max(0, int(t0 // bin_len_s) - 1)
        b_end = min(n_bins - 1, int(t1 // bin_len_s) + 1)
        for b in range(b_start, b_end + 1):
            a = max(t0, b * bin_len_s)
            c = min(t1, (b + 1) * bin_len_s)
            if c <= a:
                continue
            lv = int(t.level[b, r])
            is_un = False
            if metar_age_min is not None:
                age_v = float(metar_age_min[b])
                if age_v != age_v or age_v > 60.0:
                    is_un = True
            if lv == 3:
                red_s += (c - a)
                st[0] = True
            if lv >= 2:
                or_red_s += (c - a)
                st[1] = True
            if is_un:
                unobs_s += (c - a)
            c_start = max(0, int(a // 3600.0))
            c_end = min(int(max(a, c - 1e-9) // 3600.0), max_clock_h - 1)
            for ch in range(c_start, c_end + 1):
                ov = max(0.0, min(c, (ch + 1) * 3600.0) - max(a, ch * 3600.0))
                if ov <= 0:
                    continue
                if lv == 3:
                    hr_red[ch] += ov
                if lv >= 2:
                    hr_or[ch] += ov
                if is_un:
                    hr_un[ch] += ov

    sorties_red = sum(1 for st in sorties_by_tid.values() if st[0])
    sorties_or_red = sum(1 for st in sorties_by_tid.values() if st[1])
    sorties_unobs = sum(1 for st in sorties_by_tid.values() if st[2])
    n_sorties = len(sorties_by_tid)
    return {
        'takeoff_count': int(len(intervals)),
        'flight_sorties_audited': int(n_sorties),
        'total_airborne_s': round(total_air_s, 2),
        'airborne_red_s': round(red_s, 2),
        'airborne_orange_or_red_s': round(or_red_s, 2),
        'airborne_red_fraction_of_air_time': round(red_s / total_air_s, 6) if total_air_s > 0 else 0.0,
        'airborne_or_red_fraction_of_air_time': round(or_red_s / total_air_s, 6) if total_air_s > 0 else 0.0,
        'airborne_unobserved_s': round(unobs_s, 2),
        'airborne_unobserved_fraction_of_air_time': round(unobs_s / total_air_s, 6) if total_air_s > 0 else 0.0,
        'sorties_with_red_exposure': int(sorties_red),
        'sorties_with_or_red_exposure': int(sorties_or_red),
        'sorties_with_unobserved': int(sorties_unobs),
        'sorties_red_fraction': round(sorties_red / n_sorties, 6) if n_sorties > 0 else 0.0,
        'sorties_or_red_fraction': round(sorties_or_red / n_sorties, 6) if n_sorties > 0 else 0.0,
        'sorties_unobserved_fraction': round(sorties_unobs / n_sorties, 6) if n_sorties > 0 else 0.0,
        '_hourly_lists': {'red': hr_red, 'or_red': hr_or, 'unobs': hr_un},
    }
