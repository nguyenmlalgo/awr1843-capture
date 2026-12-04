"""Dong ho khung radar theo dong ho PC: t_k = t0 + k * T_f, khop tu thoi diem den cua goi cuoi moi khung.

Thoi diem den = thoi diem phat + tre truyen (gan hang so) + jitter (lech duong). Khop tuyen tinh ben vung
(bo diem lech > 4 MAD, lap) chi tren khung khong mat byte. t0 o day la thoi diem DEN cua khung 0, chua tru tre
truyen; phan tre hang so cua camera phai uoc luong rieng (xem README, muc dong bo).
"""
from __future__ import annotations

import json

import numpy as np


def fit_frame_clock(frame_t_ns, frame_lost_bytes=None, nominal_period_s=None, n_iter=5) -> dict:
    t = np.asarray(frame_t_ns, np.float64) * 1e-9
    k = np.arange(t.size, dtype=np.float64)
    ok = np.ones(t.size, bool) if frame_lost_bytes is None else np.asarray(frame_lost_bytes) == 0
    if ok.sum() < 3:
        raise ValueError('it hon 3 khung khong mat byte, khong khop duoc')
    t_ref = t[ok][0]
    use = ok.copy()
    for _ in range(n_iter):
        T, t0 = np.polyfit(k[use], t[use] - t_ref, 1)
        r = t - t_ref - (t0 + T * k)
        mad = np.median(np.abs(r[use] - np.median(r[use]))) + 1e-9
        new = ok & (np.abs(r - np.median(r[use])) <= 4 * 1.4826 * mad)
        if (new == use).all():
            break
        use = new
    out = dict(t0_unix_s=float(t_ref + t0), period_s=float(T), n_frames=int(t.size), n_used=int(use.sum()),
               resid_std_ms=float(r[use].std() * 1e3), resid_max_ms=float(np.abs(r[use]).max() * 1e3))
    if nominal_period_s:
        out['drift_ppm'] = float((T / nominal_period_s - 1) * 1e6)
    return out


def frame_times(clock: dict, n: int) -> np.ndarray:
    """Thoi diem (unix s) cua khung 0..n-1 theo dong ho da khop."""
    return clock['t0_unix_s'] + clock['period_s'] * np.arange(n)


def fit_trial(npz_path: str, nominal_period_s: float, out_json: str | None = None) -> dict:
    d = np.load(npz_path)
    clock = fit_frame_clock(d['frame_t_ns'], d['frame_lost_bytes'], nominal_period_s)
    if out_json:
        with open(out_json, 'w') as f:
            json.dump(clock, f, indent=2)
    return clock
