#!/usr/bin/env bash
# Cai dat mot lan tren Arch Linux / CachyOS / Manjaro cho AWR1843BOOST + DCA1000EVM.
#   scripts/setup_arch.sh <card_mang_noi_DCA1000>      vd: scripts/setup_arch.sh enp5s0
# Lam: goi pacman, nhom uucp (cong noi tiep), rmem_max 64 MB (ben vung), cau hinh NetworkManager 'dca1000'
# (IP tinh 192.168.33.30/24), mo ufw/firewalld cho UDP tu DCA1000 neu dang bat, tao .venv + cai goi.
# Chay lai nhieu lan khong sao (bo qua buoc da xong).
set -euo pipefail

IFACE="${1:-}"
HOST_IP=192.168.33.30
FPGA_IP=192.168.33.180
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if [[ -z "$IFACE" ]]; then
    echo "Dung: $0 <card_mang_noi_DCA1000>"
    echo "Cac card mang hien co:"; ip -br link | grep -v '^lo'
    exit 1
fi
ip link show "$IFACE" >/dev/null || { echo "Khong thay card mang $IFACE"; exit 1; }

echo "== 1. Goi he thong (pacman)"
sudo pacman -S --needed --noconfirm python git v4l-utils

echo "== 2. Quyen cong noi tiep: nhom uucp"
if id -nG "$USER" | grep -qw uucp; then
    echo "   $USER da o nhom uucp"
else
    sudo usermod -aG uucp "$USER"
    echo "   DA THEM $USER vao nhom uucp -> dang xuat roi dang nhap lai"
fi

echo "== 3. Bo dem nhan UDP 64 MB (ben vung qua khoi dong lai)"
echo 'net.core.rmem_max = 67108864' | sudo tee /etc/sysctl.d/90-mmwcap.conf >/dev/null
sudo sysctl -q -p /etc/sysctl.d/90-mmwcap.conf
sysctl net.core.rmem_max

echo "== 4. Mang DCA1000: $IFACE = $HOST_IP/24"
if command -v nmcli >/dev/null && systemctl is-active -q NetworkManager; then
    if nmcli -t -f NAME con show | grep -qx dca1000; then
        sudo nmcli con mod dca1000 connection.interface-name "$IFACE"
        echo "   cau hinh 'dca1000' da co (cap nhat card mang)"
    else
        sudo nmcli con add type ethernet ifname "$IFACE" con-name dca1000 autoconnect no \
            ipv4.method manual ipv4.addresses "$HOST_IP/24" ipv4.never-default yes ipv6.method disabled
    fi
    echo "   bat truoc moi buoi thu: sudo nmcli con up dca1000"
else
    echo "   Khong co NetworkManager: tu dat IP, vd  sudo ip addr add $HOST_IP/24 dev $IFACE && sudo ip link set $IFACE up"
fi

echo "== 5. Tuong lua"
if command -v ufw >/dev/null && sudo ufw status | grep -q 'Status: active'; then
    sudo ufw allow in on "$IFACE" proto udp from "$FPGA_IP"
elif command -v firewall-cmd >/dev/null && systemctl is-active -q firewalld; then
    sudo firewall-cmd --permanent --zone=trusted --add-source="$FPGA_IP"
    sudo firewall-cmd --reload
else
    echo "   khong thay ufw / firewalld dang bat: bo qua"
fi

echo "== 6. Moi truong Python: $REPO/.venv"
cd "$REPO"
[[ -d .venv ]] || python -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -e '.[test]'
.venv/bin/python -m pytest -q

echo
echo "Xong. Tiep theo:"
echo "  1. Nap firmware demo SDK 3.06 bang UniFlash (README, muc 'Nap firmware')."
echo "  2. sudo nmcli con up dca1000"
echo "  3. .venv/bin/mmwcap serve --out ~/mmwave_data     -> mo http://127.0.0.1:8000"
