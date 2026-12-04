"""Doc file .cfg cua firmware demo mmWave SDK (hoac mmWave Studio) -> RadarCfg + hang so dan xuat.

Chu ky chirp = idleTime + rampEndTime. tx_slots = TX logic cua tung slot TDM theo thu tu phat
(khop cach du lieu nam trong file DCA1000).
"""
from __future__ import annotations

from dataclasses import dataclass, field

C = 299792458.0

# chirpCfg txEnable mask -> TX logic
TXMASK_TO_IDX = {1: 0, 2: 1, 4: 2}


@dataclass
class RadarCfg:
    start_freq_ghz: float = 77.0
    idle_us: float = 4.0
    adc_start_us: float = 3.0
    ramp_end_us: float = 36.0
    slope_mhz_us: float = 102.015
    nadc: int = 128
    fs_ksps: float = 8000.0
    nloop: int = 128
    frame_period_ms: float = 40.0
    nrx: int = 4
    tx_slots: list = field(default_factory=lambda: [0, 2, 1])

    # ---- dan xuat ----
    @property
    def ntx(self) -> int:
        return len(self.tx_slots)

    @property
    def nvirt(self) -> int:
        return self.ntx * self.nrx

    @property
    def lambda_m(self) -> float:
        return C / (self.start_freq_ghz * 1e9)

    @property
    def chirp_period_s(self) -> float:
        return (self.idle_us + self.ramp_end_us) * 1e-6

    @property
    def loop_period_s(self) -> float:
        return self.ntx * self.chirp_period_s

    @property
    def frame_dt(self) -> float:
        return self.frame_period_ms * 1e-3

    @property
    def range_step(self) -> float:
        """m / range bin (FFT dai nadc)."""
        return C * self.fs_ksps * 1e3 / (2.0 * self.slope_mhz_us * 1e12 * self.nadc)

    @property
    def doppler_step(self) -> float:
        """m/s / doppler bin (FFT dai nloop)."""
        return self.lambda_m / (2.0 * self.nloop * self.loop_period_s)

    @property
    def v_max(self) -> float:
        return self.doppler_step * self.nloop / 2.0

    @property
    def words_per_frame(self) -> int:
        """So int16 trong 1 frame DCA1000 (complex 2 word / mau)."""
        return self.ntx * self.nloop * self.nrx * self.nadc * 2


def _commands(path: str) -> dict:
    out: dict = {}
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith('%'):
                continue
            tok = line.split()
            out.setdefault(tok[0], []).append(tok[1:])
    return out


def parse_cfg(path: str) -> RadarCfg:
    cmds = _commands(path)
    cfg = RadarCfg()
    if 'profileCfg' in cmds:
        # profileCfg id startFreq idle adcStart rampEnd txPwr txPhase slope txStart numAdc Fs hpf1 hpf2 rxGain
        p = cmds['profileCfg'][0]
        cfg.start_freq_ghz = float(p[1])
        cfg.idle_us = float(p[2])
        cfg.adc_start_us = float(p[3])
        cfg.ramp_end_us = float(p[4])
        cfg.slope_mhz_us = float(p[7])
        cfg.nadc = int(float(p[9]))
        cfg.fs_ksps = float(p[10])
    chirp_mask = {}
    for c in cmds.get('chirpCfg', []):
        # chirpCfg startIdx endIdx profile startFreqVar slopeVar idleVar adcStartVar txEnable
        for idx in range(int(c[0]), int(c[1]) + 1):
            chirp_mask[idx] = int(c[7])
    if 'frameCfg' in cmds:
        # frameCfg chirpStart chirpEnd numLoops numFrames periodicity trigger delay
        f = cmds['frameCfg'][0]
        c0, c1 = int(f[0]), int(f[1])
        cfg.nloop = int(float(f[2]))
        cfg.frame_period_ms = float(f[4])
        if all(i in chirp_mask for i in range(c0, c1 + 1)):
            cfg.tx_slots = [TXMASK_TO_IDX[chirp_mask[i]] for i in range(c0, c1 + 1)]
    if 'channelCfg' in cmds:
        cfg.nrx = bin(int(cmds['channelCfg'][0][0])).count('1')
    return cfg
