"""Sinh / doc / kiem / luu file .cfg cho firmware demo mmWave SDK 3.6 (giao dien thu, trang /cfg).

Chi 5 lenh chirp (profileCfg, chirpCfg, frameCfg, channelCfg, adcCfg) sinh tu tham so; moi lenh khac
lay nguyen tu file mau (mac dinh = cau hinh tham chieu). Gia tri dan xuat tinh bang
radarcfg.parse_cfg -> trung cach doc du lieu ve sau.

Rang buoc cung cua demo (kiem tren AWR1843BOOST + SDK 03.06.02.00, xem docs/troubleshooting.md):
  adcbufCfg sampleSwap = 1 (rangeproc HWA chi nhan COMPLEX16_IMRE; 0 treo sensorStart),
  lvdsStreamCfg phai bat luong HW ADC (khong thi khong co du lieu qua DCA1000).
L3 cua xwr18xx = 8 bank x 128 KB = 1 MB (packages/ti/common/mmwave_sdk_xwr18xx.mak).
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import os
import re
import tempfile

from .radarcfg import TXMASK_TO_IDX, _commands, parse_cfg
from . import cfgcheck

CFG_DIR = os.path.join(cfgcheck.ROOT, 'configs')        # doi bang --cfg-dir
TEMPLATE = cfgcheck.REF_CFG
NAME_RE = re.compile(r'^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,59}\.cfg$')
REQUIRED = ('sensorStop', 'flushCfg', 'dfeDataOutputMode', 'channelCfg', 'adcCfg', 'adcbufCfg',
            'profileCfg', 'chirpCfg', 'frameCfg', 'lvdsStreamCfg')
L3_BYTES = 8 * 128 * 1024
CUBE_TESTED_BYTES = 128 * 128 * 3 * 4 * 4     # cau hinh tham chieu: da chay tren radar that
ETH_MB_S = 125.0                              # 1 Gbit/s


@dataclasses.dataclass
class ChirpParams:
    start_freq_ghz: float = 77.0
    idle_us: float = 4.0
    adc_start_us: float = 3.0
    ramp_end_us: float = 36.0
    slope_mhz_us: float = 102.015
    tx_start_us: float = 0.0
    n_adc: int = 128
    fs_ksps: float = 8000.0
    rx_gain_db: int = 30
    tx_order: tuple = (0, 2, 1)               # TX phat o moi slot cua vong TDM
    n_loops: int = 128
    frame_period_ms: float = 40.0
    n_frames: int = 0                         # 0 = chay den khi sensorStop
    rx_mask: int = 15

    @classmethod
    def from_dict(cls, d: dict) -> 'ChirpParams':
        kw = {}
        for f in dataclasses.fields(cls):
            if f.name in d and d[f.name] is not None and d[f.name] != '':
                v = d[f.name]
                if f.name == 'tx_order':
                    v = tuple(int(x) for x in (v.replace(',', ' ').split() if isinstance(v, str) else v))
                elif isinstance(f.default, int):
                    v = int(float(v))
                else:
                    v = float(v)
                kw[f.name] = v
        return cls(**kw)


def _g(v) -> str:
    return f'{float(v):.10g}'


def params_from_cfg(path: str) -> ChirpParams:
    """Doc 5 lenh chirp cua mot file .cfg co san."""
    c = _commands(path)
    p = ChirpParams()
    if 'profileCfg' in c:
        a = c['profileCfg'][0]
        p.start_freq_ghz, p.idle_us, p.adc_start_us, p.ramp_end_us = (float(x) for x in a[1:5])
        p.slope_mhz_us, p.tx_start_us = float(a[7]), float(a[8])
        p.n_adc, p.fs_ksps, p.rx_gain_db = int(float(a[9])), float(a[10]), int(float(a[13]))
    masks = {}
    for a in c.get('chirpCfg', []):
        for i in range(int(a[0]), int(a[1]) + 1):
            masks[i] = int(a[7])
    if 'frameCfg' in c:
        f = c['frameCfg'][0]
        c0, c1 = int(f[0]), int(f[1])
        p.n_loops, p.n_frames, p.frame_period_ms = int(float(f[2])), int(float(f[3])), float(f[4])
        if all(masks.get(i) in TXMASK_TO_IDX for i in range(c0, c1 + 1)):
            p.tx_order = tuple(TXMASK_TO_IDX[masks[i]] for i in range(c0, c1 + 1))
    if 'channelCfg' in c:
        p.rx_mask = int(c['channelCfg'][0][0])
    return p


def chirp_lines(p: ChirpParams) -> dict:
    """{lenh: [dong]} cho 5 lenh chirp."""
    tx_mask = 0
    for t in p.tx_order:
        tx_mask |= 1 << int(t)
    return {
        'channelCfg': [f'channelCfg {p.rx_mask} {tx_mask} 0'],
        'adcCfg': ['adcCfg 2 1'],                                  # 16 bit, complex 1x
        'profileCfg': [f'profileCfg 0 {_g(p.start_freq_ghz)} {_g(p.idle_us)} {_g(p.adc_start_us)} '
                       f'{_g(p.ramp_end_us)} 0 0 {_g(p.slope_mhz_us)} {_g(p.tx_start_us)} {int(p.n_adc)} '
                       f'{_g(p.fs_ksps)} 0 0 {int(p.rx_gain_db)}'],
        'chirpCfg': [f'chirpCfg {i} {i} 0 0 0 0 0 {1 << int(t)}' for i, t in enumerate(p.tx_order)],
        'frameCfg': [f'frameCfg 0 {len(p.tx_order) - 1} {int(p.n_loops)} {int(p.n_frames)} '
                     f'{_g(p.frame_period_ms)} 1 0'],
    }


def build_cfg(p: ChirpParams, template: str | None = None) -> str:
    """Thay 5 lenh chirp trong file mau; giu nguyen moi dong khac (ke ca chu thich)."""
    new = chirp_lines(p)
    out, done = [], set()
    with open(template or TEMPLATE) as f:
        for line in f.read().splitlines():
            tok = line.split()
            cmd = tok[0] if tok and not line.lstrip().startswith('%') else None
            if cmd in new:
                if cmd not in done:
                    out.extend(new[cmd])
                    done.add(cmd)
                continue
            out.append(line)
    missing = [c for c in new if c not in done]
    if missing:
        raise ValueError(f'file mau thieu lenh {missing}')
    return '\n'.join(out) + '\n'


def set_num_frames(text: str, n: int) -> str:
    """Doi truong numFrames (vi tri 3) cua frameCfg; giu nguyen phan con lai."""
    out = []
    for line in text.splitlines():
        tok = line.split()
        if tok and tok[0] == 'frameCfg':
            tok[4] = str(int(n))
            line = ' '.join(tok)
        out.append(line)
    return '\n'.join(out) + '\n'


def _with_tmp(text: str, fn):
    fd, path = tempfile.mkstemp(suffix='.cfg')
    try:
        with os.fdopen(fd, 'w') as f:
            f.write(text)
        return fn(path)
    finally:
        os.unlink(path)


def analyze(text: str) -> dict:
    """Gia tri dan xuat + loi (chan luu) + canh bao cho noi dung mot file .cfg."""
    return _with_tmp(text, _analyze_path)


def _analyze_path(path: str) -> dict:
    errors, warnings, d = [], [], {}
    cmds = _commands(path)
    miss = [c for c in REQUIRED if c not in cmds]
    if miss:
        errors.append(f'thieu lenh cua demo SDK: {", ".join(miss)} (file kieu mmWave Studio khong dung duoc)')
    if 'adcbufCfg' in cmds:
        a = cmds['adcbufCfg'][0]
        if len(a) < 5 or a[2] != '1' or a[3] != '1':
            errors.append('adcbufCfg phai la "-1 0 1 1 1": sampleSwap 1 (0 lam treo demo), non-interleave 1')
    if 'lvdsStreamCfg' in cmds:
        a = cmds['lvdsStreamCfg'][0]
        if len(a) < 3 or a[2] != '1':
            errors.append('lvdsStreamCfg phai bat luong HW ADC (truong thu 3 = 1), vd "lvdsStreamCfg -1 0 1 0"')
    if 'dfeDataOutputMode' in cmds and cmds['dfeDataOutputMode'][0][:1] != ['1']:
        errors.append('dfeDataOutputMode phai = 1 (khung thuong)')
    if errors and miss:
        return dict(errors=errors, warnings=warnings, derived=d)
    try:
        cfg = parse_cfg(path)
        p = params_from_cfg(path)
    except Exception as e:                         # noqa: BLE001 - bao loi doc cho nguoi dung
        errors.append(f'khong doc duoc cau hinh: {e}')
        return dict(errors=errors, warnings=warnings, derived=d)
    ntx = len(p.tx_order)
    if len(set(p.tx_order)) != ntx or ntx == 0:
        errors.append(f'thu tu TX khong hop le: {p.tx_order}')
    if cfg.tx_slots != list(p.tx_order):
        errors.append('chirpCfg / frameCfg khong cho duoc thu tu TX (moi chirp phai bat dung 1 TX)')
    t_adc = p.adc_start_us + p.n_adc / (p.fs_ksps / 1e3)
    if t_adc > p.ramp_end_us:
        errors.append(f'lay mau ADC can {t_adc:.2f} us (adcStart + nADC/Fs) > ramp end {p.ramp_end_us:g} us')
    f_end = p.start_freq_ghz + p.slope_mhz_us * p.ramp_end_us / 1e3
    if p.start_freq_ghz < 76 or f_end > 81:
        errors.append(f'dai tan {p.start_freq_ghz:g}-{f_end:.3f} GHz ra ngoai 76-81 GHz')
    n_chirps = ntx * p.n_loops
    active_ms = n_chirps * (p.idle_us + p.ramp_end_us) / 1e3
    if active_ms >= p.frame_period_ms:
        errors.append(f'{n_chirps} chirp x {p.idle_us + p.ramp_end_us:g} us = {active_ms:.2f} ms >= chu ky khung '
                      f'{p.frame_period_ms:g} ms')
    elif active_ms > 0.5 * p.frame_period_ms:
        warnings.append(f'chirp chiem {100 * active_ms / p.frame_period_ms:.0f}% khung (tham chieu: 38%): demo can thoi gian '
                        'giua khung, kiem tren radar')
    nr = 1 << (int(p.n_adc) - 1).bit_length()
    nd = 1 << (int(p.n_loops) - 1).bit_length()
    nrx = bin(p.rx_mask).count('1')
    cube = nr * nd * ntx * nrx * 4
    if cube > L3_BYTES:
        errors.append(f'radar cube {cube / 1024:.0f} KB > L3 {L3_BYTES // 1024} KB cua xwr18xx')
    elif cube > CUBE_TESTED_BYTES:
        warnings.append(f'radar cube {cube / 1024:.0f} KB lon hon cau hinh da chay that (768 KB): kiem tren radar')
    if nr != p.n_adc:
        warnings.append(f'so mau {p.n_adc} khong phai luy thua 2 (FFT cu ly {nr})')
    if nd != p.n_loops:
        warnings.append(f'so loop {p.n_loops} khong phai luy thua 2 (FFT Doppler {nd})')
    if nrx != 4:
        warnings.append(f'{nrx} RX: mang ao AWR1843BOOST du kien 4 RX')
    if p.n_frames:
        warnings.append(f'numFrames = {p.n_frames} trong file; giao dien dat so khung luc Start')
    fb = cfg.words_per_frame * 2
    mbps = fb / (p.frame_period_ms / 1e3) / 1e6
    if mbps > 0.8 * ETH_MB_S:
        warnings.append(f'{mbps:.1f} MB/s gan / vuot gioi han Ethernet 1 Gbit/s cua DCA1000')
    diff = cfgcheck.compare(path)
    if diff:
        warnings.insert(0, 'KHAC cau hinh tham chieu (du lieu thu se khong cung dinh dang voi cac lan thu truoc)')
    d = dict(range_res_m=cfg.range_step, range_max_m=cfg.range_step * cfg.nadc,
             vel_res_m_s=cfg.doppler_step, vel_max_m_s=cfg.v_max, bandwidth_mhz=p.slope_mhz_us * p.n_adc / (p.fs_ksps / 1e3),
             frame_bytes=fb, mb_per_s=mbps, active_ms=active_ms, duty_pct=100 * active_ms / p.frame_period_ms,
             radar_cube_kb=cube / 1024, n_tx=ntx, n_rx=nrx, tx_order=list(p.tx_order), fps=1e3 / p.frame_period_ms,
             same_as_ref=not diff, signature=cfgcheck.signature_hash(path))
    return dict(errors=errors, warnings=warnings, derived=d)


def save_cfg(name: str, text: str, origin: str = '', cfg_dir: str | None = None) -> str:
    """Luu cau hinh moi vao configs/capture/. Khong ghi de; co loi chan -> ValueError."""
    if not name.endswith('.cfg'):
        name += '.cfg'
    if not NAME_RE.match(name):
        raise ValueError(f'ten khong hop le: {name!r} (chu, so, _ . -, ket thuc .cfg)')
    path = os.path.join(cfg_dir or CFG_DIR, name)
    if os.path.exists(path):
        raise FileExistsError(f'{name} da co (khong ghi de: cac lan thu cu tham chieu ten nay); chon ten khac')
    a = analyze(text)
    if a['errors']:
        raise ValueError('cau hinh loi: ' + '; '.join(a['errors']))
    head = (f'% Tao {dt.datetime.now():%Y-%m-%d %H:%M} bang giao dien thu (mmwcap)'
            + (f', tu {origin}' if origin else '') + '\n'
            + ('% Chirp TRUNG cau hinh tham chieu\n' if a['derived']['same_as_ref']
               else '% CANH BAO: chirp KHAC cau hinh tham chieu\n'))
    with open(path, 'x') as f:
        f.write(head + text)
    return name
