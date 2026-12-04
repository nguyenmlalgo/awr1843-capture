"""Lenh cau hinh DCA1000EVM qua UDP (cong lenh 4096), theo giao thuc cua DCA1000EVM CLI cua TI.

Goi lenh:   0xA55A | ma lenh u16 | do dai u16 | du lieu | 0xEEAA   (little-endian)
Phan hoi:   0xA55A | ma lenh u16 | trang thai u16 (0 = thanh cong) | 0xEEAA
Mac dinh mang cua DCA1000: FPGA 192.168.33.180, PC 192.168.33.30 (dat IP tinh cho card mang).
"""
from __future__ import annotations

import socket
import struct
from .udp_rx import bind_or_explain

HEADER, FOOTER = 0xA55A, 0xEEAA
CMD = dict(RESET_FPGA=0x01, RESET_AR_DEV=0x02, CONFIG_FPGA_GEN=0x03, CONFIG_EEPROM=0x04,
           RECORD_START=0x05, RECORD_STOP=0x06, SYSTEM_CONNECT=0x09, SYSTEM_ERROR=0x0A,
           CONFIG_PACKET_DATA=0x0B, READ_FPGA_VERSION=0x0E)

# CONFIG_FPGA_GEN: logging raw(1), LVDS 2 lan (2, xWR1843), transfer capture(1), capture qua ethernet(2),
# dinh dang 16 bit(3), timeout ghi (s)
FPGA_RAW_2LANE_16BIT = bytes([1, 2, 1, 2, 3, 30])
# CONFIG_PACKET_DATA: kich thuoc goi 1472 byte, tre giua goi 3125 (gia tri mac dinh cua CLI; CHUA KIEM tren phan cung)
PACKET_1472 = struct.pack('<HHH', 1472, 3125, 0)


def build(cmd: str, data: bytes = b'') -> bytes:
    return struct.pack('<HHH', HEADER, CMD[cmd], len(data)) + data + struct.pack('<H', FOOTER)


def parse_reply(pkt: bytes) -> tuple[int, int]:
    """-> (ma lenh, trang thai). Sai khung -> ValueError."""
    if len(pkt) < 8:
        raise ValueError(f'phan hoi ngan: {pkt.hex()}')
    h, code, status, f = struct.unpack('<HHHH', pkt[:8])
    if h != HEADER or f != FOOTER:
        raise ValueError(f'phan hoi sai khung: {pkt.hex()}')
    return code, status


class Dca1000:
    def __init__(self, fpga_ip='192.168.33.180', host_ip='192.168.33.30', cmd_port=4096, timeout=2.0):
        self.addr = (fpga_ip, cmd_port)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        bind_or_explain(self.sock, host_ip, cmd_port)
        self.sock.settimeout(timeout)
        self.async_status: list[int] = []        # ban tin 0x0A da gap (trang thai u16)

    def send(self, cmd: str, data: bytes = b'') -> int:
        """Gui lenh, tra ve trang thai (u16). Lenh READ_FPGA_VERSION tra ve so phien ban o truong nay.

        DCA1000 tu gui ban tin trang thai 0x0A (khong dong bo) tren cung cong, vd khoang 2 s sau khi LVDS
        het du lieu (radar tu dung theo numFrames, thu 2026-12-04 trial_13) -> ghi vao `async_status`, doc tiep.
        """
        self.sock.sendto(build(cmd, data), self.addr)
        while True:
            pkt, _ = self.sock.recvfrom(64)
            code, status = parse_reply(pkt)
            if code == CMD['SYSTEM_ERROR'] and cmd != 'SYSTEM_ERROR':
                self.async_status.append(status)
                continue
            if code != CMD[cmd]:
                raise RuntimeError(f'DCA1000 tra loi lenh {code:#x}, cho {CMD[cmd]:#x}')
            return status

    def _ok(self, cmd, data=b''):
        st = self.send(cmd, data)
        if st != 0:
            raise RuntimeError(f'DCA1000 {cmd}: trang thai {st}')

    def configure(self) -> str:
        """Ket noi + cau hinh FPGA + goi. Tra ve truong phien ban FPGA (u16, dang hex)."""
        self._ok('SYSTEM_CONNECT')
        v = self.send('READ_FPGA_VERSION')
        self._ok('CONFIG_FPGA_GEN', FPGA_RAW_2LANE_16BIT)
        self._ok('CONFIG_PACKET_DATA', PACKET_1472)
        return f'{v:#06x}'

    def start(self):
        self._ok('RECORD_START')

    def stop(self):
        self._ok('RECORD_STOP')

    def close(self):
        self.sock.close()
