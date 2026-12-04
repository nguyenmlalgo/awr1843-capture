"""Doc raw DCA1000 (LVDS lane, khong header) bang memmap, ho tro file bi cat nhieu phan.

Dinh dang (nhu file raw cua mmWave Studio + DCA1000, AWR1843 2 lane LVDS):
  moi 4 word int16 [w0,w1,w2,w3] -> 2 mau phuc (w0 + j*w2), (w1 + j*w3);
  thu tu [chirp][rx][sample]; chirp lap theo thu tu slot TDM (cfg.tx_slots).

DCA1000 cat file o ~1 GB (vd *_Raw_0.bin, *_Raw_1.bin): Recording ghep cac phan
thanh mot dong lien tuc, mot frame co the nam vat qua ranh gioi hai file.
"""
from __future__ import annotations

import os
from typing import Iterator, Sequence

import numpy as np

from .radarcfg import RadarCfg


def lvds_to_complex(words: np.ndarray) -> np.ndarray:
    """int16 [..., 4k] -> complex64 [..., 2k]."""
    b = np.asarray(words).reshape(-1, 4).astype(np.float32)
    out = np.empty((b.shape[0], 2), dtype=np.complex64)
    out[:, 0] = b[:, 0] + 1j * b[:, 2]
    out[:, 1] = b[:, 1] + 1j * b[:, 3]
    return out.reshape(-1)


def complex_to_lvds(x: np.ndarray) -> np.ndarray:
    """Nguoc cua lvds_to_complex (dung cho test / mo phong ra file .bin)."""
    x = np.asarray(x).reshape(-1, 2)
    w = np.empty((x.shape[0], 4), dtype=np.int16)
    w[:, 0] = np.round(x[:, 0].real)
    w[:, 1] = np.round(x[:, 1].real)
    w[:, 2] = np.round(x[:, 0].imag)
    w[:, 3] = np.round(x[:, 1].imag)
    return w.reshape(-1)


class Recording:
    """Mot lan thu (1..n file .bin noi tiep). frame(i) -> [nloop, ntx, nrx, nadc] complex64.

    Truc 1 la SLOT TDM (thu tu phat), khong phai TX logic.
    skip_bytes: bo qua dau file de frame 0 bat dau dung ranh gioi frame. Can khi file la
    phan thu k>0 cua mot lan thu bi DCA1000 / mmWave Studio cat o ~1 GB.
    """

    def __init__(self, paths: str | Sequence[str], cfg: RadarCfg, skip_bytes: int = 0):
        self.paths = [paths] if isinstance(paths, str) else list(paths)
        self.cfg = cfg
        if skip_bytes % 2:
            raise ValueError('skip_bytes phai chan (int16)')
        self.skip_words = skip_bytes // 2
        self._mm = [np.memmap(p, dtype=np.int16, mode='r') for p in self.paths]
        self._starts = np.cumsum([0] + [m.size for m in self._mm]) - self.skip_words
        total = int(self._starts[-1])
        self.n_frames = total // cfg.words_per_frame
        self.dropped_words = total - self.n_frames * cfg.words_per_frame
        if self.n_frames == 0:
            raise ValueError(f'{self.paths}: khong du 1 frame')

    @property
    def name(self) -> str:
        return os.path.splitext(os.path.basename(self.paths[0]))[0]

    def _words(self, start: int, count: int) -> np.ndarray:
        end = start + count
        parts = []
        for i, m in enumerate(self._mm):
            a, b = int(self._starts[i]), int(self._starts[i + 1])
            lo, hi = max(start, a), min(end, b)
            if lo < hi:
                parts.append(np.asarray(m[lo - a:hi - a]))
        return parts[0] if len(parts) == 1 else np.concatenate(parts)

    def frame(self, i: int) -> np.ndarray:
        if not 0 <= i < self.n_frames:
            raise IndexError(i)
        c = self.cfg
        w = self._words(i * c.words_per_frame, c.words_per_frame)
        return lvds_to_complex(w).reshape(c.nloop, c.ntx, c.nrx, c.nadc)

    def frames(self, start: int = 0, stop: int | None = None) -> Iterator[tuple[int, np.ndarray]]:
        stop = self.n_frames if stop is None else min(stop, self.n_frames)
        for i in range(start, stop):
            yield i, self.frame(i)

    def t(self, i) -> np.ndarray:
        """Thoi diem (s) cua frame i, tinh tu frame 0 (frame period co dinh)."""
        return np.asarray(i) * self.cfg.frame_dt

    def lane_self_test(self, min_ratio: float = 10.0) -> float:
        """Beat tone phai 1 phia (single-sideband); sai pairing I/Q -> pho doi xung."""
        x = self.frame(0)[0, 0, 0]
        P = np.abs(np.fft.fft(x * np.hanning(x.size))) ** 2
        k = int(np.argmax(P[1:])) + 1
        ratio = float(P[k] / max(P[(x.size - k) % x.size], 1e-12))
        if ratio < min_ratio:
            raise ValueError(f'lane pairing sai? peak/mirror = {ratio:.1f}')
        return ratio
