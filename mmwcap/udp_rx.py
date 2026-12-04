"""Nhan goi du lieu DCA1000 (UDP 4098) -> file ADC + thoi diem den cua tung khung.

Goi du lieu raw mode: seq u32 | byte_count u48 (so byte da gui truoc goi nay) | payload (<= 1456 byte).
File ra = payload noi lien theo byte_count, KHONG header (giong file raw mmWave Studio -> mmwcap/dcafile.py doc duoc).
Goi mat -> dien 0 dung cho (nhu mmWave Studio), ghi lai khoang trong. Goi den muon -> ghi de vao dung cho.
Dao I/Q (swap_iq): LVDS 2 lane cho nhom 8 byte [I0 I1 Q0 Q1]; demo SDK (sampleSwap 1) gui [Q0 Q1 I0 I1]
-> doi cho hai nua 4 byte cua moi nhom 8 byte truoc khi ghi, de file cung dinh dang file raw cua mmWave Studio.
Thoi diem den: dau thoi gian cua kernel (SO_TIMESTAMPNS, dong ho CLOCK_REALTIME, cung dong ho voi camera).
"""
from __future__ import annotations

import os
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time

import numpy as np

HDR = 10
_ZERO = bytes(1 << 16)
# chi so trong mang thong ke dung chung
ST_PKT, ST_BYTES, ST_LOST_PKT, ST_LOST_BYTES, ST_FRAMES, ST_T_LAST, ST_LATE, ST_READY, ST_DONE = range(9)
N_STATS = 9


def swap_iq_bytes(payload, offset: int) -> bytes:
    """Doi I<->Q (hai nua 4 byte cua moi nhom 8 byte) cho doan byte bat dau o vi tri tuyet doi `offset`.

    Yeu cau offset va do dai chia het cho 8 (goi DCA1000 1456 byte = 182 x 8); khong thi ValueError.
    """
    if offset % 8 or len(payload) % 8:
        raise ValueError(f'goi lech nhom 8 byte (offset {offset}, {len(payload)} byte)')
    return np.frombuffer(payload, np.uint32).reshape(-1, 2)[:, ::-1].tobytes()


def parse_header(pkt) -> tuple[int, int]:
    seq = struct.unpack_from('<I', pkt, 0)[0]
    bc = int.from_bytes(bytes(pkt[4:10]), 'little')
    return seq, bc


def make_packet(seq: int, byte_count: int, payload: bytes) -> bytes:
    """Dung cho test / gia lap."""
    return struct.pack('<I', seq) + byte_count.to_bytes(6, 'little') + payload


class Reassembler:
    """Ghep payload theo byte_count vao file `fh` (mo 'wb' hoac 'w+b'); ghi thoi diem den khi xong moi khung."""

    def __init__(self, fh, frame_bytes: int, swap_iq: bool = False):
        self.fh, self.fb = fh, int(frame_bytes)
        self.swap_iq = swap_iq
        self.end = 0                     # vi tri cuoi file (byte)
        self.first_seq = self.last_seq = None
        self.n_pkt = self.n_bytes = 0
        self.late = 0
        self.gaps: list[list[int]] = []  # [vi tri, so byte] con thieu (bi dien 0)
        self.frame_t: list[int] = []     # thoi diem den (ns) cua goi lam xong khung k

    def _zeros(self, n):
        while n > 0:
            k = min(n, len(_ZERO))
            self.fh.write(_ZERO[:k])
            n -= k

    def feed(self, seq: int, byte_count: int, payload, t_ns: int):
        n = len(payload)
        if self.swap_iq:
            payload = swap_iq_bytes(payload, byte_count)
        self.n_pkt += 1
        self.n_bytes += n
        if self.first_seq is None:
            self.first_seq = seq
        if byte_count >= self.end:
            if byte_count > self.end:
                self.gaps.append([self.end, byte_count - self.end])
                self._zeros(byte_count - self.end)
            self.fh.write(payload)
            self.end = byte_count + n
            while self.end >= (len(self.frame_t) + 1) * self.fb:
                self.frame_t.append(t_ns)
        else:                            # den muon: ghi de vao cho da dien 0
            self.late += 1
            self.fh.seek(byte_count)
            self.fh.write(payload)
            self.fh.seek(self.end)
            self._fill_gap(byte_count, n)
        if self.last_seq is None or seq > self.last_seq:
            self.last_seq = seq

    def _fill_gap(self, pos, n):
        out = []
        for g0, gn in self.gaps:
            a, b = max(g0, pos), min(g0 + gn, pos + n)
            if a >= b:
                out.append([g0, gn])
                continue
            if g0 < a:
                out.append([g0, a - g0])
            if b < g0 + gn:
                out.append([b, g0 + gn - b])
        self.gaps = out

    @property
    def lost_pkt(self) -> int:
        """So goi thieu theo seq (gia su khong trung lap)."""
        return 0 if self.first_seq is None else self.last_seq - self.first_seq + 1 - self.n_pkt

    @property
    def lost_bytes(self) -> int:
        return sum(g[1] for g in self.gaps)

    def frame_lost_bytes(self) -> np.ndarray:
        nf = len(self.frame_t)
        lost = np.zeros(nf, np.int64)
        for g0, gn in self.gaps:
            a, b = g0, g0 + gn
            for k in range(a // self.fb, min((b - 1) // self.fb, nf - 1) + 1):
                lost[k] += min(b, (k + 1) * self.fb) - max(a, k * self.fb)
        return lost

    def summary(self) -> dict:
        return dict(n_pkt=self.n_pkt, n_bytes=self.n_bytes, file_bytes=self.end, lost_pkt=self.lost_pkt,
                    lost_bytes=self.lost_bytes, late_pkt=self.late, n_frames=len(self.frame_t),
                    frame_bytes=self.fb, swap_iq=int(self.swap_iq))

    def save(self, path: str):
        np.savez(path, frame_t_ns=np.asarray(self.frame_t, np.int64), frame_lost_bytes=self.frame_lost_bytes(),
                 gaps=np.asarray(self.gaps, np.int64).reshape(-1, 2), **{k: np.int64(v) for k, v in self.summary().items()})


def bind_or_explain(sock, host_ip: str, port: int):
    """bind; Errno 99 (card mang khong co IP host_ip) -> thong bao cach sua."""
    try:
        sock.bind((host_ip, port))
    except OSError as e:
        sock.close()
        if e.errno == 99:
            raise OSError(99, f'may khong co IP {host_ip} (card noi DCA1000 mat IP, vd vua rut cap): '
                              f'chay "sudo nmcli con up dca1000" roi Nap lai') from None
        raise


def open_socket(host_ip: str, port: int, rcvbuf: int = 32 << 20) -> tuple[socket.socket, int]:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, rcvbuf)
    if hasattr(socket, 'SO_TIMESTAMPNS'):
        s.setsockopt(socket.SOL_SOCKET, socket.SO_TIMESTAMPNS, 1)
    bind_or_explain(s, host_ip, port)
    s.settimeout(0.2)
    return s, s.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)


def _arrival_ns(anc) -> int:
    for level, typ, data in anc:
        if level == socket.SOL_SOCKET and typ == getattr(socket, 'SO_TIMESTAMPNS', -1) and len(data) >= 16:
            sec, nsec = struct.unpack('qq', data[:16])
            return sec * 1_000_000_000 + nsec
    return time.time_ns()


def receive(host_ip, port, bin_path, npz_path, frame_bytes, stop, stats, swap_iq=False):
    """Vong nhan den khi stop() tra True. stats: mang int64 dung chung (o cuoi = SO_RCVBUF khi san sang)."""
    sock, rcvbuf = open_socket(host_ip, port)
    buf = bytearray(2048)
    mv = memoryview(buf)
    with open(bin_path, 'w+b', buffering=8 << 20) as fh:
        ra = Reassembler(fh, frame_bytes, swap_iq)
        stats[ST_READY] = rcvbuf
        while not stop():
            try:
                n, anc, _, _ = sock.recvmsg_into([buf], 64)
            except socket.timeout:
                _publish(ra, stats)               # cap nhat ca khi het goi (khung cuoi cua lan thu co so khung)
                continue
            if n <= HDR:
                continue
            seq, bc = parse_header(mv)
            ra.feed(seq, bc, mv[HDR:n], _arrival_ns(anc))
            if ra.n_pkt % 64 == 0:
                _publish(ra, stats)
        _publish(ra, stats)
        fh.flush()
    ra.save(npz_path)
    sock.close()
    stats[ST_DONE] = 1


def _publish(ra, stats):
    stats[ST_PKT], stats[ST_BYTES] = ra.n_pkt, ra.n_bytes
    stats[ST_LOST_PKT], stats[ST_LOST_BYTES] = ra.lost_pkt, ra.lost_bytes
    stats[ST_FRAMES] = len(ra.frame_t)
    stats[ST_T_LAST] = ra.frame_t[-1] if ra.frame_t else 0
    stats[ST_LATE] = ra.late


class Receiver:
    """Nhan trong TIEN TRINH CON rieng (python -m mmwcap.udp_rx), thong ke qua file memmap.

    Khong dung multiprocessing: spawn nap lai __main__ (pytest / CLI), fork khong an toan khi co luong camera.
    """

    def __init__(self, host_ip, port, bin_path, npz_path, frame_bytes, swap_iq=False):
        self.args = [host_ip, str(port), bin_path, npz_path, str(frame_bytes), str(int(swap_iq))]
        fd, self.stats_path = tempfile.mkstemp(prefix='mmwcap_rx_', suffix='.stats')
        os.close(fd)
        self.stats_arr = np.memmap(self.stats_path, np.int64, 'w+', shape=(N_STATS,))
        self.proc = None

    def start(self, timeout=10.0) -> int:
        """Tra ve SO_RCVBUF thuc (byte); kernel co the cat theo net.core.rmem_max."""
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # thu muc chua goi mmwcap
        self.proc = subprocess.Popen([sys.executable, '-m', 'mmwcap.udp_rx', *self.args, self.stats_path],
                                     cwd=root)
        t_end = time.monotonic() + timeout
        while self.stats_arr[ST_READY] == 0:
            if time.monotonic() > t_end or self.proc.poll() is not None:
                self.proc.kill()
                raise RuntimeError('khong mo duoc cong nhan UDP (cong dang dung? IP sai?)')
            time.sleep(0.02)
        return int(self.stats_arr[ST_READY])

    def stop(self, timeout=20.0):
        if self.proc is None:
            return
        self.proc.send_signal(signal.SIGTERM)
        try:
            self.proc.wait(timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            raise RuntimeError('tien trinh nhan UDP khong dung kip')
        if self.stats_arr[ST_DONE] != 1:
            raise RuntimeError(f'tien trinh nhan UDP thoat loi (ma {self.proc.returncode})')
        self.stats_arr._mmap.close()
        os.unlink(self.stats_path)

    def stats(self) -> dict:
        s = [int(v) for v in self.stats_arr]
        return dict(packets=s[ST_PKT], bytes=s[ST_BYTES], lost_packets=s[ST_LOST_PKT],
                    lost_bytes=s[ST_LOST_BYTES], frames=s[ST_FRAMES], t_last_frame_ns=s[ST_T_LAST],
                    late_packets=s[ST_LATE])


def _main(argv):
    host, port, bin_path, npz_path, fb, swap_iq, stats_path = argv
    stats = np.memmap(stats_path, np.int64, 'r+', shape=(N_STATS,))
    flag = {'stop': False}
    signal.signal(signal.SIGTERM, lambda *_: flag.update(stop=True))
    signal.signal(signal.SIGINT, signal.SIG_IGN)      # Ctrl+C o giao dien -> cha dung con bang SIGTERM
    receive(host, int(port), bin_path, npz_path, int(fb), lambda: flag['stop'], stats, swap_iq=bool(int(swap_iq)))


if __name__ == '__main__':
    _main(sys.argv[1:])
