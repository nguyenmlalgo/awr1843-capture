"""Chu ky chirp cua file .cfg va so sanh voi cau hinh tham chieu (giu chirp co dinh giua cac buoi thu)."""
from __future__ import annotations

import hashlib
import json

import os

from .radarcfg import _commands, parse_cfg

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# cau hinh tham chieu: moi lan thu so 5 lenh chirp voi file nay (doi bang --ref)
REF_CFG = os.path.join(ROOT, 'configs', 'awr1843_3tx_128x128_25fps.cfg')
# lenh quyet dinh dang song + cach ghi ADC; cac lenh xu ly cua demo (cfar, guiMonitor...) khong tinh
CHIRP_CMDS = ('profileCfg', 'chirpCfg', 'frameCfg', 'channelCfg', 'adcCfg')


def _num(tok: str) -> str:
    try:
        return f'{float(tok):.10g}'
    except ValueError:
        return tok


def chirp_signature(path: str) -> dict:
    """{lenh: [dong da chuan hoa so]} cua cac lenh CHIRP_CMDS (khong phu thuoc khoang trang, 1.0 == 1)."""
    cmds = _commands(path)
    out = {}
    for c in CHIRP_CMDS:
        rows = []
        for args in cmds.get(c, []):
            a = [_num(t) for t in args]
            if c == 'frameCfg' and len(a) > 3:
                a[3] = '0'                      # numFrames: so khung thu, khong phai tham so dang song
            rows.append(' '.join(a))
        out[c] = sorted(rows)
    return out


def signature_hash(path: str) -> str:
    s = json.dumps(chirp_signature(path), sort_keys=True)
    return hashlib.sha256(s.encode()).hexdigest()[:12]


def compare(path: str, ref: str | None = None) -> list[str]:
    """Danh sach khac biet (rong = trung cau hinh tham chieu)."""
    ref = ref or REF_CFG
    a, b = chirp_signature(path), chirp_signature(ref)
    diff = []
    for c in CHIRP_CMDS:
        if a[c] != b[c]:
            diff.append(f'{c}: {a[c]} != tham chieu {b[c]}')
    return diff


def frame_bytes(path: str) -> int:
    """So byte ADC moi khung (cung cong thuc voi dcafile.Recording: words_per_frame * 2)."""
    return parse_cfg(path).words_per_frame * 2


def frame_period_s(path: str) -> float:
    return parse_cfg(path).frame_period_ms / 1000.0


def iq_swap(path: str) -> bool:
    """True neu adcbufCfg sampleSwap = 1 (Q o LSB): LVDS dao I/Q so voi file mmWave Studio -> bo ghi dao lai.

    Demo SDK 3.6 bat buoc sampleSwap = 1 (rangeproc HWA chi nhan COMPLEX16_IMRE). Khong co adcbufCfg
    (cfg mmWave Studio) -> False.
    """
    for line in cli_lines(path):
        t = line.split()
        if t[0] == 'adcbufCfg':
            return int(t[3]) == 1
    return False


def cli_lines_text(text: str) -> list[str]:
    """Cac dong lenh gui qua UART (bo chu thich, dong trong)."""
    return [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith('%')]


def cli_lines(path: str) -> list[str]:
    with open(path) as f:
        return cli_lines_text(f.read())
