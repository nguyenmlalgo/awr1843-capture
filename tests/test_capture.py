"""Test mmwcap bang du lieu tong hop (khong can phan cung)."""
import io
import json
import os
import socket
import threading
import time

import numpy as np
import pytest

from mmwcap import cfgcheck, dca_ctrl, radar_uart, sync
from mmwcap.udp_rx import Reassembler

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SDK_CFG = os.path.join(ROOT, 'configs', 'awr1843_3tx_128x128_25fps.cfg')
# file kieu mmWave Studio (khong co lenh cua demo SDK) -> phai bi bao loi
STUDIO_CFG_TEXT = '''profileCfg 0 77 4 3 36 0 0 102.015 0 128 8000 0 0 30
channelCfg 15 7 0
adcCfg 2 1
chirpCfg 0 0 0 0 0 0 0 1
chirpCfg 1 1 0 0 0 0 0 4
chirpCfg 2 2 0 0 0 0 0 2
frameCfg 0 2 128 0 40 1 0
'''


def test_sdk_cfg_matches_ref(tmp_path):
    assert cfgcheck.compare(SDK_CFG) == []
    assert cfgcheck.frame_bytes(SDK_CFG) == 786432          # 128 mau * 4 rx * 3 chirp * 128 loop * 4 byte
    bad = tmp_path / 'bad.cfg'
    bad.write_text(open(SDK_CFG).read().replace('102.015', '60'))
    d = cfgcheck.compare(str(bad))
    assert len(d) == 1 and d[0].startswith('profileCfg')
    assert cfgcheck.signature_hash(str(bad)) != cfgcheck.signature_hash(SDK_CFG)


def _packets(data, size=1456):
    return [(i + 1, i * size, data[i * size:(i + 1) * size]) for i in range(-(-len(data) // size))]


def test_reassembler_fills_lost_and_late_packets():
    fb = 4000
    data = np.random.default_rng(1).integers(1, 255, 3 * fb, dtype=np.uint8).tobytes()
    pk = _packets(data, 300)
    lost = {5, 6, 20}
    order = [p for p in pk if p[0] not in lost | {11}]
    order.insert(order.index(next(p for p in order if p[0] == 13)) + 1, pk[10])   # goi 11 den muon
    fh = io.BytesIO()
    ra = Reassembler(fh, fb)
    for t, (seq, bc, pl) in enumerate(order):
        ra.feed(seq, bc, pl, t)
    out = fh.getvalue()
    exp = bytearray(data)
    for seq in lost:
        _, bc, pl = pk[seq - 1]
        exp[bc:bc + len(pl)] = bytes(len(pl))
    assert out == bytes(exp)
    assert ra.lost_bytes == sum(len(pk[s - 1][2]) for s in lost)
    assert ra.lost_pkt == len(lost) and ra.late == 1
    assert len(ra.frame_t) == 3
    assert ra.frame_lost_bytes().sum() == ra.lost_bytes


def test_dca_skips_async_status():
    # DCA1000 gui 0x0A (khong dong bo) truoc phan hoi RECORD_STOP -> bo qua, ghi lai, van nhan dung phan hoi
    srv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    srv.bind(('127.0.0.2', 0))
    port = srv.getsockname()[1]

    def fpga():
        pkt, addr = srv.recvfrom(64)
        srv.sendto(bytes.fromhex('5aa50a00c140aaee'), addr)              # 0x0A, trang thai 0x40c1
        srv.sendto(bytes.fromhex('5aa5') + pkt[2:4] + bytes.fromhex('0000aaee'), addr)
    th = threading.Thread(target=fpga, daemon=True)
    th.start()
    d = dca_ctrl.Dca1000(fpga_ip='127.0.0.2', host_ip='127.0.0.1', cmd_port=port, timeout=2.0)
    try:
        d.stop()
        assert d.async_status == [0x40c1]
    finally:
        d.close()
        srv.close()
    th.join(1)


def test_dca_command_frames():
    assert dca_ctrl.build('SYSTEM_CONNECT') == bytes.fromhex('5aa509000000aaee')
    assert dca_ctrl.build('RECORD_START') == bytes.fromhex('5aa505000000aaee')
    assert dca_ctrl.build('CONFIG_FPGA_GEN', dca_ctrl.FPGA_RAW_2LANE_16BIT) == bytes.fromhex('5aa50300060001020102031eaaee')
    assert dca_ctrl.parse_reply(bytes.fromhex('5aa509000000aaee')) == (9, 0)
    with pytest.raises(ValueError):
        dca_ctrl.parse_reply(bytes.fromhex('00000900'))


def test_uart_send_cfg_over_pty():
    master, slave = os.openpty()
    got = []

    def radar():                         # gia lap CLI: 'Error' cho lenh 'bad', con lai 'Done'
        buf = b''
        while len(got) < 3:
            buf += os.read(master, 1024)
            while b'\n' in buf:
                line, buf = buf.split(b'\n', 1)
                got.append(line.decode())
                os.write(master, b'Error -1\r\n' if line.startswith(b'bad') else b'Done\r\nmmwDemo:/>')
    th = threading.Thread(target=radar, daemon=True)
    th.start()
    ser = radar_uart.Serial(os.ttyname(slave))
    log = []
    radar_uart.send_cfg(ser, ['sensorStop', 'profileCfg 0 77', 'sensorStart'], log=log.append)
    with pytest.raises(radar_uart.CliError):
        radar_uart.send_line(ser, 'bad 1')
    th.join(2)
    assert got == ['sensorStop', 'profileCfg 0 77', 'bad 1']     # sensorStart khong gui khi nap cfg
    ser.close()


def test_frame_clock_recovers_period_and_drift():
    rng = np.random.default_rng(3)
    T, drift, n = 0.04, 30e-6, 3000
    t = 1.7e9 + 0.012 + np.arange(n) * T * (1 + drift) + rng.exponential(0.0005, n)
    t[::97] += 0.02                                              # vai goi bi tre lon
    lost = np.zeros(n, int)
    lost[500:510] = 1456
    c = sync.fit_frame_clock((t * 1e9).astype(np.int64), lost, T)
    assert abs(c['drift_ppm'] - 30) < 2
    assert c['resid_std_ms'] < 1.0
    assert c['n_used'] < n - 10


def _free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(('127.0.0.1', 0))
    p = s.getsockname()[1]
    s.close()
    return p


def test_session_end_to_end_with_fake_hardware(tmp_path):
    from mmwcap.fake import FakeDca, FakeRadarSerial
    from mmwcap.session import Session
    from mmwcap.radarcfg import parse_cfg
    from mmwcap.dcafile import Recording
    port = _free_port()
    dca = FakeDca(cfgcheck.frame_bytes(SDK_CFG), 0.04, port=port)
    s = Session(str(tmp_path), host_ip='127.0.0.1', data_port=port,
                make_serial=lambda: FakeRadarSerial(dca), make_dca=lambda: dca)
    s.load_cfg('awr1843_3tx_128x128_25fps.cfg')
    d = s.start('test', '01')
    time.sleep(1.2)
    meta = s.stop()
    assert meta['radar']['n_frames'] >= 20
    assert meta['radar']['lost_bytes'] == 0
    assert abs(meta['radar']['clock']['period_s'] - 0.04) < 1e-3
    rec = Recording(os.path.join(d, 'radar_raw_0.bin'), parse_cfg(os.path.join(d, 'radar.cfg')))
    assert rec.n_frames == meta['radar']['n_frames']
    raw = np.fromfile(os.path.join(d, 'radar_raw_0.bin'), np.uint8, count=dca.fb)
    assert raw.tobytes() == dca._frame(0)
    assert dca.swap_iq                                           # cfg SDK: sampleSwap 1 -> firmware gui I/Q dao
    m = json.load(open(os.path.join(d, 'meta.json')))
    assert m['chirp_diff_vs_ref'] == [] and m['iq_swapped_by_recorder'] is True
    with pytest.raises(FileExistsError):                         # du lieu tho bat bien
        s.start('test', '01')


def test_iq_side_detects_swapped_iq(tmp_path):
    """Tone tan so duong -> nua duong troi (> 0 dB); dao I/Q (lien hop) -> am."""
    from mmwcap.session import iq_side_db
    from mmwcap.radarcfg import parse_cfg
    from mmwcap.dcafile import complex_to_lvds
    c = parse_cfg(SDK_CFG)
    n = np.arange(c.nadc)
    rng = np.random.default_rng(0)
    for sign, name in ((1, 'pos.bin'), (-1, 'neg.bin')):
        tone = 1000 * np.exp(sign * 2j * np.pi * 10 * n / c.nadc)
        x = np.broadcast_to(tone, (2, c.nloop, c.ntx, c.nrx, c.nadc)) \
            + 5 * (rng.standard_normal((2, c.nloop, c.ntx, c.nrx, c.nadc))
                   + 1j * rng.standard_normal((2, c.nloop, c.ntx, c.nrx, c.nadc)))
        complex_to_lvds(x).tofile(tmp_path / name)
        v = iq_side_db(str(tmp_path / name), SDK_CFG)
        assert (v > 20) if sign > 0 else (v < -20)


def test_swap_iq_bytes_roundtrip():
    """[I0 I1 Q0 Q1] <-> [Q0 Q1 I0 I1]; dao hai lan = goc; lech nhom 8 byte -> loi."""
    from mmwcap.udp_rx import swap_iq_bytes
    from mmwcap.dcafile import complex_to_lvds, lvds_to_complex
    rng = np.random.default_rng(1)
    x = (rng.integers(-500, 500, 64) + 1j * rng.integers(-500, 500, 64)).astype(np.complex64)
    b = complex_to_lvds(x).tobytes()
    y = lvds_to_complex(np.frombuffer(swap_iq_bytes(b, 0), np.int16))
    assert np.allclose(y, 1j * np.conj(x))                      # Q + jI = j * conj(I + jQ)
    assert swap_iq_bytes(swap_iq_bytes(b, 8), 8) == b
    with pytest.raises(ValueError):
        swap_iq_bytes(b[:12], 0)
    studio = os.path.join(os.environ.get('TMPDIR', '/tmp'), f'mmwcap_studio_{os.getpid()}.cfg')
    with open(studio, 'w') as f:
        f.write(STUDIO_CFG_TEXT)
    try:
        assert cfgcheck.iq_swap(SDK_CFG) and not cfgcheck.iq_swap(studio)
    finally:
        os.remove(studio)


# ---------------------------------------------------------------- tao / kiem cau hinh (cfggen)
def test_cfggen_roundtrip_matches_ref():
    from mmwcap import cfggen
    from mmwcap.radarcfg import parse_cfg
    p = cfggen.params_from_cfg(SDK_CFG)
    text = cfggen.build_cfg(p)
    assert text == open(SDK_CFG).read()                         # sinh lai = file goc tung byte
    a = cfggen.analyze(text)
    assert a['errors'] == [] and a['warnings'] == []
    c = parse_cfg(SDK_CFG)
    d = a['derived']
    assert d['same_as_ref'] and d['signature'] == cfgcheck.signature_hash(SDK_CFG)
    assert abs(d['range_res_m'] - c.range_step) < 1e-12 and abs(d['vel_res_m_s'] - c.doppler_step) < 1e-12
    assert d['frame_bytes'] == 786432 and abs(d['duty_pct'] - 38.4) < 1e-9


def test_cfggen_checks_catch_violations():
    from dataclasses import replace
    from mmwcap import cfggen
    p = cfggen.params_from_cfg(SDK_CFG)
    err = lambda q: cfggen.analyze(cfggen.build_cfg(q))['errors']
    assert any('lay mau ADC' in e for e in err(replace(p, n_adc=512)))
    assert any('chu ky khung' in e for e in err(replace(p, frame_period_ms=10.0)))
    assert any('76-81' in e for e in err(replace(p, start_freq_ghz=80.0)))
    assert any('L3' in e for e in err(replace(p, n_loops=256)))
    assert any('TX' in e for e in err(replace(p, tx_order=(0, 0, 1))))
    text = open(SDK_CFG).read()
    assert any('sampleSwap' in e for e in cfggen.analyze(text.replace('adcbufCfg -1 0 1 1 1', 'adcbufCfg -1 0 0 1 1'))['errors'])
    assert any('lvdsStreamCfg' in e for e in cfggen.analyze(text.replace('lvdsStreamCfg -1 0 1 0', 'lvdsStreamCfg -1 0 0 0'))['errors'])
    assert any('thieu lenh' in e for e in cfggen.analyze(STUDIO_CFG_TEXT)['errors'])   # file mmWave Studio
    w = cfggen.analyze(cfggen.build_cfg(replace(p, n_loops=64)))
    assert w['errors'] == [] and any('KHAC' in x for x in w['warnings']) and not w['derived']['same_as_ref']


def test_num_frames_not_part_of_signature():
    from mmwcap import cfggen
    t = cfggen.set_num_frames(open(SDK_CFG).read(), 250)
    assert 'frameCfg 0 2 128 250 40 1 0' in t
    assert cfggen.analyze(t)['derived']['signature'] == cfgcheck.signature_hash(SDK_CFG)


def test_save_cfg_refuses_bad_or_existing(tmp_path):
    from dataclasses import replace
    from mmwcap import cfggen
    text = cfggen.build_cfg(replace(cfggen.params_from_cfg(SDK_CFG), n_loops=64))
    name = cfggen.save_cfg('thu_64', text, 'test', cfg_dir=str(tmp_path))
    assert name == 'thu_64.cfg' and 'KHAC cau hinh tham chieu' in (tmp_path / name).read_text()
    with pytest.raises(FileExistsError):
        cfggen.save_cfg('thu_64.cfg', text, cfg_dir=str(tmp_path))
    for bad in ('../x.cfg', '.an.cfg', 'a b.cfg'):
        with pytest.raises(ValueError):
            cfggen.save_cfg(bad, text, cfg_dir=str(tmp_path))
    with pytest.raises(ValueError):                              # cau hinh loi -> khong luu
        cfggen.save_cfg('loi.cfg', text.replace('adcbufCfg -1 0 1 1 1', 'adcbufCfg -1 0 0 1 1'), cfg_dir=str(tmp_path))
    assert not (tmp_path / 'loi.cfg').exists()


def test_session_fixed_frames_auto_stop(tmp_path):
    from mmwcap.fake import FakeDca, FakeRadarSerial
    from mmwcap.session import Session
    port = _free_port()
    dca = FakeDca(cfgcheck.frame_bytes(SDK_CFG), 0.04, port=port)
    s = Session(str(tmp_path), host_ip='127.0.0.1', data_port=port,
                make_serial=lambda: FakeRadarSerial(dca), make_dca=lambda: dca)
    s.load_cfg('awr1843_3tx_128x128_25fps.cfg')
    d = s.start('test', '01', n_frames=15)
    t_end = time.time() + 6
    while s.state != 'ready' and time.time() < t_end:
        time.sleep(0.05)
    assert s.state == 'ready'                                   # tu dung, khong ai bam Stop
    m = json.load(open(os.path.join(d, 'meta.json')))
    assert m['n_frames_requested'] == 15 and m['radar']['n_frames'] == 15
    assert 'so_khung_khac_yeu_cau' not in m['flags']        # (du lieu gia: co iq khong co nghia)
    assert 'frameCfg 0 2 128 15 40 1 0' in open(os.path.join(d, 'radar.cfg')).read()
    assert m['chirp_signature'] == cfgcheck.signature_hash(SDK_CFG)
    d2 = s.start('test', '02')                                  # lan sau: chay den khi Stop
    time.sleep(0.8)
    assert s.state == 'recording'
    m2 = s.stop()
    assert m2['n_frames_requested'] == 0 and m2['radar']['n_frames'] >= 10
    assert 'frameCfg 0 2 128 0 40 1 0' in open(os.path.join(d2, 'radar.cfg')).read()
    s.close()


def test_web_cfg_preview_and_save(tmp_path, monkeypatch):
    import urllib.request
    from http.server import ThreadingHTTPServer
    from mmwcap import cfggen, web
    from mmwcap.session import Session
    monkeypatch.setattr(cfggen, 'CFG_DIR', str(tmp_path))
    import shutil
    shutil.copy(SDK_CFG, tmp_path / 'awr1843_3tx_128x128_25fps.cfg')
    srv = ThreadingHTTPServer(('127.0.0.1', 0), web.make_handler(Session(str(tmp_path))))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f'http://127.0.0.1:{srv.server_address[1]}'

    def post(path, body):
        req = urllib.request.Request(url + path, json.dumps(body).encode(), {'Content-Type': 'application/json'})
        try:
            return json.load(urllib.request.urlopen(req))
        except urllib.error.HTTPError as e:
            return json.load(e)
    p = dataclasses_asdict(cfggen.params_from_cfg(SDK_CFG))
    p['n_loops'] = 64
    r = post('/api/cfg/preview', {'params': p, 'base': 'awr1843_3tx_128x128_25fps.cfg'})
    assert r['ok'] and 'frameCfg 0 2 64 0 40 1 0' in r['result']['text'] and r['result']['errors'] == []
    r2 = post('/api/cfg/save', {'name': 'w64', 'text': r['result']['text']})
    assert r2['ok'] and (tmp_path / 'w64.cfg').exists()
    assert not post('/api/cfg/save', {'name': 'w64', 'text': r['result']['text']})['ok']   # khong ghi de
    page = urllib.request.urlopen(url + '/cfg').read().decode()
    assert 'Tạo / sửa cấu hình' in page
    srv.shutdown()


def dataclasses_asdict(x):
    import dataclasses
    return dataclasses.asdict(x)


# ---------------------------------------------------------------- do tre camera bang vay tay (syncwave)
def _wave(seed=0, dur=40.0, f_lo=0.5, f_hi=2.0):
    """Chuyen dong ngang ngau nhien bang hep, ham lien tuc theo t (tong sin)."""
    rng = np.random.default_rng(seed)
    f = rng.uniform(f_lo, f_hi, 30)
    ph = rng.uniform(0, 2 * np.pi, 30)
    amp = rng.uniform(0.5, 1.0, 30)
    return lambda t: (amp[:, None] * np.sin(2 * np.pi * f[:, None] * np.asarray(t)[None] + ph[:, None])).sum(0)


def test_syncwave_recovers_known_lag():
    from mmwcap.syncwave import estimate_lag, segment_lags, verdict
    rng = np.random.default_rng(1)
    hand = _wave()
    lag = 0.037
    tr = 100.0 + np.arange(0, 40, 0.04)                                  # radar 25 fps
    tc = 100.0 + np.cumsum(rng.normal(1 / 30, 0.003, 1200))             # camera 30 fps, rung moc
    x = hand(tr) + rng.normal(0, 0.05, tr.size)
    x[rng.choice(tr.size, 20, replace=False)] = np.nan                   # khung bi bo
    u = 0.3 * hand(tc - lag) + rng.normal(0, 0.02, tc.size)
    r = estimate_lag(tr, x, tc, u, sign=1)
    assert abs(r['lag_s'] - lag) < 0.003 and r['peak'] > 0.9 and r['sign'] == 1
    r = estimate_lag(tr, x, tc, -u, sign=-1)                             # anh lat guong -> dau am
    assert abs(r['lag_s'] - lag) < 0.003 and r['sign'] == -1
    r = estimate_lag(tr, x, tc, u, sign=None, deriv=True)                # |dx/dt|: khong can dau
    assert abs(r['lag_s'] - lag) < 0.005
    segs = segment_lags(tr, x, tc, u, sign=1)
    v = verdict(estimate_lag(tr, x, tc, u, sign=1)['peak'], segs)
    assert v['pass'] and abs(v['seg_lag_median_ms'] - 37) < 3


def test_syncwave_periodic_fixed_sign_and_uncorrelated():
    from mmwcap.syncwave import estimate_lag
    tr = np.arange(0, 40, 0.04)
    tc = np.arange(0, 40, 1 / 30)
    f0, lag = 1.05, 0.2                                                  # vay deu: dinh am o lag - T/2 nam trong +-300 ms
    x = np.sin(2 * np.pi * f0 * tr)
    u = np.sin(2 * np.pi * f0 * (tc - lag))
    assert abs(estimate_lag(tr, x, tc, u, sign=1)['lag_s'] - lag) < 0.003
    other = _wave(seed=7)
    r = estimate_lag(tr, _wave(seed=3)(tr), tc, other(tc), sign=1)
    assert r['peak'] < 0.3


def test_syncwave_radar_lateral_picks_near_range():
    from mmwcap.syncwave import radar_lateral
    dt = np.dtype([('frame', 'i4'), ('x', 'f4'), ('range', 'f4'), ('snr_db', 'f4')])
    rows = []
    for k in range(50):
        xs = 0.2 * np.sin(k / 5)
        rows += [(k, xs, 0.5, 20.0), (k, xs + 0.01, 0.52, 15.0), (k, 2.0, 3.0, 25.0)]    # tay gan + nguoi xa
    p = np.array(rows, dt)
    bad = np.zeros(50, bool)
    bad[10] = True
    t, x, win = radar_lateral(p, np.arange(50) * 0.04, bad)
    assert win[0] < 0.5 < win[1] and np.isnan(x[10])
    assert np.allclose(x[[0, 20]], 0.2 * np.sin(np.array([0, 20]) / 5), atol=0.011)


def test_syncwave_adc_lateral_synthetic():
    # mot muc tieu o cu ly biet truoc, dich ngang theo thoi gian + van toc xuyen tam -> x = r * ux
    from mmwcap.radarcfg import parse_cfg
    from mmwcap.syncwave import LUT_1843, adc_lateral
    cfg = parse_cfg(SDK_CFG)
    L, S, R, N = cfg.nloop, cfg.ntx, cfg.nrx, cfg.nadc
    k0, v = 7, 0.5                                                       # bin cu ly 7 (~0.64 m), 0.5 m/s
    r0 = k0 * cfg.range_step
    tc = cfg.chirp_period_s
    rng = np.random.default_rng(0)

    class Rec:
        n_frames = 12

        def frame(self, i):
            ux = 0.3 * np.sin(i / 2)
            m = np.arange(L)[:, None] * S + np.arange(S)[None]             # chi so chirp [L, S]
            ph_d = np.exp(4j * np.pi * v * m * tc / cfg.lambda_m)
            ant = np.empty((S, R), complex)
            for s, t in enumerate(cfg.tx_slots):
                for r in range(R):
                    row, col = LUT_1843[t * 4 + r]
                    ant[s, r] = np.exp(1j * np.pi * (col * ux + row * 0.0))
            rngt = np.exp(2j * np.pi * k0 * np.arange(N) / N)
            x = 100 * ph_d[:, :, None, None] * ant[None, :, :, None] * rngt[None, None, None, :]
            return (x + rng.normal(0, 1, x.shape) + 1j * rng.normal(0, 1, x.shape)).astype(np.complex64)

    t, x, win = adc_lateral(Rec(), cfg, np.arange(12) * 0.04, r_search_max=1.5, probe_step=1)
    assert win[0] < r0 < win[1]
    assert np.allclose(x, r0 * 0.3 * np.sin(np.arange(12) / 2), atol=0.02)
