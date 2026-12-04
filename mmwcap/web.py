"""May chu HTTP (stdlib) cho giao dien thu: chi nghe 127.0.0.1.

GET  /             trang dieu khien (static/index.html)
GET  /video        luong MJPEG xem truoc camera
GET  /api/status   trang thai (JSON)
GET  /api/cfgs     danh sach configs/capture/*.cfg
POST /api/load     {"cfg": ten}                      -> nap cau hinh radar + DCA1000
POST /api/start    {"session", "trial", "scenario", "notes", "n_frames"}   (n_frames 0 = den khi Stop)
POST /api/stop
GET  /cfg                      trang tao / sua cau hinh (static/cfg.html)
GET  /api/cfg/params?name=     tham so chirp + noi dung file
POST /api/cfg/preview  {"params": {...}, "base": ten} hoac {"text": ...} -> noi dung, gia tri dan xuat, loi, canh bao
POST /api/cfg/save     {"name", "text", "origin"}  -> luu configs/capture/<name> (khong ghi de)
"""
from __future__ import annotations

import json
import os
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import cfggen

STATIC = os.path.join(os.path.dirname(__file__), 'static')


def make_handler(sess):
    class H(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):      # tat log moi request
            pass

        def _json(self, obj, code=200):
            b = json.dumps(obj, ensure_ascii=False, default=str).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def _page(self, name):
            with open(os.path.join(STATIC, name), 'rb') as f:
                b = f.read()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            u = urlparse(self.path)
            if u.path in ('/', '/index.html'):
                self._page('index.html')
            elif u.path in ('/cfg', '/cfg.html'):
                self._page('cfg.html')
            elif u.path == '/api/cfg/params':
                name = parse_qs(u.query).get('name', [''])[0]
                if name not in sess.list_cfgs():
                    return self._json(dict(ok=False, error=f'khong co {name}'), 404)
                path = os.path.join(cfggen.CFG_DIR, name)
                with open(path) as f:
                    text = f.read()
                self._json(dict(ok=True, params=cfggen.dataclasses.asdict(cfggen.params_from_cfg(path)), text=text,
                                **cfggen.analyze(text)))
            elif self.path == '/api/status':
                self._json(sess.status())
            elif self.path == '/api/cfgs':
                self._json(sess.list_cfgs())
            elif self.path == '/video':
                self._mjpeg()
            else:
                self.send_error(404)

        def _mjpeg(self):
            if sess.camera is None:
                return self.send_error(404, 'khong co camera')
            self.send_response(200)
            self.send_header('Content-Type', 'multipart/x-mixed-replace; boundary=frame')
            self.send_header('Cache-Control', 'no-cache')
            self.end_headers()
            last = -1
            try:
                while True:
                    i, jpg = sess.camera.latest_jpeg()
                    if jpg is None or i == last:
                        time.sleep(0.01)
                        continue
                    last = i
                    self.wfile.write(b'--frame\r\nContent-Type: image/jpeg\r\nContent-Length: '
                                     + str(len(jpg)).encode() + b'\r\n\r\n' + jpg + b'\r\n')
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_POST(self):
            n = int(self.headers.get('Content-Length', 0) or 0)
            try:
                body = json.loads(self.rfile.read(n) or b'{}')
                if self.path == '/api/load':
                    out = sess.load_cfg(body['cfg'])
                elif self.path == '/api/start':
                    out = dict(trial_dir=sess.start(body['session'], body['trial'], body.get('scenario', ''),
                                                    body.get('notes', ''), int(body.get('n_frames') or 0)))
                elif self.path == '/api/cfg/preview':
                    if body.get('text'):
                        text = body['text']
                    else:
                        base = body.get('base') or os.path.basename(cfggen.TEMPLATE)
                        if base not in sess.list_cfgs():
                            raise ValueError(f'khong co cau hinh goc {base}')
                        text = cfggen.build_cfg(cfggen.ChirpParams.from_dict(body.get('params', {})),
                                                os.path.join(cfggen.CFG_DIR, base))
                    out = dict(text=text, **cfggen.analyze(text))
                elif self.path == '/api/cfg/save':
                    if sess.state in ('recording', 'stopping'):
                        raise RuntimeError('dang thu, khong luu cau hinh')
                    out = dict(name=cfggen.save_cfg(body['name'], body['text'], body.get('origin', '')))
                    sess.log(f'luu cau hinh moi {out["name"]}')
                elif self.path == '/api/stop':
                    out = sess.stop()
                else:
                    return self.send_error(404)
                self._json(dict(ok=True, result=out))
            except Exception as e:
                sess.log(f'LOI {self.path}: {e}')
                traceback.print_exc()
                self._json(dict(ok=False, error=str(e)), 400)

    return H


def serve(sess, port=8000, host='127.0.0.1'):
    srv = ThreadingHTTPServer((host, port), make_handler(sess))
    srv.daemon_threads = True
    print(f'Giao dien thu: http://{host}:{port}  (Ctrl+C de thoat)')
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        sess.close()
        if sess.camera is not None:
            sess.camera.close()
