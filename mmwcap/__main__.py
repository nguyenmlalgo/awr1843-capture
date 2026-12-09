"""mmwcap: giao dien web thu du lieu + cong cu kiem.

  python -m mmwcap serve --out ~/mmwave_data            giao dien http://127.0.0.1:8000
  python -m mmwcap serve --fake --camera none --out /tmp/x   chay thu khong can phan cung
  python -m mmwcap check-cfg configs/x.cfg               chu ky chirp, so voi cau hinh tham chieu
  python -m mmwcap inspect <trial_dir>                    kiem nhanh mot lan thu
  python -m mmwcap clock --trial <trial_dir>              khop dong ho khung radar
  python -m mmwcap syncwave --trial <trial_dir>           do tre camera so voi radar (quet ngang)
"""
from __future__ import annotations

import argparse
import json
import os
import sys


def cmd_serve(a):
    from . import cfgcheck, cfggen, web
    from .session import Session
    if a.cfg_dir:
        cfggen.CFG_DIR = os.path.abspath(a.cfg_dir)
    if a.ref:
        cfgcheck.REF_CFG = cfggen.TEMPLATE = os.path.abspath(a.ref)
    cam = None
    if a.camera != 'none':
        from .camera import Camera
        cam = Camera(a.camera, a.width, a.height, a.fps)
        cam.open()
    if a.fake:
        from .fake import FakeDca, FakeRadarSerial
        ref = cfgcheck.REF_CFG
        dca = FakeDca(cfgcheck.frame_bytes(ref), cfgcheck.frame_period_s(ref), a.fake_src, a.fake_drop,
                      port=a.data_port)
        kw = dict(make_serial=lambda: FakeRadarSerial(dca), make_dca=lambda: dca, host_ip='127.0.0.1')
        print('CHE DO GIA LAP: radar + DCA1000 gia, du lieu KHONG phai do that')
    else:
        kw = dict(host_ip=a.host_ip)
    sess = Session(os.path.expanduser(a.out), uart=a.uart, baud=a.baud, fpga_ip=a.fpga_ip, data_port=a.data_port,
                   camera=cam, **kw)
    web.serve(sess, a.port)
    return 0


def cmd_check_cfg(a):
    from . import cfgcheck, cfggen
    diff = cfgcheck.compare(a.cfg, a.ref)
    print(f'{a.cfg}: chu ky {cfgcheck.signature_hash(a.cfg)}, {cfgcheck.frame_bytes(a.cfg)} byte/khung')
    print('TRUNG cau hinh tham chieu' if not diff else 'KHAC cau hinh tham chieu:\n  ' + '\n  '.join(diff))
    with open(a.cfg) as f:
        r = cfggen.analyze(f.read())
    for e in r['errors']:
        print('LOI      ', e)
    for w in r['warnings']:
        print('CANH BAO ', w)
    d = r['derived']
    if d:
        print(f"cu ly {100 * d['range_res_m']:.2f} cm / toi da {d['range_max_m']:.2f} m; van toc {d['vel_res_m_s']:.3f} m/s / "
              f"±{d['vel_max_m_s']:.2f} m/s; {d['fps']:.2f} khung/s; {d['mb_per_s']:.1f} MB/s")
    return 0 if not r['errors'] else 1


def cmd_clock(a):
    from . import cfgcheck, sync
    cfg = os.path.join(a.trial, 'radar.cfg')
    c = sync.fit_trial(os.path.join(a.trial, 'radar_frames.npz'), cfgcheck.frame_period_s(cfg), a.out or None)
    print(json.dumps(c, indent=2))
    return 0


def cmd_inspect(a):
    """Kiem nhanh: so khung, mat goi, chieu I/Q, cap lane, dong ho, camera."""
    from .dcafile import Recording
    from .radarcfg import parse_cfg
    from .session import iq_side_db
    t = a.trial
    with open(os.path.join(t, 'meta.json')) as f:
        m = json.load(f)
    r, c = m['radar'], m['radar'].get('clock', {})
    cfg = os.path.join(t, 'radar.cfg')
    rec = Recording(os.path.join(t, 'radar_raw_0.bin'), parse_cfg(cfg))
    iq = iq_side_db(os.path.join(t, 'radar_raw_0.bin'), cfg)
    lane = rec.lane_self_test(min_ratio=0)
    ok = r['lost_bytes'] == 0 and iq > 0 and lane > 10
    print(f"{t}\n  kich ban      : {m.get('scenario')!r}  ({m.get('duration_s', 0):.1f} s)")
    print(f"  radar         : {r['n_frames']} khung (file doc duoc {rec.n_frames}), mat {r['lost_bytes']} byte / "
          f"{r['lost_packets']} goi" + (f", yeu cau {m['n_frames_requested']}" if m.get('n_frames_requested') else ''))
    print(f"  I/Q           : nua duong / nua am {iq:+.1f} dB ({'dung' if iq > 0 else 'SAI: pho lat'}); "
          f"cap lane {lane:.0f} ({'dung' if lane > 10 else 'SAI'})")
    if 'period_s' in c:
        print(f"  dong ho khung : {1e3 * c['period_s']:.4f} ms, troi {c['drift_ppm']:.1f} ppm, phan du {c['resid_std_ms']:.3f} ms")
    cam = m.get('camera', {})
    if cam.get('fps_mean'):
        print(f"  camera        : {cam['n_frames']} khung, {cam['fps_mean']:.2f} fps, ho lon nhat {cam['dt_max_ms']:.0f} ms")
    print(f"  co            : {m.get('flags') or '-'}\n  => {'DAT' if ok else 'CAN XEM LAI'}")
    return 0 if ok else 1


def cmd_syncwave(a):
    """Tre camera so voi radar tu lan thu quet ngang (mmwcap/syncwave.py)."""
    import numpy as np
    from . import cfgcheck, sync, syncwave as sw
    from .dcafile import Recording
    from .radarcfg import parse_cfg
    from .session import git_commit
    tr = a.trial
    cfg_path = os.path.join(tr, 'radar.cfg')
    fz = np.load(os.path.join(tr, 'radar_frames.npz'))
    clock = sync.fit_frame_clock(fz['frame_t_ns'], fz['frame_lost_bytes'], cfgcheck.frame_period_s(cfg_path))
    n = int(clock['n_frames'])
    t_frames = sync.frame_times(clock, n)         # moc theo dong ho da khop (khung cuoi den muon khong anh huong)
    bad = np.asarray(fz['frame_lost_bytes']) > 0
    rwin = tuple(a.r_window) if a.r_window else None
    cfg = parse_cfg(cfg_path)
    if a.pc:
        t_r, x, rwin = sw.radar_lateral(np.load(a.pc)['points'], t_frames, bad, r_window=rwin,
                                        r_search_max=a.r_search_max)
        source = 'pointcloud'
    else:
        rec = Recording(os.path.join(tr, 'radar_raw_0.bin'), cfg)
        t_r, x, rwin = sw.adc_lateral(rec, cfg, t_frames, bad, r_window=rwin, r_search_max=a.r_search_max)
        source = 'adc'
    t_c, u = sw.camera_lateral(os.path.join(tr, 'cam1.mp4'), os.path.join(tr, 'cam1_timestamps.csv'))
    kw = dict(max_lag_s=a.max_lag)
    full = sw.estimate_lag(t_r, x, t_c, u, sign=a.sign, **kw)
    segs = sw.segment_lags(t_r, x, t_c, u, sign=a.sign, **kw)
    ver = sw.verdict(full['peak'], segs)
    other = sw.estimate_lag(t_r, x, t_c, u, sign=-a.sign, **kw)            # doi chung: dau nguoc
    t_chirp = cfg.nloop * cfg.ntx * cfg.chirp_period_s
    res = dict(trial=os.path.abspath(tr), radar_source=source, software_commit=git_commit(), sign=a.sign,
               max_lag_s=a.max_lag, r_window_m=rwin, clock=clock, n_radar_frames=n,
               n_radar_valid=int(np.isfinite(x).sum()), n_bad_frames=int(bad.sum()),
               n_cam_frames=int(t_c.size), n_cam_valid=int(np.isfinite(u).sum()),
               lag_ms=full['lag_s'] * 1e3, peak=full['peak'], t_chirp_ms=t_chirp * 1e3,
               camera_latency_lower_bound_ms=(full['lag_s'] + t_chirp / 2) * 1e3,
               opposite_sign=dict(lag_ms=other['lag_s'] * 1e3, peak=other['peak']), segments=segs, verdict=ver)
    tr_abs = os.path.abspath(tr).rstrip('/')
    out = a.out or os.path.join('sync_wave', os.path.basename(os.path.dirname(tr_abs)) + '_' + os.path.basename(tr_abs))  # khong ghi vao raw/
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, 'sync_wave.json'), 'w') as f:
        json.dump(res, f, indent=2)
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(3, 1, figsize=(11, 9))
        t0 = max(np.nanmin(t_r), np.nanmin(t_c))
        ax[0].plot(t_r - t0, (x - np.nanmean(x)) / np.nanstd(x), '.-', ms=2, lw=0.7, label='radar x')
        ax[0].plot(t_c - t0 - full['lag_s'], a.sign * (u - np.nanmean(u)) / np.nanstd(u), '.-', ms=2, lw=0.7,
                   label=f'camera u, dich {full["lag_s"] * 1e3:+.1f} ms')
        ax[0].set_xlim(10, 20)
        ax[0].legend(loc='upper right')
        ax[1].plot(full['lags_s'] * 1e3, full['corr'])
        ax[1].axvline(full['lag_s'] * 1e3, color='k', lw=0.8)
        ax[1].set_xlabel('lag (ms), > 0: camera muon hon radar')
        ax[2].scatter([s['t0'] for s in segs], [s['lag_s'] * 1e3 for s in segs], c=[s['peak'] for s in segs],
                      vmin=0, vmax=1)
        ax[2].set_xlabel('dau doan 8 s (s)')
        ax[2].set_ylabel('lag (ms)')
        fig.tight_layout()
        fig.savefig(os.path.join(out, 'sync_wave.png'), dpi=110)
    except ImportError:
        print('(khong co matplotlib: bo qua hinh; cai bang pip install matplotlib)')
    print(json.dumps({k: res[k] for k in ('radar_source', 'lag_ms', 'peak', 'opposite_sign', 'r_window_m',
                                          'n_radar_valid', 'n_cam_valid', 'verdict')}, indent=2))
    print('->', os.path.join(out, 'sync_wave.json'))
    return 0 if ver['pass'] else 2


def main(argv=None):
    ap = argparse.ArgumentParser(prog='python -m mmwcap', description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    q = sub.add_parser('serve', help='giao dien web tai http://127.0.0.1:PORT')
    q.add_argument('--out', default='~/mmwave_data', help='goc du lieu: <out>/raw/<session>/trial_<id>/')
    q.add_argument('--port', type=int, default=8000)
    q.add_argument('--uart', default='auto',
                   help="cong CLI cua radar; 'auto' = /dev/serial/by-id/*XDS110*-if00 (so ttyACMn doi khi rut nguon)")
    q.add_argument('--baud', type=int, default=115200)
    q.add_argument('--fpga-ip', default='192.168.33.180')
    q.add_argument('--host-ip', default='192.168.33.30', help='IP tinh cua card mang noi DCA1000')
    q.add_argument('--data-port', type=int, default=4098)
    q.add_argument('--camera', default='0', help="so /dev/videoN hoac duong dan; 'none' = khong camera")
    q.add_argument('--width', type=int, default=1280)
    q.add_argument('--height', type=int, default=720)
    q.add_argument('--fps', type=int, default=30)
    q.add_argument('--cfg-dir', default=None, help='thu muc chua cac .cfg (mac dinh <repo>/configs)')
    q.add_argument('--ref', default=None, help='cau hinh tham chieu de so chirp (mac dinh configs/awr1843_3tx_128x128_25fps.cfg)')
    q.add_argument('--fake', action='store_true', help='radar + DCA1000 gia lap (chay thu, khong phai du lieu that)')
    q.add_argument('--fake-src', default=None, help='file .bin phat lai trong che do gia lap')
    q.add_argument('--fake-drop', type=float, default=0.0, help='xac suat bo goi trong che do gia lap')
    q.set_defaults(fn=cmd_serve)
    q = sub.add_parser('check-cfg', help='kiem mot file .cfg: chu ky chirp, loi / canh bao, gia tri dan xuat')
    q.add_argument('cfg')
    q.add_argument('--ref', default=None)
    q.set_defaults(fn=cmd_check_cfg)
    q = sub.add_parser('inspect', help='kiem nhanh mot lan thu (thu muc trial_<id>)')
    q.add_argument('trial')
    q.set_defaults(fn=cmd_inspect)
    q = sub.add_parser('syncwave', help='do tre camera so voi radar tu lan thu quet ngang (README muc dong bo)')
    q.add_argument('--trial', required=True, help='thu muc trial_<id>')
    q.add_argument('--out', default=None, help='thu muc ket qua (mac dinh ./sync_wave/<session>_<trial>; khong ghi vao thu muc du lieu tho)')
    q.add_argument('--pc', default=None, help='tuy chon: point cloud .npz (frame, x, range, snr_db) thay cho ADC')
    q.add_argument('--sign', type=int, default=1, choices=(1, -1),
                   help='dau giua x radar va u camera (+1: camera khong lat guong, cung huong nhin)')
    q.add_argument('--max-lag', type=float, default=0.3)
    q.add_argument('--r-window', type=float, nargs=2, default=None, help='cua so cu ly cua vat (m); mac dinh tu tim')
    q.add_argument('--r-search-max', type=float, default=1.5)
    q.set_defaults(fn=cmd_syncwave)

    q = sub.add_parser('clock', help='khop dong ho khung radar t_k = t0 + k T_f cho mot lan thu')
    q.add_argument('--trial', required=True)
    q.add_argument('--out', default=None, help='file .json ket qua')
    q.set_defaults(fn=cmd_clock)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == '__main__':
    sys.exit(main())
