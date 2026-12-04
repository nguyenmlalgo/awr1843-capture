"""Dieu phoi mot buoi thu: nap cau hinh, start / stop, thu muc moi lan thu, meta.json.

Bo cuc:  <goc>/raw/<session>/trial_<id>/
  radar_raw_0.bin        ADC (giong file raw mmWave Studio, doc bang mmwcap/dcafile.py)
  radar.cfg              file .cfg da nap
  radar_frames.npz       thoi diem den moi khung, byte mat moi khung, khoang trong
  radar_capture_log.txt  log UART / DCA1000
  cam1.mp4, cam1_timestamps.csv
  meta.json
Trinh tu: Start = camera -> nhan UDP -> DCA1000 ghi -> sensorStart ; Stop = sensorStop -> DCA1000 dung -> nhan -> camera.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import threading
import time

import numpy as np

from . import cfgcheck, cfggen, radar_uart, sync
from .dca_ctrl import Dca1000
from .udp_rx import Receiver

NAME_RE = re.compile(r'^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,63}$')     # khong bat dau bang '.' (chan '..')


def git_commit() -> str:
    try:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return subprocess.run(['git', 'rev-parse', '--short', 'HEAD'], capture_output=True, text=True,
                              timeout=5, cwd=root).stdout.strip()
    except Exception:
        return ''


def iq_side_db(bin_path: str, cfg_path: str, n: int = 5) -> float:
    """Nang luong nua duong / nua am cua pho cu ly (dB), trung binh n khung rai deu.

    Du lieu dung (nhu mmWave Studio): duong, thuong +7..+12 dB. Am -> I/Q bi dao (pho lat), kiem adcbufCfg sampleSwap.
    """
    from .dcafile import Recording
    from .radarcfg import parse_cfg
    rec = Recording(bin_path, parse_cfg(cfg_path))
    if rec.n_frames == 0:
        raise ValueError('khong co khung nao')
    P = 0.0
    for i in np.linspace(0, rec.n_frames - 1, min(n, rec.n_frames)).astype(int):
        x = rec.frame(int(i))
        P = P + (np.abs(np.fft.fft(x - x.mean(-1, keepdims=True), axis=-1)) ** 2).mean((0, 1, 2))
    h = P.size // 2
    return float(10 * np.log10(P[1:h].sum() / max(P[h + 1:].sum(), 1e-30)))


class Session:
    def __init__(self, out_root, uart='/dev/ttyACM0', baud=115200, fpga_ip='192.168.33.180',
                 host_ip='192.168.33.30', data_port=4098, camera=None, make_serial=None, make_dca=None):
        self.out_root = out_root
        self.uart, self.baud = uart, baud
        self.fpga_ip, self.host_ip, self.data_port = fpga_ip, host_ip, data_port
        self.camera = camera
        self._make_serial = make_serial or (lambda: radar_uart.Serial(radar_uart.find_port(self.uart), self.baud))
        self._make_dca = make_dca or (lambda: Dca1000(self.fpga_ip, self.host_ip))
        self.ser = self.dca = self.rx = None
        self.state = 'idle'                       # idle -> ready -> recording -> ready
        self.cfg_name = self.cfg_path = None
        self.cfg_diff: list[str] = []
        self.cfg_fresh = False                    # cau hinh vua nap, chua sensorStart
        self.trial_dir = None
        self.t_start = None
        self.last_result: dict = {}
        self.log_lines: list[str] = []
        self._lock = threading.Lock()
        self._stop_lock = threading.Lock()         # Stop tu giao dien va tu dong (so khung) khong chong nhau
        self.n_frames_req = 0

    # ---------------------------------------------------------------- log
    def log(self, msg: str):
        line = f'{dt.datetime.now():%H:%M:%S} {msg}'
        with self._lock:
            self.log_lines = (self.log_lines + [line])[-200:]
        if self.trial_dir and self.state in ('recording', 'stopping'):
            with open(os.path.join(self.trial_dir, 'radar_capture_log.txt'), 'a') as f:
                f.write(line + '\n')

    # ---------------------------------------------------------------- cau hinh
    @staticmethod
    def list_cfgs() -> list[str]:
        d = cfggen.CFG_DIR
        return sorted(f for f in os.listdir(d) if f.endswith('.cfg')) if os.path.isdir(d) else []

    def load_cfg(self, name: str) -> dict:
        if self.state == 'recording':
            raise RuntimeError('dang thu, khong nap cau hinh')
        if name not in self.list_cfgs():
            raise ValueError(f'khong co {name} trong {cfggen.CFG_DIR}')
        path = os.path.join(cfggen.CFG_DIR, name)
        diff = cfgcheck.compare(path)
        for d in diff:
            self.log(f'CANH BAO khac cau hinh tham chieu: {d}')
        if self.ser is not None:                  # mo lai moi lan nap: board co the vua rut nguon / doi cong
            try:
                self.ser.close()
            except OSError:
                pass
        self.ser = self._make_serial()
        radar_uart.send_cfg(self.ser, cfgcheck.cli_lines(path), log=self.log)
        if self.dca is None:
            self.dca = self._make_dca()
        ver = self.dca.configure()
        self.log(f'DCA1000 da cau hinh (FPGA {ver})')
        self.cfg_name, self.cfg_path, self.cfg_diff = name, path, diff
        self.cfg_fresh = True
        self.state = 'ready'
        return dict(cfg=name, diff=diff, hash=cfgcheck.signature_hash(path), fpga=ver)

    # ---------------------------------------------------------------- thu
    def start(self, session: str, trial: str, scenario: str = '', notes: str = '', n_frames: int = 0) -> str:
        """n_frames > 0: firmware tu dung sau dung n_frames khung (frameCfg numFrames), giao dien tu Stop."""
        n_frames = int(n_frames or 0)
        if n_frames < 0:
            raise ValueError('so khung phai >= 0')
        if self.state != 'ready':
            raise RuntimeError('chua nap cau hinh' if self.state == 'idle' else 'dang thu')
        for v in (session, trial):
            if not NAME_RE.match(v):
                raise ValueError(f'ten khong hop le: {v!r} (chi chu, so, _ . -)')
        d = os.path.join(self.out_root, 'raw', session, f'trial_{trial}')
        if os.path.exists(d):
            raise FileExistsError(f'{d} da ton tai (du lieu tho bat bien, khong ghi de)')
        with open(self.cfg_path) as f:
            text = f.read()
        if n_frames:
            text = cfggen.set_num_frames(text, n_frames)
        if not self.cfg_fresh or n_frames:        # 'sensorStart 0' treo firmware -> nap lai du cau hinh
            radar_uart.send_cfg(self.ser, cfgcheck.cli_lines_text(text), log=lambda m: None)
            self.log('da nap lai cau hinh truoc khi thu' + (f' (numFrames = {n_frames})' if n_frames else ''))
        os.makedirs(d)
        self.trial_dir = d
        with open(os.path.join(d, 'radar.cfg'), 'w') as f:         # dung cau hinh da gui (ke ca numFrames)
            f.write(text)
        self.meta = dict(session=session, trial_id=trial, scenario=scenario, operator_notes=notes,
                         chirp_config=self.cfg_name, chirp_signature=cfgcheck.signature_hash(self.cfg_path),
                         chirp_diff_vs_ref=self.cfg_diff,
                         ref_config=os.path.basename(cfgcheck.REF_CFG), software_commit=git_commit(), flags=[],
                         n_frames_requested=n_frames)
        self.n_frames_req = n_frames
        fb = cfgcheck.frame_bytes(self.cfg_path)
        swap = cfgcheck.iq_swap(self.cfg_path)
        self.meta['iq_swapped_by_recorder'] = swap     # True: file da dao I/Q ve dinh dang mmWave Studio
        self.rx = Receiver(self.host_ip, self.data_port, os.path.join(d, 'radar_raw_0.bin'),
                           os.path.join(d, 'radar_frames.npz'), fb, swap)
        try:
            if self.camera is not None:
                self.camera.start_recording(os.path.join(d, 'cam1.mp4'), os.path.join(d, 'cam1_timestamps.csv'))
            rcvbuf = self.rx.start()
            self.state = 'recording'
            self.log(f'bat dau {d} (SO_RCVBUF {rcvbuf >> 20} MB, khung {fb} byte)')
            if rcvbuf < 8 << 20:
                self.log('CANH BAO bo dem UDP nho: sudo sysctl -w net.core.rmem_max=67108864')
            self.dca.start()
            self.t_start = time.time()
            self.cfg_fresh = False
            radar_uart.sensor_start(self.ser)
            self.log('sensorStart')
        except Exception as e:
            self.log(f'LOI khi bat dau: {e}')
            self._teardown()
            self.state = 'ready'
            raise
        self.meta.update(t_start_unix=self.t_start, udp_rcvbuf_bytes=rcvbuf)
        if n_frames:
            deadline = time.monotonic() + n_frames * cfgcheck.frame_period_s(self.cfg_path) + 3.0
            threading.Thread(target=self._auto_stop, args=(self.rx, n_frames, deadline), daemon=True).start()
        return d

    def _auto_stop(self, rx, n, deadline):
        """Tu Stop khi bo nhan du n khung (hoac qua han); bo qua neu nguoi dung da Stop truoc."""
        while self.state == 'recording' and self.rx is rx:
            if rx.stats()['frames'] >= n or time.monotonic() > deadline:
                time.sleep(0.2)                    # cho goi cuoi
                try:
                    self.stop(auto=True)
                except RuntimeError:
                    pass                           # da dung
                except Exception as e:             # noqa: BLE001
                    self.log(f'LOI tu dung: {e}')
                return
            time.sleep(0.05)

    def _teardown(self):
        for fn in (lambda: radar_uart.sensor_stop(self.ser), lambda: time.sleep(0.3), self.dca.stop,
                   lambda: time.sleep(0.3), self.rx.stop):
            try:
                fn()
            except Exception as e:
                self.log(f'LOI khi dung: {e}')
        st = getattr(self.dca, 'async_status', None)
        if st:
            self.log('DCA1000 bao trang thai khong dong bo 0x0A: ' + ', '.join(f'{x:#06x}' for x in st))
            st.clear()
        return self.camera.stop_recording() if self.camera is not None else 0

    def stop(self, auto: bool = False) -> dict:
        with self._stop_lock:
            if self.state != 'recording':
                raise RuntimeError('khong dang thu')
            self.state = 'stopping'
            if auto:
                self.log(f'du {self.n_frames_req} khung -> tu dung')
            return self._stop()

    def _stop(self) -> dict:
        try:
            n_cam = self._teardown()
            t_stop = time.time()
            res = self.finish(n_cam, t_stop)
            self.log(f'dung: {res["radar"]["n_frames"]} khung radar, mat {res["radar"]["lost_pct"]:.3f}% byte, '
                     f'{n_cam} khung camera')
        finally:
            self.state = 'ready'                   # chi sau khi da ghi meta.json
        return res

    def finish(self, n_cam: int, t_stop: float) -> dict:
        d = self.trial_dir
        z = np.load(os.path.join(d, 'radar_frames.npz'))
        nb = int(z['file_bytes'])
        radar = dict(n_frames=int(z['n_frames']), file_bytes=nb, lost_bytes=int(z['lost_bytes']),
                     lost_packets=int(z['lost_pkt']), late_packets=int(z['late_pkt']),
                     lost_pct=100.0 * int(z['lost_bytes']) / max(nb, 1),
                     frames_with_loss=int((z['frame_lost_bytes'] > 0).sum()))
        try:
            radar['clock'] = sync.fit_frame_clock(z['frame_t_ns'], z['frame_lost_bytes'],
                                                  cfgcheck.frame_period_s(self.cfg_path))
        except ValueError as e:
            radar['clock'] = dict(error=str(e))
        try:
            radar['iq_side_db'] = iq_side_db(os.path.join(d, 'radar_raw_0.bin'), self.cfg_path)
            if radar['iq_side_db'] < 0:
                self.meta['flags'].append('pho_cu_ly_lat_iq')
        except Exception as e:
            radar['iq_side_db'] = None
            self.log(f'khong kiem duoc I/Q: {e}')
        cam = dict(n_frames=n_cam)
        ts = os.path.join(d, 'cam1_timestamps.csv')
        if n_cam > 1 and os.path.exists(ts):
            t = np.loadtxt(ts, delimiter=',', skiprows=1, usecols=1, ndmin=1) * 1e-9
            dtf = np.diff(t)
            cam.update(fps_mean=float(1 / dtf.mean()), dt_max_ms=float(dtf.max() * 1e3))
        if radar['lost_bytes']:
            self.meta['flags'].append('mat_goi_udp')
        if self.n_frames_req and radar['n_frames'] != self.n_frames_req:
            self.meta['flags'].append('so_khung_khac_yeu_cau')
            self.log(f'CANH BAO nhan {radar["n_frames"]} khung, yeu cau {self.n_frames_req}')
        self.meta.update(t_stop_unix=t_stop, duration_s=t_stop - self.t_start, radar=radar, camera=cam)
        with open(os.path.join(d, 'meta.json'), 'w') as f:
            json.dump(self.meta, f, indent=2, ensure_ascii=False)
        self.last_result = self.meta
        return self.meta

    # ---------------------------------------------------------------- trang thai
    def status(self) -> dict:
        s = dict(state=self.state, cfg=self.cfg_name, cfg_diff=self.cfg_diff, trial_dir=self.trial_dir,
                 log=self.log_lines[-30:])
        if self.cfg_path:
            s['frame_period_s'] = cfgcheck.frame_period_s(self.cfg_path)
        if self.state == 'recording':
            s['n_frames_req'] = self.n_frames_req
        if self.state == 'recording' and self.rx is not None:
            r = self.rx.stats()
            el = time.time() - self.t_start if self.t_start else 0.0
            r.update(elapsed_s=el, mb_per_s=r['bytes'] / max(el, 1e-6) / 1e6,
                     lost_pct=100.0 * r['lost_bytes'] / max(r['bytes'] + r['lost_bytes'], 1))
            s['radar'] = r
        if self.camera is not None:
            s['camera'] = dict(fps=self.camera.fps_now(), recorded=self.camera.n_rec if self.state == 'recording' else 0,
                               error=self.camera.error, size=list(self.camera.size))
        try:
            du = shutil.disk_usage(self.out_root)
            s['disk_free_gb'] = du.free / 1e9
        except OSError:
            pass
        if self.last_result:
            s['last'] = dict(trial=self.last_result.get('trial_id'), radar=self.last_result.get('radar'),
                             camera=self.last_result.get('camera'), flags=self.last_result.get('flags'))
        return s

    def close(self):
        if self.state == 'recording':
            self.stop()
        for o in (self.ser, self.dca):
            if o is not None:
                o.close()
