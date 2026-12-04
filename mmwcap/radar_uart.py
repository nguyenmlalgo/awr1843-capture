"""UART CLI cua firmware demo mmWave SDK: gui tung dong .cfg, cho 'Done' hoac 'Error'.

Dung termios (stdlib) thay pyserial. Cong CLI cua AWR1843BOOST thuong la /dev/ttyACM0, 115200 baud.
"""
from __future__ import annotations

import glob
import os
import select
import termios
import time

BAUD = {9600: termios.B9600, 115200: termios.B115200, 921600: termios.B921600}


class Serial:
    """Cong noi tiep toi gian (8N1, raw, khong flow control)."""

    def __init__(self, port: str, baud: int = 115200):
        self.fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        if os.isatty(self.fd):
            a = termios.tcgetattr(self.fd)
            a[0] = 0                                                  # iflag
            a[1] = 0                                                  # oflag
            a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL       # cflag
            a[3] = 0                                                  # lflag (raw)
            a[4] = a[5] = BAUD[baud]
            termios.tcsetattr(self.fd, termios.TCSANOW, a)
            termios.tcflush(self.fd, termios.TCIOFLUSH)

    def write(self, data: bytes):
        view = memoryview(data)
        while view:
            _, w, _ = select.select([], [self.fd], [], 1.0)
            if w:
                view = view[os.write(self.fd, view):]

    def read(self, timeout: float) -> bytes:
        r, _, _ = select.select([self.fd], [], [], timeout)
        return os.read(self.fd, 4096) if r else b''

    def close(self):
        os.close(self.fd)


def find_port(port: str = 'auto') -> str:
    """'auto' -> cong CLI (giao dien 00) cua XDS110 tren AWR1843BOOST, tim theo ten co dinh trong /dev/serial/by-id.

    So ttyACMn thay doi khi rut / cam lai nguon (vd ttyACM0 -> ttyACM1) nen khong dung so.
    """
    if port != 'auto':
        return port
    hits = sorted(glob.glob('/dev/serial/by-id/*XDS110*-if00'))
    if not hits:
        raise FileNotFoundError('khong thay radar (XDS110) tren USB: kiem cap micro-USB va nguon board')
    return os.path.realpath(hits[0])


class CliError(RuntimeError):
    pass


PROMPT = 'mmwDemo:/>'


def drain(ser, quiet: float = 0.05, max_s: float = 1.0) -> bytes:
    """Doc het du lieu con dong (den khi im lang `quiet` giay)."""
    buf, t_end = b'', time.monotonic() + max_s
    while time.monotonic() < t_end:
        b = ser.read(quiet)
        if not b:
            break
        buf += b
    return buf


def send_line(ser, line: str, timeout: float = 3.0, char_delay: float = 0.001) -> str:
    """Gui 1 lenh, tra ve phan hoi den 'Done'. 'Error' hoac het gio -> CliError.

    CLI cua demo SDK echo tung ky tu va mat ky tu neu nhan khi dang in dau nhac:
    -> xa het du lieu cu, gui tung ky tu cach `char_delay`, sau 'Done' cho dau nhac roi moi tra ve.
    """
    drain(ser)
    for ch in (line + '\n').encode():
        ser.write(bytes([ch]))
        if char_delay:
            time.sleep(char_delay)
    buf, t_end, t_tail = b'', time.monotonic() + timeout, None
    while time.monotonic() < t_end:
        buf += ser.read(0.05)
        txt = buf.decode(errors='replace')
        end = max(txt.rfind('Done'), txt.rfind('Error'), txt.rfind('not recognized'))
        if end < 0:
            continue
        if t_tail is None:
            t_tail = time.monotonic() + 0.5          # cho dau nhac toi da 0.5 s sau ket qua
        if PROMPT in txt[end:] or time.monotonic() > t_tail:
            if 'Error' in txt or 'not recognized' in txt:
                raise CliError(f'{line!r}: {txt.strip()}')
            return txt
    raise CliError(f'{line!r}: het gio, phan hoi {buf.decode(errors="replace").strip()!r}')


def send_cfg(ser, lines: list[str], log=print, skip=('sensorStart',)) -> None:
    """Gui moi dong tru `skip` (sensorStart gui rieng luc bat dau thu)."""
    for line in lines:
        if line.split()[0] in skip:
            continue
        resp = send_line(ser, line)
        log(f'> {line}  [{resp.strip().splitlines()[-1] if resp.strip() else "Done"}]')


def sensor_start(ser):
    # demo SDK 3.6: chi 'sensorStart' ngay sau khi nap DU cau hinh. 'sensorStart 0' (chay lai khong nap lai)
    # lam treo firmware khi bat LVDS (thu 2026-12-04) -> Session luon nap lai cau hinh truoc moi lan thu.
    return send_line(ser, 'sensorStart', timeout=10)


def sensor_stop(ser):
    return send_line(ser, 'sensorStop')
