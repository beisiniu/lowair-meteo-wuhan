# -*- coding: utf-8 -*-
"""Wind vector, crab-compensated ground speed (wind triangle) and shear primitives.

Conventions (explicit and unit-tested):
- Meteorological wind direction wd_from is the direction wind blows FROM, degrees clockwise from north.
- Velocity components of moving air (blowing-toward) are u_e = -U sin(wd), v_n = -U cos(wd).
- Route azimuth psi is direction from origin to destination, degrees clockwise from north.
- Along-track wind component (tailwind positive): v_along = u_e sin(psi) + v_n cos(psi).
- Signed crosswind (right-of-track positive): w_signed = u_e cos(psi) - v_n sin(psi); magnitude |w_signed|.
- Holding ground track requires ground velocity vector V_g_vec = V_g * (sin psi, cos psi) and air velocity
  magnitude V_a: |V_g_vec - V_wind_vec| = V_a -> V_g = v_along + sqrt(V_a^2 - w_cross^2).
"""
import numpy as np

V_AIR_EPS = 1e-9


def wind_to_uv(u, wd_from):
    u = np.asarray(u, dtype=float)
    wd = np.asarray(wd_from, dtype=float)
    r = np.deg2rad(wd)
    return -u * np.sin(r), -u * np.cos(r)


def ground_speed_triangle(v_air, u_e, v_n, az_deg, vrb_crosswind_full=True):
    """Crab-compensated ground speed along track and crosswind magnitude (vectorized).

    Returns (v_g, w_cross_abs, feasible_bool). Unroutable entries have v_g = nan.
    If wind direction is NaN (VRB) and vrb_crosswind_full=True, assumes worst-case perpendicular wind
    (v_along=0, w_cross=U) for the conservative bound.
    """
    u_e = np.asarray(u_e, dtype=float)
    v_n = np.asarray(v_n, dtype=float)
    az = np.deg2rad(np.asarray(az_deg, dtype=float))
    v_air_in = np.asarray(v_air, dtype=float)
    v_air_arr = v_air_in + np.zeros(np.broadcast(u_e, v_n, az, v_air_in).shape)

    sinp, cosp = np.sin(az), np.cos(az)
    v_along = u_e * sinp + v_n * cosp
    w_signed = u_e * cosp - v_n * sinp

    u_tot = np.hypot(u_e, v_n)
    vrb = np.isnan(v_along) & (u_tot > 0)
    if vrb_crosswind_full:
        v_along = np.where(vrb, 0.0, np.nan_to_num(v_along, nan=0.0))
        w_abs = np.where(vrb, u_tot, np.abs(np.nan_to_num(w_signed, nan=0.0)))
    else:
        v_along = np.where(np.isnan(v_along), 0.0, v_along)
        w_abs = np.abs(np.where(np.isnan(w_signed), 0.0, w_signed))

    disc = v_air_arr ** 2 - w_abs ** 2
    cross_ok = w_abs <= v_air_arr - 1e-9
    root = np.sqrt(np.where(cross_ok, disc, 0.0))
    v_g = v_along + root
    ok = cross_ok & (v_g > 1e-6) & np.isfinite(v_g) & (v_air_arr > 0)
    return np.where(ok, v_g, np.nan), w_abs, ok


def ground_speed_scalar_platform(v_cruise, wind_speed):
    """Platform native scalar formula (routing/time_model.py: ground_speed = cruise_speed - wind_speed)."""
    return np.asarray(v_cruise, dtype=float) - np.asarray(wind_speed, dtype=float)


def vector_shear_rate(u1, d1, u2, d2, dz):
    u1 = np.asarray(u1, dtype=float); d1 = np.asarray(d1, dtype=float)
    u2 = np.asarray(u2, dtype=float); d2 = np.asarray(d2, dtype=float)
    u1e, u1n = wind_to_uv(u1, d1)
    u2e, u2n = wind_to_uv(u2, d2)
    return np.hypot(u2e - u1e, u2n - u1n) / float(dz)


def polyline_segments(poly_xy):
    pts = np.asarray(poly_xy, dtype=float)
    if pts.shape[0] < 2:
        return np.zeros(0), np.zeros(0)
    dx = pts[1:, 0] - pts[:-1, 0]
    dy = pts[1:, 1] - pts[:-1, 1]
    L = np.hypot(dx, dy)
    az = (np.rad2deg(np.arctan2(dx, dy)) + 360.0) % 360.0  # clockwise from north
    return L, az


def horizontal_wind_time_s(poly_xy, v_air, u_e, v_n):
    """Time over horizontal polyline under wind vector (u_e, v_n); returns (time_s, max_crosswind, ok).

    Vertical climb/descent handled separately by leg_climb_descent_s.
    """
    L, az = polyline_segments(poly_xy)
    if L.size == 0:
        return 0.0, 0.0, False
    vg, wc, ok = ground_speed_triangle(v_air, np.asarray(u_e), np.asarray(v_n), az)
    if not np.all(ok):
        return float('inf'), float(np.max(wc)), False
    return float(np.sum(L / vg)), float(np.max(wc)), True


def leg_climb_descent_s(z_from_m, z_to_m, z_cruise_m, aircraft):
    """Outbound climb/descent decomposition relative to cruise altitude band.

    Climbs from z_from up to z_cruise (if z_from < z_cruise), plus climbs to z_to if receiver above cruise.
    """
    climb = max(0.0, z_cruise_m - z_from_m) + max(0.0, z_to_m - z_cruise_m)
    descent = max(0.0, z_from_m - z_cruise_m) + max(0.0, z_cruise_m - z_to_m)
    climb_s = climb / float(aircraft.climb_rate_mps)
    descent_s = descent / float(aircraft.descent_rate_mps)
    fixed_s = float(aircraft.takeoff_s) + float(aircraft.landing_s)
    return climb_s, descent_s, fixed_s
