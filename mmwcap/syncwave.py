"""Do tre camera so voi radar bang quet ngang: so x(t) cua vat (ADC hoac point cloud) voi u(t) cua tay (camera).

Quy uoc: lag > 0 nghia la camera ghi moc thoi gian MUON hon radar cho cung mot chuyen dong:
    u(t_cam) ~ sign * x(t_radar - lag)    ->  khung camera moc s ung voi khung radar moc s - lag.
Moc radar t_k (sync.fit_frame_clock) = luc goi cuoi cua khung den = sau chuoi chirp -> tre camera so voi
chuyen dong that >= lag + T_chirp / 2 (chua tinh tre LVDS / UDP).

Dau (sign) nen co dinh theo vat ly (camera khong lat guong, cung huong nhin voi radar -> +1): vay tay gan
tuan hoan nen tu chon dau gay mo ho nua chu ky. Phep kiem doc lap khong phu thuoc dau: so |dx/dt|.
"""
from __future__ import annotations

import numpy as np


# ---------------------------------------------------------------- tin hieu radar
def radar_lateral(points, frame_t, bad=None, r_window=None, r_search_max=1.5, r_half=0.25, min_pts=1):
    """x(t) cua tay theo tung khung: trung vi co trong so SNR cua x cac diem trong cua so cu ly.

    points: PC_DTYPE (frame, x, range, snr_db); frame_t: moc thoi gian (s) cua khung 0..n-1;
    bad: mask khung bo (khung bi dien 0). r_window None -> tu tim: mode cu ly trong [0, r_search_max] +- r_half.
    -> (t, x, r_window) ; x = NaN o khung khong co diem / bi bo.
    """
    n = len(frame_t)
    r = points['range']
    if r_window is None:
        rr = r[r <= r_search_max]
        if rr.size == 0:
            raise ValueError(f'khong co diem nao trong {r_search_max} m')
        h, e = np.histogram(rr, bins=np.arange(0, r_search_max + 0.05, 0.05))
        i = int(h.argmax())
        c = 0.5 * (e[i] + e[i + 1])
        r_window = (max(0.0, c - r_half), c + r_half)
    sel = (r >= r_window[0]) & (r <= r_window[1])
    fr, x = points['frame'][sel], points['x'][sel]
    w = 10 ** (points['snr_db'][sel] / 10)
    out = np.full(n, np.nan)
    order = np.argsort(fr, kind='stable')
    fr, x, w = fr[order], x[order], w[order]
    starts = np.searchsorted(fr, np.arange(n + 1))
    for k in range(n):
        a, b = starts[k], starts[k + 1]
        if b - a < min_pts:
            continue
        o = np.argsort(x[a:b])
        cw = np.cumsum(w[a:b][o])
        out[k] = x[a:b][o][np.searchsorted(cw, 0.5 * cw[-1])]
    if bad is not None:
        out[np.asarray(bad, bool)[:n]] = np.nan
    return np.asarray(frame_t, float), out, tuple(float(v) for v in r_window)


# (row, col) cua (TX logic, RX) tren AWR1843BOOST (SDK antenna_geometry.c); hang 1 = mang ngang 8 phan tu (TX0, TX2)
LUT_1843 = ((1, 0), (1, 1), (1, 2), (1, 3), (0, 2), (0, 3), (0, 4), (0, 5), (1, 4), (1, 5), (1, 6), (1, 7))


def _cube_near(frame, cfg, kb):
    """frame [L, S, R, N] -> o range-Doppler tren cac bin cu ly kb: [Nd, S, R, len(kb)], da khu tinh + bu TDM."""
    L, S, R, N = frame.shape
    X = np.fft.fft(frame * np.hanning(N).astype(np.float32), axis=-1)[..., kb]
    X = X - X.mean(axis=0, keepdims=True)                                  # khu vat tinh
    D = np.fft.fftshift(np.fft.fft(X * np.hanning(L)[:, None, None, None], axis=0), axes=0)
    d = np.arange(L) - L // 2
    D = D * np.exp(-2j * np.pi * d[:, None] * np.arange(S)[None] / (S * L))[:, :, None, None]   # bu TDM
    return D


def _horizontal(cfg):
    """-> (slot[8], rx[8], col[8]) cua mang ngang (cac phan tu hang 1), sap theo col."""
    el = []
    for s, t in enumerate(cfg.tx_slots):
        for r in range(cfg.nrx):
            row, col = LUT_1843[t * 4 + r]
            if row == 1:
                el.append((col, s, r))
    el.sort()
    col, slot, rx = (np.array(v) for v in zip(*el))
    return slot, rx, col


def adc_lateral(rec, cfg, frame_t, bad=None, r_window=None, r_search_max=1.5, r_half=0.25, n_cells=8,
                n_u=361, probe_step=5):
    """x(t) cua vat chuyen dong gan radar, doc thang tu ADC (khong can chuoi point cloud).

    Moi khung: range FFT -> khu tinh -> Doppler FFT + bu TDM -> n_cells o manh nhat (bo Doppler 0) trong cua so cu
    ly -> goc ngang tren mang 8 phan tu (pha exp(+j pi col ux), quy uoc SDK) -> x = r * ux; trung vi co trong so
    cong suat. r_window None -> cua so quanh bin cu ly co nang luong chuyen dong lon nhat trong [0, r_search_max].
    -> (t, x, r_window)
    """
    n = min(len(frame_t), rec.n_frames)
    dr = cfg.range_step
    slot, rx, col = _horizontal(cfg)
    if r_window is None:
        kmax = int(r_search_max / dr) + 1
        e = np.zeros(kmax)
        for i in range(0, n, probe_step):
            if bad is not None and bad[i]:
                continue
            D = _cube_near(rec.frame(i), cfg, np.arange(kmax))
            p = np.abs(D) ** 2
            p[D.shape[0] // 2] = 0                                         # bo Doppler 0
            e += p.sum(axis=(0, 1, 2))
        e[:2] = 0                                                          # bo ro ri gan 0 m
        c = (int(e.argmax()) + 0.5) * dr
        r_window = (max(0.0, c - r_half), c + r_half)
    kb = np.arange(max(1, int(np.floor(r_window[0] / dr))), int(np.ceil(r_window[1] / dr)) + 1)
    u = np.linspace(-0.95, 0.95, n_u)
    A = np.exp(-1j * np.pi * np.outer(u, col))                             # [n_u, 8]
    x = np.full(n, np.nan)
    for i in range(n):
        if bad is not None and bad[i]:
            continue
        D = _cube_near(rec.frame(i), cfg, kb)                              # [Nd, S, R, K]
        Y = D[:, slot, rx, :]                                              # [Nd, 8, K]
        p = (np.abs(Y) ** 2).sum(axis=1)
        p[D.shape[0] // 2] = 0
        top = np.argsort(p, axis=None)[::-1][:n_cells]
        di, ki = np.unravel_index(top, p.shape)
        w = p[di, ki]
        if not (w > 0).any():
            continue
        spec = np.abs(A @ Y[di, :, ki].T) ** 2                             # [n_u, n_cells]
        xs = kb[ki] * dr * u[spec.argmax(axis=0)]
        o = np.argsort(xs)
        cw = np.cumsum(w[o])
        x[i] = xs[o][np.searchsorted(cw, 0.5 * cw[-1])]
    return np.asarray(frame_t[:n], float), x, tuple(float(v) for v in r_window)


# ---------------------------------------------------------------- tin hieu camera
def skin_mask(bgr):
    """Mat na mau da (YCrCb), nguong pho bien Cr 133-173, Cb 77-127."""
    import cv2
    ycc = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb)
    cr, cb = ycc[..., 1], ycc[..., 2]
    return (cr >= 133) & (cr <= 173) & (cb >= 77) & (cb <= 127)


def camera_lateral(mp4, ts_csv, scale=0.25, persistent_frac=0.6, min_px=50):
    """u(t) = hoanh do tam vung da (canh tay) moi anh, bo pixel da gan nhu luon co (mat dung yen).

    Dung mau da thay vi hieu anh vi canh quat tran / vat chuyen dong khac trong khung hinh. u chuan hoa [-1, 1]
    (trai -> phai). -> (t, u)
    """
    import cv2
    ts = np.loadtxt(ts_csv, delimiter=',', skiprows=1, dtype=np.int64)
    t = ts[:, 1] * 1e-9
    cap = cv2.VideoCapture(mp4)
    masks = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        f = cv2.resize(f, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        masks.append(skin_mask(f))
    cap.release()
    m = np.asarray(masks)
    n = min(len(m), len(t))
    m, t = m[:n], t[:n]
    keep = m.mean(axis=0) < persistent_frac
    xs = np.linspace(-1, 1, m.shape[2])
    u = np.full(n, np.nan)
    for i in range(n):
        mi = m[i] & keep
        cnt = mi.sum()
        if cnt >= min_px:
            u[i] = (mi.sum(axis=0) * xs).sum() / cnt
    return t, u


# ---------------------------------------------------------------- uoc luong tre
def _on_grid(t, y, g, max_gap):
    """Noi suy tuyen tinh y(t) len luoi g; trong so 0 o cho xa mau hop le > max_gap."""
    ok = np.isfinite(y)
    t, y = np.asarray(t)[ok], np.asarray(y)[ok]
    if t.size < 4:
        return np.zeros_like(g), np.zeros_like(g)
    v = np.interp(g, t, y)
    j = np.clip(np.searchsorted(t, g), 1, t.size - 1)
    gap = np.minimum(np.abs(g - t[j - 1]), np.abs(t[j] - g))
    w = ((gap <= max_gap) & (g >= t[0]) & (g <= t[-1])).astype(float)
    return v, w


def _highpass(v, w, n_win):
    """Tru trung binh truot co trong so (cua so n_win mau)."""
    k = np.ones(max(int(n_win), 1))
    num = np.convolve(v * w, k, 'same')
    den = np.convolve(w, k, 'same')
    return np.where(den > 0, v - num / np.maximum(den, 1e-12), 0.0)


def prepare(t, y, g, max_gap=0.12, hp_hz=0.3, grid_s=0.001, deriv=False):
    v, w = _on_grid(t, y, g, max_gap)
    if deriv:                                    # |dy/dt|: khong phu thuoc dau
        v = np.abs(np.gradient(v, grid_s))
        w = w * np.roll(w, 1) * np.roll(w, -1)
    v = _highpass(v, w, 1.0 / (hp_hz * grid_s)) * w
    return v, w


def estimate_lag(ta, a, tb, b, max_lag_s=0.3, grid_s=0.001, span=None, sign=None, hp_hz=0.3, deriv=False,
                 max_gap=0.12):
    """Tre lag cua b so voi a: b(t) ~ s * a(t - lag). Tuong quan chuan hoa co trong so tren luoi grid_s.

    span = (t0, t1): chi dung a trong khoang nay (b lay rong them max_lag). sign None -> chon |dinh| lon nhat
    (co the mo ho nua chu ky voi tin hieu tuan hoan); +1 / -1 -> chi tim dinh cung dau.
    -> dict(lag_s, peak, sign, lags_s, corr, n_valid_s)
    """
    lo = max(np.nanmin(ta), np.nanmin(tb))
    hi = min(np.nanmax(ta), np.nanmax(tb))
    if span is not None:
        lo, hi = max(lo, span[0]), min(hi, span[1])
    L = int(round(max_lag_s / grid_s))
    ga = np.arange(lo, hi, grid_s)
    gb = np.arange(lo - L * grid_s, hi + (L + 1) * grid_s, grid_s)[: ga.size + 2 * L]
    A, wa = prepare(ta, a, ga, max_gap, hp_hz, grid_s, deriv)
    B, wb = prepare(tb, b, gb, max_gap, hp_hz, grid_s, deriv)
    lags = np.arange(-L, L + 1)
    c = np.zeros(lags.size)
    for i, l in enumerate(lags):
        sb = slice(L + l, L + l + ga.size)
        w = wa * wb[sb]
        aa, bb = A * w, B[sb] * w
        den = np.sqrt((aa * aa).sum() * (bb * bb).sum())
        c[i] = (aa * bb).sum() / den if den > 0 else 0.0
    if sign is None:
        i = int(np.abs(c).argmax())
        s = 1.0 if c[i] >= 0 else -1.0
    else:
        s = float(np.sign(sign))
        i = int((s * c).argmax())
    y = s * c
    frac = 0.0
    if 0 < i < c.size - 1:
        d = y[i - 1] - 2 * y[i] + y[i + 1]
        if d < 0:
            frac = 0.5 * (y[i - 1] - y[i + 1]) / d
    return dict(lag_s=float((lags[i] + frac) * grid_s), peak=float(y[i]), sign=int(s),
                lags_s=lags * grid_s, corr=c, n_valid_s=float(wa.sum() * grid_s))


def segment_lags(ta, a, tb, b, win_s=8.0, hop_s=2.0, **kw):
    """estimate_lag tren tung doan cua a (dai win_s, buoc hop_s). -> list dict(t0, lag_s, peak, sign)."""
    lo = max(np.nanmin(ta), np.nanmin(tb))
    hi = min(np.nanmax(ta), np.nanmax(tb))
    out = []
    s0 = lo
    while s0 + win_s <= hi + 1e-9:
        r = estimate_lag(ta, a, tb, b, span=(s0, s0 + win_s), **kw)
        out.append(dict(t0=float(s0 - lo), lag_s=r['lag_s'], peak=r['peak'], sign=r['sign']))
        s0 += hop_s
    return out


def verdict(full_peak, segs, min_full=0.6, min_seg=0.5, min_seg_frac=0.7, max_std_s=0.015):
    """Tieu chi dat truoc (README, muc dong bo)."""
    pk = np.array([s['peak'] for s in segs]) if segs else np.zeros(0)
    good = pk >= min_seg
    lags = np.array([s['lag_s'] for s in segs])[good] if segs else np.zeros(0)
    frac = float(good.mean()) if pk.size else 0.0
    std = float(lags.std()) if lags.size > 1 else float('inf')
    checks = dict(full_peak_ok=bool(full_peak >= min_full), seg_frac=frac, seg_frac_ok=bool(frac >= min_seg_frac),
                  seg_lag_std_ms=std * 1e3, seg_std_ok=bool(std <= max_std_s),
                  seg_lag_median_ms=float(np.median(lags) * 1e3) if lags.size else None)
    checks['pass'] = checks['full_peak_ok'] and checks['seg_frac_ok'] and checks['seg_std_ok']
    return checks
