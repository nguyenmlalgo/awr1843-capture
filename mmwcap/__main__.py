"""mmwcap: giao dien web thu du lieu + cong cu kiem.

  python -m mmwcap serve --out ~/mmwave_data            giao dien http://127.0.0.1:8000
  python -m mmwcap serve --fake --camera none --out /tmp/x   chay thu khong can phan cung
  python -m mmwcap check-cfg configs/x.cfg               chu ky chirp, so voi cau hinh tham chieu
  python -m mmwcap inspect <trial_dir>                    kiem nhanh mot lan thu
  python -m mmwcap clock --trial <trial_dir>              khop dong ho khung radar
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
    q = sub.add_parser('clock', help='khop dong ho khung radar t_k = t0 + k T_f cho mot lan thu')
    q.add_argument('--trial', required=True)
    q.add_argument('--out', default=None, help='file .json ket qua')
    q.set_defaults(fn=cmd_clock)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == '__main__':
    sys.exit(main())
