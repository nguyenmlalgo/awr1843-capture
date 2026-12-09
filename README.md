# awr1843-capture (`mmwcap`)

Thu dữ liệu ADC thô của radar **TI AWR1843BOOST + DCA1000EVM** (kèm webcam USB) trên **Linux**, qua giao diện web, **không cần mmWave Studio / Windows**.

- Radar chạy firmware **demo mmWave SDK 3.06** (cấu hình qua UART CLI).
- DCA1000 được điều khiển bằng UDP (giao thức của `DCA1000EVM_CLI`, viết lại bằng Python).
- File ADC ghi ra **cùng định dạng với file raw của mmWave Studio**, nên các script xử lý cũ đọc được.
- Radar và camera dùng chung đồng hồ hệ thống (`CLOCK_REALTIME`), lưu thời điểm từng khung radar và từng khung ảnh.
- Chỉ cần `numpy` và `opencv-python-headless`; cổng nối tiếp dùng `termios` của thư viện chuẩn (không cần pyserial).

> English summary: see [the end of this file](#english-summary).

## Đã thử trên

| | |
|---|---|
| Hệ điều hành | CachyOS (Arch Linux), kernel 7.x, NetworkManager, ufw |
| Python | 3.14 (yêu cầu ≥ 3.10) |
| Radar | AWR1843BOOST, firmware `xwr18xx_mmw_demo.bin` của mmWave SDK 03.06.02.00, nạp bằng UniFlash 9.7.2 |
| DCA1000EVM | phiên bản FPGA đọc được `0x0482`, nối Ethernet trực tiếp vào máy |
| Camera | webcam USB UVC (Logitech C615), 1280×720 @ 30 fps |

Kết quả các lần thu thử (cấu hình mặc định, 25 khung/s, 19.7 MB/s): lần dài nhất 104 s; các lần thu đều **mất 0 gói UDP**; chu kỳ khung đo được 40.001 ms; camera 30.0 fps.
**Chưa thử:** thu liên tục > 2 phút; radar khác AWR1843BOOST; firmware khác SDK 3.06.

## 1. Phần cứng cần có

- AWR1843BOOST + DCA1000EVM, nối với nhau bằng cáp 60 chân, cấp nguồn 5 V cho cả hai board theo *DCA1000EVM Quick Start Guide* của TI.
- Cáp micro-USB từ **AWR1843BOOST** (cổng XDS110) vào máy: dùng cho UART CLI.
- Cáp Ethernet từ DCA1000 vào **một card mạng riêng** của máy (không qua switch có DHCP). **Dùng cổng Ethernet trên bo mạch (PCIe), không dùng bộ chuyển USB–Ethernet / dock:** trên máy thử, bộ chuyển USB (`cdc_ncm`) làm mất 86 gói trong 40 s, còn cổng PCIe mất 0 gói ở cả 11 lần thu.
  Cổng USB của DCA1000 không bắt buộc.
- Webcam USB (tuỳ chọn).

## 2. Cài đặt (Arch Linux / CachyOS / Manjaro)

```bash
git clone git@github.com:nguyenmlalgo/awr1843-capture.git
cd awr1843-capture
ip -br link                       # tìm tên card mạng nối DCA1000, vd enp5s0
scripts/setup_arch.sh enp5s0
```

Script `scripts/setup_arch.sh` làm các việc sau, chạy lại nhiều lần không sao:

1. `pacman -S python git v4l-utils`.
2. Thêm người dùng vào nhóm **`uucp`** để mở được `/dev/ttyACM*` (Ubuntu / Debian dùng `dialout`). **Sau bước này phải đăng xuất rồi đăng nhập lại.**
3. Đặt `net.core.rmem_max = 64 MB` trong `/etc/sysctl.d/90-mmwcap.conf`. Mặc định của Arch là 4 MB, không đủ cho luồng 19.7 MB/s.
4. Tạo cấu hình NetworkManager **`dca1000`**: IP tĩnh `192.168.33.30/24`, không làm gateway mặc định, tắt IPv6, `autoconnect no`.
5. Mở tường lửa (ufw hoặc firewalld, nếu đang bật) cho UDP đến từ `192.168.33.180`. **Không mở thì lệnh cấu hình DCA1000 hết giờ.**
6. Tạo `.venv`, cài gói (`pip install -e '.[test]'`) rồi chạy test (không cần phần cứng).

Cài tay, không dùng script:

```bash
sudo pacman -S --needed python git
sudo usermod -aG uucp $USER
echo 'net.core.rmem_max = 67108864' | sudo tee /etc/sysctl.d/90-mmwcap.conf && sudo sysctl --system
sudo nmcli con add type ethernet ifname enp5s0 con-name dca1000 autoconnect no \
     ipv4.method manual ipv4.addresses 192.168.33.30/24 ipv4.never-default yes ipv6.method disabled
sudo ufw allow in on enp5s0 proto udp from 192.168.33.180
python -m venv .venv && .venv/bin/pip install -e '.[test]' && .venv/bin/pytest -q
```

## 3. Nạp firmware cho radar (một lần)

Firmware TI **không có trong repo** (giấy phép của TI). Cần:

- **mmWave SDK 03.06.02.00** từ ti.com (có bản cài cho Linux). File cần dùng:
  `mmwave_sdk_03_06_02_00-LTS/packages/ti/demo/xwr18xx/mmw/xwr18xx_mmw_demo.bin`
- **UniFlash** cho Linux từ ti.com (đã thử bản 9.7.2: `chmod +x uniflash_sl.*.run && ./uniflash_sl.*.run`).

Các bước:

1. Tắt nguồn board. Đặt jumper **SOP0 + SOP2** (chế độ nạp). Bật nguồn.
2. Mở UniFlash → chọn `AWR1843BOOST` → cổng nối tiếp **CLI** (thường `/dev/ttyACM0`; xem `ls -l /dev/serial/by-id/` → giao diện `...XDS110...-if00`).
3. Chọn file `xwr18xx_mmw_demo.bin` làm *Meta Image 1* → **Load Image**.
4. Tắt nguồn, **chỉ để SOP0** (chế độ chạy), bật nguồn.
5. Kiểm: `.venv/bin/mmwcap check-cfg configs/awr1843_3tx_128x128_25fps.cfg` (chỉ kiểm file), rồi chạy giao diện ở mục 4 và bấm **Nạp**: log phải hiện từng lệnh `Done`.

## 4. Thu dữ liệu

Trước mỗi buổi thu (sau khi cắm cáp mạng):

```bash
sudo nmcli con up dca1000
.venv/bin/mmwcap serve --out ~/mmwave_data          # hoặc: .venv/bin/python -m mmwcap serve ...
```

Mở **http://127.0.0.1:8000**:

1. Chọn file `.cfg` → **Nạp**. Radar nhận toàn bộ cấu hình (khoảng 2 s); DCA1000 được cấu hình.
2. Điền **Session**, **Trial**, kịch bản, ghi chú và **Số khung**:
   - 0: thu đến khi bấm Stop;
   - N > 0: firmware tự dừng sau đúng N khung và giao diện tự lưu.
     Khung cuối cùng đến muộn khoảng 2 s (DCA1000 chỉ đẩy phần đuôi ra sau khi hết thời gian chờ LVDS), nên lần thu kết thúc sau khoảng N·T + 2 s; thời điểm đến của khung cuối không dùng làm mốc thời gian.
3. **Start** / **Stop**. Sau khi dừng, giao diện báo số khung, gói mất, thời lượng camera và các cờ cảnh báo.

Tuỳ chọn hay dùng của `serve`:

| tuỳ chọn | mặc định | ý nghĩa |
|---|---|---|
| `--out` | `~/mmwave_data` | thư mục gốc dữ liệu |
| `--uart` | `auto` | cổng CLI; `auto` tìm `/dev/serial/by-id/*XDS110*-if00` (số `ttyACMn` đổi sau khi rút nguồn) |
| `--camera` | `0` | số `/dev/videoN`, đường dẫn, hoặc `none` |
| `--width --height --fps` | 1280 720 30 | độ phân giải camera |
| `--host-ip` / `--fpga-ip` | 192.168.33.30 / .180 | IP máy / DCA1000 |
| `--cfg-dir` | `configs/` | thư mục chứa các `.cfg` |
| `--ref` | `configs/awr1843_3tx_128x128_25fps.cfg` | cấu hình tham chiếu để so chirp |
| `--port` | 8000 | cổng web (chỉ nghe trên 127.0.0.1; từ máy khác dùng đường hầm SSH, xem bên dưới) |

### Điều khiển từ máy khác (qua SSH)

Radar, DCA1000 và camera cắm vào **máy thu**. Có thể ngồi ở một máy khác, SSH vào máy thu và mở giao diện bằng trình duyệt của máy mình.

Giao diện **chỉ nghe ở `127.0.0.1` của máy thu** và không có đăng nhập, nên không mở thẳng ra mạng được. Gõ `http://127.0.0.1:8000` trên máy khác là trỏ vào chính máy khác đó. Cách làm là mở một **đường hầm SSH**: cổng 8000 của máy khác được nối, qua SSH và có mã hoá, tới cổng 8000 của máy thu.

**Trên máy thu (một lần):** bật SSH server.
```bash
sudo pacman -S --needed openssh tmux
sudo systemctl enable --now sshd
```

**Trên máy khác, mỗi lần:**

1. Mở SSH kèm đường hầm. `<máy-thu>` là tên trong `~/.ssh/config`, hoặc `user@IP` (IP LAN, ZeroTier, Tailscale…):
   ```bash
   ssh -q -L 8000:127.0.0.1:8000 <máy-thu>
   ```
2. Trong cửa sổ SSH đó, chạy giao diện **trong `tmux`**, để rớt kết nối thì việc thu không dừng:
   ```bash
   tmux new -s thu                      # lần sau vào lại: tmux a -t thu
   cd ~/awr1843-capture        # thư mục đã clone ở mục 2
   sudo nmcli con up dca1000
   .venv/bin/mmwcap serve --out ~/mmwave_data
   ```
   Rời tmux mà giao diện vẫn chạy: `Ctrl+B` rồi `D`.
3. Mở trình duyệt của máy khác tại **http://127.0.0.1:8000**.

Ghi chú:

- `-q` tắt các dòng `channel N: open failed: connect failed: Connection refused`. Các dòng này xuất hiện khi trình duyệt thử kết nối lúc giao diện trên máy thu chưa chạy (hoặc đã tắt). Chạy `mmwcap serve` lên là hết.
- Cổng 8000 trên máy khác đã bận thì đổi số bên trái, ví dụ `-L 8800:127.0.0.1:8000` rồi mở `http://127.0.0.1:8800`.
- Chỉ cần đường hầm, không cần shell: `ssh -fNq -L 8000:127.0.0.1:8000 <máy-thu>` chạy nền; tắt bằng `pkill -f "8000:127.0.0.1:8000"`.
- Muốn gọn, thêm một mục riêng vào `~/.ssh/config` của máy khác rồi chỉ cần gõ `ssh may-thu-ui`. Nên đặt tên riêng thay vì gắn `LocalForward` vào mục SSH thường dùng: khi mở cửa sổ thứ hai, SSH sẽ báo cổng 8000 đã bận.
  ```
  Host may-thu-ui
      HostName <IP hoặc tên máy thu>
      User <tên đăng nhập>
      LocalForward 8000 127.0.0.1:8000
      LogLevel ERROR
  ```
- **Chỉ chạy một `mmwcap serve` trên máy thu.** Bản thứ hai sẽ tranh cổng UDP 4096 với DCA1000. Nếu giao diện đang chạy sẵn trong tmux, chỉ cần mở đường hầm là dùng được.
- Đường hầm chỉ sống khi phiên SSH còn mở. Còn việc thu chạy trên máy thu, không phụ thuộc vào đường hầm.
- Khung xem trước camera truyền qua SSH: mạng chậm thì hình giật, nhưng video vẫn được ghi đầy đủ trên máy thu.
- Không sửa mã để giao diện nghe trên `0.0.0.0`, và không mở cổng 8000 trên tường lửa: ai vào được mạng cũng sẽ bấm được Start / Stop.

**Chạy thử không cần phần cứng:** `.venv/bin/mmwcap serve --fake --camera none --out /tmp/thu`. Radar và DCA1000 đều là giả lập; dữ liệu ghi ra **không phải dữ liệu đo**.

### Cấu hình radar

Cấu hình mặc định `configs/awr1843_3tx_128x128_25fps.cfg`:

- 3 TX TDM (thứ tự phát TX0 → TX2 → TX1) × 4 RX, cho mảng ảo 12 kênh;
- 128 mẫu complex @ 8 Msps, slope 102.015 MHz/µs, 128 loop, chu kỳ khung 40 ms;
- phân giải cự ly 9.18 cm (tối đa 11.75 m), phân giải vận tốc 0.127 m/s (±8.11 m/s);
- 786 432 byte/khung, 25 khung/s, 19.7 MB/s.

Tạo cấu hình khác ngay trên giao diện:

- **Tải file…**: chọn một `.cfg` trên máy → kiểm tra → lưu vào `configs/`.
- **Tạo / sửa…** (trang `/cfg`): bắt đầu từ một cấu hình có sẵn, sửa tham số chirp. Giá trị tính ra (ΔR, Δv, MB/s, radar cube…) cùng lỗi / cảnh báo cập nhật ngay. Có thể sửa tay toàn bộ file, rồi **Lưu** hoặc **Lưu và nạp**. Không bao giờ ghi đè file đã có.
- Kiểm từ dòng lệnh: `.venv/bin/mmwcap check-cfg <file.cfg>`.

Lỗi chặn lưu:

- thiếu lệnh của demo SDK (`sensorStop`, `flushCfg`, `dfeDataOutputMode 1`, `adcbufCfg`, `lvdsStreamCfg`…). File `.cfg` xuất từ mmWave Studio **không dùng được**;
- `adcbufCfg` khác `-1 0 1 1 1`;
- `lvdsStreamCfg` không bật luồng ADC (`lvdsStreamCfg -1 0 1 0`);
- thời gian lấy mẫu ADC vượt ramp; dải tần ra ngoài 76–81 GHz; chirp dài hơn chu kỳ khung; radar cube vượt L3 1 MB.

Giao diện hiện huy hiệu **KHÁC THAM CHIẾU** khi 5 lệnh chirp khác cấu hình tham chiếu, để tránh trộn dữ liệu khác định dạng trong cùng một bộ.

## 5. Định dạng dữ liệu

Mỗi lần thu là một thư mục `<out>/raw/<session>/trial_<id>/` (trial đã có thì từ chối ghi đè):

| file | nội dung |
|---|---|
| `radar_raw_0.bin` | ADC thô, **định dạng file raw mmWave Studio** (int16 theo lane LVDS, không header) |
| `radar.cfg` | đúng nội dung `.cfg` đã gửi cho radar (kể cả `numFrames`) |
| `radar_frames.npz` | `frame_t_ns` (thời điểm UNIX, ns, lúc nhận xong mỗi khung), `frame_lost_bytes`, `gaps`, tổng gói / byte mất |
| `radar_capture_log.txt` | log UART + DCA1000 |
| `cam1.mp4`, `cam1_timestamps.csv` | video + `frame_idx,t_unix_ns` cho từng ảnh |
| `meta.json` | session, trial, kịch bản, tên + chữ ký cấu hình, khác biệt so với tham chiếu, commit phần mềm, kết quả kiểm, `flags` |

Đọc một khung bằng Python:

```python
from mmwcap.radarcfg import parse_cfg
from mmwcap.dcafile import Recording
cfg = parse_cfg('trial_01/radar.cfg')
rec = Recording('trial_01/radar_raw_0.bin', cfg)
x = rec.frame(0)        # complex64 [n_loop, n_tx(slot), n_rx, n_adc]; slot theo thứ tự phát (0, 2, 1)
```

Kiểm nhanh một lần thu: `.venv/bin/mmwcap inspect <trial_dir>`. Ước lượng đồng hồ khung t_k = t0 + k·T_f từ thời điểm gói đến: `.venv/bin/mmwcap clock --trial <trial_dir>`.

Cờ trong `meta.json`:

- `mat_goi_udp`: có gói UDP bị mất (byte mất được điền 0, vị trí ở `radar_frames.npz`);
- `so_khung_khac_yeu_cau`: số khung nhận khác số khung đã đặt;
- `pho_cu_ly_lat_iq`: phổ cự ly nghiêng về nửa âm, nghi I/Q bị đảo. Trên dữ liệu đúng, `iq_side_db` khoảng +9 … +13 dB.

**Thứ tự I/Q.** Demo SDK 3.06 bắt buộc `adcbufCfg … sampleSwap = 1`, vì khối rangeproc HWA chỉ nhận `COMPLEX16_IMRE`. Đặt 0 thì firmware treo ở `sensorStart`. Hệ quả là luồng LVDS ra `[Q0 Q1 I0 I1]`, đảo so với file mmWave Studio. Bộ ghi đảo lại trước khi ghi file (`iq_swapped_by_recorder: true` trong `meta.json`).

**Đồng bộ radar ↔ camera.** Hai luồng có chung đồng hồ hệ thống (`CLOCK_REALTIME`): radar lấy thời điểm đến của gói UDP cuối mỗi khung (khớp t_k = t0 + k·T_f bằng `mmwcap clock`), camera lấy thời điểm ngay sau `grab()`. Độ trễ còn lại giữa hai mốc đo bằng `mmwcap syncwave` (mục 5a).

### 5a. Kiểm độ trễ camera ↔ radar (`mmwcap syncwave`)

1. Camera đặt cạnh radar, nhìn cùng hướng, ảnh không lật gương. Tránh vật chuyển động khác trong khung hình (quạt, người qua lại).
2. Thu 1000 khung (40 s). Trong lúc thu, cầm một **tấm phẳng** (tấm mạch, bìa cứng) cách radar khoảng 0.3–0.8 m và **quét ngang trái ↔ phải thành từng lượt dứt khoát**, dừng một chút ở mỗi bên. Tay phải lọt vào khung hình camera ở các lượt quét.
3. Chạy:
   ```bash
   .venv/bin/mmwcap syncwave --trial ~/mmwave_data/raw/<session>/trial_<id>
   ```
   Lệnh này lấy vị trí ngang x(t) của vật **thẳng từ ADC** (range FFT → khử tĩnh → Doppler FFT có bù TDM → góc trên mảng ngang 8 phần tử). Phía camera, nó lấy hoành độ u(t) của tâm vùng màu da (tay). Sau đó tính tương quan chéo trên lưới 1 ms trong ±300 ms, cho toàn bài và cho từng đoạn 8 s. Kết quả ghi vào `./sync_wave/<session>_<trial>/sync_wave.json` (và `.png` nếu có `matplotlib`). Lệnh không ghi gì vào thư mục dữ liệu thô.
4. **Tiêu chí đạt**, đặt trước khi đo:
   - đỉnh tương quan toàn bài ≥ 0.6;
   - ≥ 70% số đoạn 8 s có đỉnh ≥ 0.5;
   - độ lệch chuẩn độ trễ giữa các đoạn ≤ 15 ms.

   Không đạt thì kết quả là "chưa xác định", lệnh trả mã thoát 2.
5. Quy ước: `lag_ms > 0` nghĩa là mốc camera **muộn** hơn mốc radar cho cùng một chuyển động. Ảnh camera có mốc s ứng với khung radar có mốc s − lag.

Kết quả trên máy thử (CachyOS, C615 1280×720 @ 30 fps, cùng một buổi, cách nhau 5 phút):

| lần thu | cách làm | lag | đỉnh | đạt |
|---|---|---|---|---|
| 1 | vẫy tay liên tục, quạt trần quay trong khung hình | −15.1 ms | 0.45 | không |
| 2 | quét tấm mạch | −0.6 ms | 0.72 | có |
| 3 | quét tấm mạch | +0.6 ms | 0.94 | có |

Kết luận: với thiết lập này, **mốc camera và mốc khung radar ghép trực tiếp được**, lệch cỡ ±5 ms. Mức đó nhỏ hơn nhiều so với một khung radar (40 ms) hay một ảnh (33 ms). Một chuỗi point cloud đầy đủ (CFAR) viết riêng cho kết luận tương tự: −2.7 / +4.0 ms.

**Chưa kiểm:** độ trễ giữa các buổi khác nhau và khi ánh sáng khác. Webcam tự phơi sáng có thể dịch thời điểm chụp tới nửa thời gian phơi sáng. Nên khoá phơi sáng (`v4l2-ctl -c auto_exposure=1 -c exposure_time_absolute=...`) và đo lại `syncwave` đầu mỗi buổi thu.

## 6. Lỗi thường gặp

| hiện tượng | nguyên nhân / cách sửa |
|---|---|
| `máy không có IP 192.168.33.30` (Errno 99) | card mạng mất IP tĩnh (vừa rút cáp, hoặc cấu hình DHCP khác chiếm card). Chạy `sudo nmcli con up dca1000` |
| `ping 192.168.33.180` không trả lời | bình thường: DCA1000 không trả lời ping. Kiểm bằng `ip neigh` (phải có MAC) |
| cấu hình DCA1000 hết giờ | tường lửa chặn UDP từ 192.168.33.180 (xem mục 2, bước 5) |
| không thấy radar / `ttyACM0` biến mất | sau khi rút nguồn, cổng có thể thành `ttyACM1`: dùng `--uart auto` (mặc định) rồi bấm **Nạp** lại |
| `Permission denied` trên `/dev/ttyACM*` | chưa ở nhóm `uucp`, hoặc chưa đăng xuất sau khi thêm |
| lệnh CLI báo `not recognized` khi gửi bằng terminal khác | CLI của demo mất ký tự nếu gửi liền cả dòng; `mmwcap` gửi từng ký tự cách 1 ms và chờ dấu nhắc |
| log `DCA1000 tra loi lenh 0xa` (bản cũ) | DCA1000 gửi bản tin trạng thái không đồng bộ 0x0A khi hết dữ liệu LVDS; nay được bỏ qua và chỉ ghi vào log |
| treo sau khi Start lần hai | `sensorStart 0` (chạy lại không nạp lại cấu hình) làm firmware treo. `mmwcap` luôn nạp lại đủ cấu hình trước mỗi lần thu. Nếu đã treo: rút nguồn radar, cắm lại |
| cảnh báo bộ đệm nhận < 8 MB, mất gói | `net.core.rmem_max` chưa đặt (mục 2, bước 3) |
| mất gói theo cụm dù `rmem_max` đã đủ | DCA1000 đang cắm qua bộ chuyển USB–Ethernet / dock. Cắm vào cổng Ethernet trên bo mạch rồi `sudo nmcli con mod dca1000 connection.interface-name <cổng>` (hoặc chạy lại `scripts/setup_arch.sh <cổng>`) |

## 7. Cấu trúc mã

```
mmwcap/
  __main__.py     dòng lệnh: serve | check-cfg | inspect | clock
  web.py          máy chủ HTTP (thư viện chuẩn) + API JSON; static/index.html, static/cfg.html
  session.py      điều phối một lần thu: nạp cấu hình, Start / Stop, thư mục trial, meta.json, kiểm sau khi thu
  radar_uart.py   UART CLI của demo SDK (termios), tự tìm cổng XDS110
  dca_ctrl.py     lệnh cấu hình DCA1000 qua UDP (cổng 4096)
  udp_rx.py       tiến trình con nhận dữ liệu (cổng 4098), ghép gói theo số thứ tự, điền 0 khi mất, đảo I/Q
  camera.py       ghi webcam (OpenCV) + thời điểm từng ảnh
  cfgcheck.py     đọc lệnh CLI, chữ ký chirp, so với tham chiếu
  cfggen.py       tạo / kiểm / lưu cấu hình
  radarcfg.py     đọc .cfg → tham số dẫn xuất (ΔR, Δv, số byte mỗi khung…)
  dcafile.py      đọc file raw (memmap) → complex64
  sync.py         đồng hồ khung radar
  syncwave.py     độ trễ camera ↔ radar từ lần thu quét ngang (vị trí ngang từ ADC, tâm vùng da trên camera)
  fake.py         radar + DCA1000 giả lập cho test / chạy thử
configs/          các file .cfg
tests/            test không cần phần cứng (pytest)
scripts/          setup_arch.sh
```

## Giấy phép

MIT (xem `LICENSE`). Firmware, SDK và tài liệu của Texas Instruments thuộc giấy phép của TI và không có trong repo.

---

## English summary

**awr1843-capture** records raw ADC data from a **TI AWR1843BOOST + DCA1000EVM** (plus an optional USB webcam) on **Linux**, through a small web UI. It needs neither mmWave Studio nor Windows.

- **Radar firmware:** stock **mmWave SDK 3.06 demo** (`xwr18xx_mmw_demo.bin`), configured over the UART CLI.
- **DCA1000:** driven over UDP with a Python re-implementation of the `DCA1000EVM_CLI` protocol.
- **Output:** `radar_raw_0.bin` in the **mmWave Studio raw format**, I/Q-corrected.
- **Timing:** per-frame radar timestamps and per-image camera timestamps on the shared system clock.
- **Metadata:** `meta.json` with config signature and quality flags.
- **Dependencies:** `numpy` and `opencv-python-headless`.

**Tested on:** CachyOS (Arch), Python 3.14, SDK 03.06.02.00, DCA1000 FPGA 0x0482. Test captures ran up to 104 s, all with 0 lost UDP packets. Not yet tested: continuous runs longer than 2 min.

**Quick start:**
```bash
scripts/setup_arch.sh <ethernet-iface>   # pacman deps, uucp group, rmem_max 64 MB, NM profile 'dca1000', firewall, venv
sudo nmcli con up dca1000
.venv/bin/mmwcap serve --out ~/mmwave_data   # open http://127.0.0.1:8000 → Load cfg → Start / Stop
.venv/bin/mmwcap serve --fake --camera none --out /tmp/x   # no hardware (simulated data)
```

**Remote control:** the web UI listens on the capture machine's 127.0.0.1 only and has no login. To use it from another computer, open an SSH tunnel and run `serve` inside `tmux` on the capture machine:
```bash
ssh -q -L 8000:127.0.0.1:8000 <capture-host>   # then open http://127.0.0.1:8000 locally
```
Run only one `serve` per capture machine, because a second one competes for UDP port 4096.

**Flashing:** UniFlash, jumpers SOP0+SOP2 to flash and SOP0 only to run. TI binaries are not included.

**Hard-won notes:**
- The demo CLI drops characters unless they are sent one at a time.
- `sensorStart 0` hangs the firmware, so the full config is re-sent before every run.
- `adcbufCfg` sampleSwap must be 1. As a result, LVDS carries Q before I, and the recorder swaps it back.
- The DCA1000 does not answer ping.
- The firewall must allow UDP from 192.168.33.180.
- The `ttyACMn` number changes after a power cycle, so the port is found via `/dev/serial/by-id`.
- Use the motherboard (PCIe) Ethernet port. A USB-Ethernet adapter (`cdc_ncm`) lost packets in bursts.
- Camera-vs-radar lag check: `mmwcap syncwave --trial <dir>` after a 40 s lateral sweep with a flat board. On our setup, two passing runs gave −0.6 / +0.6 ms, so the timestamps can be paired directly (±5 ms). This is not yet verified across sessions or lighting conditions; lock the webcam exposure.

License: MIT.
