# -*- coding: utf-8 -*-
"""Four-level meteorological risk rules matching paper Table 5 (Class-III initial values).

All numeric thresholds below are the paper's proposed Class-III initial operating thresholds
(not statutory limits). II-class manufacturer safety-guideline restrictions (e.g. FlyCart 30
prohibiting >=12 m/s, snow, fog) and I-class airspace legality are applied as hard overrides.
"""
from dataclasses import dataclass
import numpy as np
from .wind import ground_speed_triangle, vector_shear_rate

# Class-III initial thresholds calibrated ONLY on 2016-2021 training distribution + manufacturer envelope,
# then frozen for validation (2022-2023), test (2024) and stress (2025) periods.
U_CRUISE = (6.0, 8.0, 10.0)            # 120 m cruise sustained wind: Beaufort 4->5->6 transitions
U_TAKEOFF = (4.5, 6.0, 8.0)            # ground takeoff sustained wind (m/s)
GUST_TAKEOFF = (8.0, 10.5, 13.0)       # ground gust limit (m/s): anchored to Beaufort 5 (8.0), near Beaufort 6 (10.5), >12 m/s envelope margin (13.0)
XC_CRUISE = (4.0, 5.5, 7.0)
XC_TAKEOFF = (3.0, 4.5, 6.0)
S_CRUISE = (0.015, 0.025, 0.040)       # 80-120 m thin-layer vector shear rate (s^-1); rarely reached on smooth ERA5 grid winds
S_CLIMB = (0.03, 0.05, 0.07)           # reported for reference only (cross-sub-layer profile slope, not used in gate)
VIS_CRUISE_MIN = (3000.0, 1500.0, 800.0)  # green >=3000, yellow >=1500, orange >=800, red <800
VIS_TAKEOFF_MIN = (2000.0, 1000.0, 500.0)
CLOUD_MARGIN_CRUISE = (90.0, 60.0, 30.0)  # m above planned top altitude
CLOUD_MARGIN_TAKEOFF = (120.0, 90.0, 60.0)
PRECIP_CRUISE = (2.5, 5.0, 10.0)   # mm/h
PRECIP_TAKEOFF = (1.0, 2.5, 5.0)
T_BANDS = (-10.0, -5.0, 5.0, 35.0, 40.0, 45.0)  # red T<-10 or >45; orange -10..-5 / 40..45; yellow -5..5 / 35..40


def lv_ge_arr(val, y, o, r):
    v = np.asarray(val, dtype=float)
    out = np.zeros(v.shape, dtype=int)
    out = np.where(np.isnan(v), 0, out)
    out = np.where(v >= y, 1, out)
    out = np.where(v >= o, 2, out)
    out = np.where(v >= r, 3, out)
    return out


def lv_vis_arr(vis_m, green_min, y_min, o_min):
    # green >= green_min, yellow in [y_min, green_min), orange in [o_min, y_min), red < o_min
    v = np.asarray(vis_m, dtype=float)
    out = np.zeros(v.shape, dtype=int)
    out = np.where(v < green_min, 1, out)
    out = np.where(v < y_min, 2, out)
    out = np.where(v < o_min, 3, out)
    # NaN visibility = missing observation -> treat as degraded (handled by caller via missing_data flag)
    return out


def lv_temp_arr(t):
    t = np.asarray(t, dtype=float)
    out = np.zeros(t.shape, dtype=int)
    out = np.where((t < 5.0) | (t > 35.0), 1, out)
    out = np.where((t < -5.0) | (t > 40.0), 2, out)
    out = np.where((t < -10.0) | (t > 45.0), 3, out)
    return out


@dataclass(frozen=True)
class AircraftEnvelope:
    """II-class manufacturer-style envelope for simulation (values from verified pages or labeled assumptions)."""
    name: str
    cruise_speed_mps: float
    max_wind_mps: float          # manufacturer max wind spec (II capability ceiling)
    cargo_max_wind_mps: float    # manufacturer safety-guideline limit for cargo operations (<max_wind)
    max_payload_kg: float
    endurance_s: float           # simulation assumption unless anchored
    reserve_ratio: float
    climb_rate_mps: float
    descent_rate_mps: float
    takeoff_s: float
    landing_s: float
    turnaround_s: float
    loading_s: float
    handover_s: float
    snow_fog_prohibited: bool    # manufacturer safety guideline hard restriction
    allow_low_cloud: bool = True


# Medium logistics quad reference anchored on DJI FlyCart 30 verified specs:
# cruise 15 m/s (official range test uniform speed), max wind 12 m/s (spec), cargo guideline <12 m/s & no snow/fog;
# endurance_s=1500 s is a simulation assumption between official full-load hover 1080 s (18 min) and extended range cases.
FC30_REF = AircraftEnvelope(
    name='M-A (FC30参照中型物流多旋翼)',
    cruise_speed_mps=15.0,
    max_wind_mps=12.0,
    cargo_max_wind_mps=11.9,   # guideline 'below 12 m/s'
    max_payload_kg=30.0,
    endurance_s=1500.0,
    reserve_ratio=0.20,
    climb_rate_mps=3.0,
    descent_rate_mps=3.0,
    takeoff_s=20.0,
    landing_s=20.0,
    turnaround_s=120.0,
    loading_s=90.0,
    handover_s=60.0,
    snow_fog_prohibited=True,
)

# Small last-mile quad anchored on platform teaching_quad_2kg + Meituan-style envelope contrast:
# cruise 15 m/s, max wind 10.8 m/s (6 Beaufort lower limit), payload 2.2 kg (M-Drone 4 spec), endurance 1200 s assumed.
SMALL_REF = AircraftEnvelope(
    name='M-B (小型末端配送参照多旋翼)',
    cruise_speed_mps=15.0,
    max_wind_mps=10.8,
    cargo_max_wind_mps=10.8,
    max_payload_kg=2.2,
    endurance_s=1200.0,
    reserve_ratio=0.20,
    climb_rate_mps=3.0,
    descent_rate_mps=3.0,
    takeoff_s=20.0,
    landing_s=20.0,
    turnaround_s=90.0,
    loading_s=60.0,
    handover_s=45.0,
    snow_fog_prohibited=False,   # manufacturer advertises light/moderate snow capability under test conditions
)

# Convert to platform AircraftConfig for base _Engine compatibility
def to_platform_aircraft(env: AircraftEnvelope, fleet_per_site=3):
    from lowair.schemas import AircraftConfig
    return AircraftConfig(
        template_id=env.name,
        cruise_speed_mps=env.cruise_speed_mps,
        climb_rate_mps=env.climb_rate_mps,
        descent_rate_mps=env.descent_rate_mps,
        takeoff_s=env.takeoff_s,
        landing_s=env.landing_s,
        turnaround_s=env.turnaround_s,
        loading_s=env.loading_s,
        handover_s=env.handover_s,
        endurance_s=env.endurance_s,
        reserve_ratio=env.reserve_ratio,
        max_payload_kg=env.max_payload_kg,
        max_wind_mps=env.max_wind_mps,
        fleet_per_site=fleet_per_site,
    )


def state_risk_arrays(w: dict, az_deg: float, z_cruise: float, h_top: float, env: AircraftEnvelope,
                      use_metar_phase: bool = True, data_age_penalty: bool = True, wc_override=None):
    """Vectorized meteorological risk levels for arrays (length H) at given route azimuth & cruise altitude.

    w keys (arrays length H): u10, u80, u120, wd10, wd80, wd120, gust10, precip, rain, t2m,
    vis_m, t_metar, fzra, fzdz, pl, ts, refzra, sn, cloud_bkn_agl_m, metar_age_min, trend_fzra.
    Uses u120 & wd120 for cruise sustained wind/crosswind (native level inside 50-300m), or interpolated
    wind at z_cruise if z_cruise differs from 120 m (log-linear interpolation between u80 and u120).
    """
    n = len(w['u120'])
    u10, u80, u120 = (np.asarray(w[k], dtype=float) for k in ('u10', 'u80', 'u120'))
    wd10, wd80, wd120 = (np.asarray(w[k], dtype=float) for k in ('wd10', 'wd80', 'wd120'))
    gust10 = np.asarray(w['gust10'], dtype=float)
    precip = np.asarray(w['precip'], dtype=float)
    rain = np.asarray(w.get('rain', np.zeros(n)), dtype=float)
    t_era5 = np.asarray(w['t2m'], dtype=float)
    # temperature: prefer causal METAR surface temp, fallback ERA5 t2m
    t_m = np.asarray(w.get('t_metar', np.full(n, np.nan)), dtype=float)
    temp = np.where(np.isnan(t_m), t_era5, t_m)

    # cruise wind speed & direction at z_cruise (default 120 m native)
    if abs(z_cruise - 120.0) < 1e-6:
        uc = u120
        wdc = wd120
    elif abs(z_cruise - 80.0) < 1e-6:
        uc = u80
        wdc = wd80
    else:
        # interpolate wind vector linearly between 80 and 120, extrapolate cautiously via ratio-clipped power law
        frac = np.clip((z_cruise - 80.0) / 40.0, -1.0, 2.0)
        uc = u80 + frac * (u120 - u80)
        uc = np.maximum(uc, 0.0)
        d = (wd120 - wd80 + 180.0) % 360.0 - 180.0
        wdc = (wd80 + frac * d) % 360.0

    from .wind import wind_to_uv
    uce, ucn = wind_to_uv(uc, wdc)
    rad = np.deg2rad(az_deg)
    valong = uce * np.sin(rad) + ucn * np.cos(rad)
    wc = np.abs(uce * np.cos(rad) - ucn * np.sin(rad))
    if wc_override is not None:
        wc = np.asarray(wc_override, dtype=float)

    # vector shear rates: 80-120m (40 m layer) for cruise; 10-80m (70 m layer) for climb
    s_hi = vector_shear_rate(u80, wd80, u120, wd120, 40.0)
    s_lo = vector_shear_rate(u10, wd10, u80, wd80, 70.0)

    vis = np.asarray(w.get('vis_m', np.full(n, 10000.0)), dtype=float)
    fzra = np.asarray(w.get('fzra', np.zeros(n)), dtype=float) if use_metar_phase else np.zeros(n)
    fzdz = np.asarray(w.get('fzdz', np.zeros(n)), dtype=float) if use_metar_phase else np.zeros(n)
    pl = np.asarray(w.get('pl', np.zeros(n)), dtype=float) if use_metar_phase else np.zeros(n)
    ts = np.asarray(w.get('ts', np.zeros(n)), dtype=float) if use_metar_phase else np.zeros(n)
    refzra = np.asarray(w.get('refzra', np.zeros(n)), dtype=float) if use_metar_phase else np.zeros(n)
    sn = np.asarray(w.get('sn', np.zeros(n)), dtype=float)
    liquid_precip = (np.asarray(w.get('ra', np.zeros(n)), dtype=float) > 0) | (rain > 0)
    any_precip = liquid_precip | (np.asarray(precip, dtype=float) > 0) | (pl > 0) | (sn > 0)

    # Cruise sub-levels
    lc_u = lv_ge_arr(uc, *U_CRUISE)
    lc_x = lv_ge_arr(wc, *XC_CRUISE)
    lc_s = lv_ge_arr(s_hi, *S_CRUISE)
    lc_v = lv_vis_arr(vis, *VIS_CRUISE_MIN)
    # missing visibility (NaN) handled as yellow degradation if data_age_penalty
    lc_v = np.where(np.isnan(vis) & data_age_penalty, np.maximum(lc_v, 1), lc_v)
    lc_p = lv_ge_arr(precip, *PRECIP_CRUISE)
    lc_t = lv_temp_arr(temp)
    cloud_bkn = np.asarray(w.get('cloud_bkn_agl_m', np.full(n, np.nan)), dtype=float)
    margin_c = cloud_bkn - h_top
    lc_cloud = np.zeros(n, dtype=int)
    lc_cloud = np.where(margin_c < CLOUD_MARGIN_CRUISE[0], 1, lc_cloud)
    lc_cloud = np.where(margin_c < CLOUD_MARGIN_CRUISE[1], 2, lc_cloud)
    lc_cloud = np.where(margin_c < CLOUD_MARGIN_CRUISE[2], 3, lc_cloud)

    # icing / phase per refined physical rules
    lc_ice = np.zeros(n, dtype=int)
    lc_ice = np.where((0.0 < temp) & (temp <= 2.0) & any_precip, 1, lc_ice)
    low_liquid = (temp <= 0.0) & liquid_precip
    lc_ice = np.where(low_liquid, 2, lc_ice)
    # pure snow at T<=0 without liquid rain and not PL -> yellow (unless precip intensity pushes higher)
    lc_ice = np.where(pl > 0, np.maximum(lc_ice, 2), lc_ice)
    lc_ice = np.where(refzra > 0, np.maximum(lc_ice, 2), lc_ice)
    lc_ice = np.where((fzra > 0) | (fzdz > 0), 3, lc_ice)

    # lightning / thunderstorm proxy from METAR TS (+ trend not counted as observed TS; trend used in S3 pre-position)
    lc_ts = np.where(ts > 0, 3, 0)

    cruise_lv = np.maximum.reduce([lc_u, lc_x, lc_s, lc_v, lc_p, lc_t, lc_cloud, lc_ice, lc_ts])

    # II-class manufacturer envelope hard overrides (gust proxy note: cruise gust not at 120m in ERA5, handled via II max wind check)
    cruise_lv = np.where(uc > env.cargo_max_wind_mps, np.maximum(cruise_lv, 3), cruise_lv)
    # heavy rain manufacturer guideline: 24h rainfall >=25 mm is daily scale; use short-rate severe precip already in PRECIP
    if env.snow_fog_prohibited and use_metar_phase:
        snow_now = np.asarray(w.get('snow_flag', np.zeros(n)), dtype=float) > 0
        fog_now = np.asarray(w.get('fg', np.zeros(n)), dtype=float) > 0
        fog_or_mor_fog = (vis < 1000.0) & (vis >= 0)  # proxy fog threshold note: official fog signal in METAR FG flag used
        cruise_lv = np.where(snow_now | fog_now, 3, cruise_lv)

    # Takeoff / climb risk (node 10 m wind & gust10 & node crosswind & cloud margin relative to top of climb)
    wd10r = np.deg2rad(np.nan_to_num(wd10, nan=0.0))
    u10e = -u10 * np.sin(wd10r); u10n = -u10 * np.cos(wd10r)
    wc10 = np.abs(u10e * np.cos(rad) - u10n * np.sin(rad))
    # VRB wind (wd10 NaN) with u10>0 -> worst-case crosswind = u10
    wc10 = np.where(np.isnan(np.asarray(w['wd10'], dtype=float)) & (u10 > 0), u10, wc10)

    lt_u = lv_ge_arr(u10, *U_TAKEOFF)
    lt_g = lv_ge_arr(gust10, *GUST_TAKEOFF)
    lt_x = lv_ge_arr(wc10, *XC_TAKEOFF)
    # 10-80 m mean vector shear crosses surface roughness sub-layer: dominated by mean profile slope, not gate criterion.
    # Takeoff turbulence perturbation is represented by gust10 magnitude thresholds (avoids double counting).
    lt_v = lv_vis_arr(vis, *VIS_TAKEOFF_MIN)
    lt_v = np.where(np.isnan(vis) & data_age_penalty, np.maximum(lt_v, 1), lt_v)
    lt_p = lv_ge_arr(precip, *PRECIP_TAKEOFF)
    margin_t = cloud_bkn - min(z_cruise, 50.0)
    lt_cl = np.zeros(n, dtype=int)
    lt_cl = np.where(margin_t < CLOUD_MARGIN_TAKEOFF[0], 1, lt_cl)
    lt_cl = np.where(margin_t < CLOUD_MARGIN_TAKEOFF[1], 2, lt_cl)
    lt_cl = np.where(margin_t < CLOUD_MARGIN_TAKEOFF[2], 3, lt_cl)
    lt_ice = np.zeros(n, dtype=int)
    lt_ice = np.where(pl > 0, 2, lt_ice)
    lt_ice = np.where(refzra > 0, 2, lt_ice)
    lt_ice = np.where(low_liquid, np.maximum(lt_ice, 2), lt_ice)
    lt_ice = np.where((fzra > 0) | (fzdz > 0), 3, lt_ice)
    takeoff_lv = np.maximum.reduce([lt_u, lt_g, lt_x, lt_v, lt_p, lt_cl, lt_ice, lc_ts, lc_t])
    takeoff_lv = np.where(np.maximum(u10, gust10) > env.cargo_max_wind_mps, np.maximum(takeoff_lv, 3), takeoff_lv)
    if env.snow_fog_prohibited and use_metar_phase:
        snow_now = np.asarray(w.get('snow_flag', np.zeros(n)), dtype=float) > 0
        fog_now = np.asarray(w.get('fg', np.zeros(n)), dtype=float) > 0
        takeoff_lv = np.where(snow_now | fog_now, 3, takeoff_lv)

    # Data-age degradation (causal age from latest published report; NaN age -> treated very stale)
    age = np.asarray(w.get('metar_age_min', np.zeros(n)), dtype=float)
    stale30 = np.isnan(age) | (age > 30.0)
    stale60 = np.isnan(age) | (age > 60.0)
    if data_age_penalty:
        # age >30 min lifts dispatch minimum level to yellow; >60 min lifts to orange (cannot auto-release above yellow)
        takeoff_lv = np.where(stale30, np.maximum(takeoff_lv, 1), takeoff_lv)
        cruise_lv = np.where(stale30, np.maximum(cruise_lv, 1), cruise_lv)
        takeoff_lv = np.where(stale60, np.maximum(takeoff_lv, 2), takeoff_lv)
        cruise_lv = np.where(stale60, np.maximum(cruise_lv, 2), cruise_lv)

    combined_lv = np.maximum(cruise_lv, takeoff_lv)
    # Airframe icing feasibility check for physical flight speed/energy (not risk rule)
    return {
        'cruise_level': cruise_lv, 'takeoff_level': takeoff_lv, 'network_level': combined_lv,
        'u_cruise_ms': uc, 'crosswind_ms': wc, 'shear_hi_s': s_hi, 'shear_lo_s': s_lo,
        'vis_m': np.nan_to_num(vis, nan=-1.0),
        'fzra_flag': ((fzra > 0) | (fzdz > 0)).astype(int),
        'ts_flag': (ts > 0).astype(int),
        't_c': temp,
    }
