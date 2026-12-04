"""Radar + DCA1000 gia lap (chi de chay thu giao dien / test, KHONG phai du lieu do).

FakeRadarSerial: tra 'Done' cho moi lenh CLI; sensorStart / sensorStop bat / tat phat du lieu.
FakeDca: configure / start / stop; khi dang ghi va radar dang chay thi phat goi UDP raw mode toi cong du lieu,
  moi khung `frame_bytes` byte moi `period_s` giay, lay noi dung tu file .bin co san (phat lai) hoac byte gia.
  `drop` = xac suat bo moi goi (thu duong mat goi).
"""
from __future__ import annotations

import collections
import socket
import threading
import time

import numpy as np

from .udp_rx import make_packet, swap_iq_bytes

PAYLOAD = 1456


class FakeDca:
    def __init__(self, frame_bytes, period_s=0.04, src_bin=None, drop=0.0, host='127.0.0.1', port=4098, seed=0,
                 swap_iq=False):
        self.fb, self.period, self.drop = int(frame_bytes), period_s, drop
        self.swap_iq = swap_iq                 # nhu firmware sampleSwap 1: gui [Q I] thay vi [I Q]
        self.num_frames = 0
        self.addr = (host, port)
        self.src = np.memmap(src_bin, dtype=np.uint8, mode='r') if src_bin else None
        self.rng = np.random.default_rng(seed)
        self.recording = self.sensor_on = False
        self._th = None
        self.sent_bytes = 0

    def configure(self):
        return 'fake'

    def start(self):
        self.recording = True
        self.seq, self.sent_bytes = 1, 0

    def stop(self):
        self.recording = False
        self.set_sensor(False)

    def close(self):
        self.stop()

    def set_sensor(self, on: bool):
        self.sensor_on = on
        if on and self.recording and (self._th is None or not self._th.is_alive()):
            self._th = threading.Thread(target=self._stream, daemon=True)
            self._th.start()
        if not on and self._th is not None:
            self._th.join(2.0)

    def _frame(self, k):
        if self.src is None:
            return (np.arange(self.fb, dtype=np.uint32) * 7 + k).astype(np.uint8).tobytes()
        n = self.src.size // self.fb
        return bytes(self.src[(k % n) * self.fb:((k % n) + 1) * self.fb])

    def _stream(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        t0, k = time.monotonic(), 0
        while self.recording and self.sensor_on and (self.num_frames == 0 or k < self.num_frames):
            data = self._frame(k)
            if self.swap_iq:
                data = swap_iq_bytes(data, 0)
            n_pkt = -(-len(data) // PAYLOAD)
            for i in range(n_pkt):                      # rai goi trong ~half chu ky
                chunk = data[i * PAYLOAD:(i + 1) * PAYLOAD]
                if self.drop == 0 or self.rng.random() >= self.drop:
                    s.sendto(make_packet(self.seq, self.sent_bytes, chunk), self.addr)
                self.seq += 1
                self.sent_bytes += len(chunk)
                if i % 32 == 31:
                    time.sleep(self.period * 0.5 * 32 / n_pkt)
            k += 1
            time.sleep(max(0.0, t0 + k * self.period - time.monotonic()))
        s.close()


class FakeRadarSerial:
    def __init__(self, dca: FakeDca):
        self.dca = dca
        self.out = collections.deque()
        self.inbuf = ''

    def write(self, data: bytes):
        # send_line gui tung ky tu -> gom den '\n' roi moi xu ly lenh
        self.inbuf += data.decode()
        *lines, self.inbuf = self.inbuf.split('\n')
        for line in lines:
            line = line.strip()
            cmd = line.split()[0] if line.split() else ''
            if cmd == 'frameCfg':                 # numFrames: firmware gia tu dung sau n khung (0 = mai mai)
                self.dca.num_frames = int(float(line.split()[4]))
            if cmd == 'adcbufCfg':                # firmware gia: sampleSwap 1 -> gui I/Q dao
                self.dca.swap_iq = line.split()[3] == '1'
            if cmd == 'sensorStart':
                self.dca.set_sensor(True)
            elif cmd == 'sensorStop':
                self.dca.set_sensor(False)
            self.out.append(f'{line}\r\nDone\r\nmmwDemo:/>'.encode())

    def read(self, timeout: float) -> bytes:
        if self.out:
            return self.out.popleft()
        time.sleep(min(timeout, 0.01))
        return b''

    def close(self):
        pass
