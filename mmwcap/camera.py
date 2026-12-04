"""Webcam v4l2 (OpenCV): luon chay de xem truoc; khi thu thi ghi video + timestamp tung khung.

Timestamp = time.time_ns() ngay sau grab() (dong ho CLOCK_REALTIME, cung dong ho voi goi UDP cua radar).
Tre co dinh giua luc phoi sang va luc grab xong phai uoc luong rieng (vd so cu ly radar voi vi tri suy tu camera khi nguoi di xuyen tam).
"""
from __future__ import annotations

import threading
import time

import cv2


class Camera:
    def __init__(self, device=0, width=1280, height=720, fps=30, preview_every=2, jpeg_quality=70):
        self.device, self.size, self.fps = device, (width, height), fps
        self.preview_every, self.jpeg_q = preview_every, jpeg_quality
        self.cap = None
        self._lock = threading.Lock()
        self._jpeg = None
        self._jpeg_id = 0
        self._writer = None
        self._ts = None
        self.n_rec = 0
        self.t_frames = []               # 2 s gan nhat, de tinh fps thuc
        self._run = False
        self.error = ''

    def open(self):
        dev = int(self.device) if str(self.device).isdigit() else self.device
        self.cap = cv2.VideoCapture(dev, cv2.CAP_V4L2)
        if not self.cap.isOpened():
            raise RuntimeError(f'khong mo duoc camera {self.device}')
        self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG'))
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.size[0])
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.size[1])
        self.cap.set(cv2.CAP_PROP_FPS, self.fps)
        self.size = (int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT)))
        self._run = True
        self._th = threading.Thread(target=self._loop, daemon=True)
        self._th.start()

    def _loop(self):
        i = 0
        while self._run:
            if not self.cap.grab():
                self.error = 'grab() that bai'
                time.sleep(0.05)
                continue
            t_ns = time.time_ns()
            ok, frame = self.cap.retrieve()
            if not ok:
                continue
            with self._lock:
                self.t_frames = [t for t in self.t_frames if t > t_ns - 2_000_000_000] + [t_ns]
                if self._writer is not None:
                    self._writer.write(frame)
                    self._ts.write(f'{self.n_rec},{t_ns}\n')
                    self.n_rec += 1
            i += 1
            if i % self.preview_every == 0:
                ok, buf = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_q])
                if ok:
                    with self._lock:
                        self._jpeg, self._jpeg_id = buf.tobytes(), self._jpeg_id + 1

    def latest_jpeg(self):
        with self._lock:
            return self._jpeg_id, self._jpeg

    def fps_now(self) -> float:
        with self._lock:
            t = self.t_frames
            return (len(t) - 1) / ((t[-1] - t[0]) * 1e-9) if len(t) > 2 else 0.0

    def start_recording(self, video_path: str, ts_path: str):
        w = cv2.VideoWriter(video_path, cv2.VideoWriter_fourcc(*'mp4v'), self.fps, self.size)
        if not w.isOpened():
            raise RuntimeError(f'khong mo duoc VideoWriter {video_path}')
        ts = open(ts_path, 'w')
        ts.write('frame_idx,t_unix_ns\n')
        with self._lock:
            self.n_rec = 0
            self._writer, self._ts = w, ts

    def stop_recording(self) -> int:
        with self._lock:
            w, ts, n = self._writer, self._ts, self.n_rec
            self._writer = self._ts = None
        if w is not None:
            w.release()
            ts.close()
        return n

    def close(self):
        self._run = False
        if self.cap is not None:
            self._th.join(2.0)
            self.cap.release()
