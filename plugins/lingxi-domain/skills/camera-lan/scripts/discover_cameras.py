#!/usr/bin/env python3
"""局域网摄像头发现脚本：扫描网段、识别品牌、探测端口"""

import subprocess
import socket
import concurrent.futures
import re
import json
import sys

# 已知摄像头厂商 OUI 前缀
CAMERA_OUIS = {
    "8C:A6:DF": "萤石 EZVIZ",
    "A0:BD:1D": "萤石 EZVIZ",
    "4C:11:BF": "萤石 EZVIZ",
    "60:F8:1D": "萤石 EZVIZ",
    "C0:56:E3": "萤石 EZVIZ",
    "B0:C5:CA": "萤石 EZVIZ",
    "70:C8:E5": "萤石 EZVIZ",
    "8C:89:A5": "萤石 EZVIZ",
    "90:02:A9": "海康威视 Hikvision",
    "C0:6C:AC": "海康威视 Hikvision",
    "3C:EF:8C": "海康威视 Hikvision",
    "E0:50:8B": "海康威视 Hikvision",
    "40:2C:76": "海康威视 Hikvision",
    "BC:46:1B": "海康威视 Hikvision",
    "3C:EF:8C": "大华 Dahua",
    "A0:BD:1D": "大华 Dahua",
    "7C:8B:CA": "TP-Link",
    "B0:95:75": "TP-Link",
    "78:11:DC": "小米 Xiaomi",
    "9C:99:A0": "小米 Xiaomi",
}

# 摄像头常见端口
CAMERA_PORTS = [80, 443, 554, 8080, 8443, 37777, 34567, 8000, 5000, 9000, 3000, 8554, 8899]


def get_local_ip():
    """获取本机局域网 IP"""
    result = subprocess.run(["ifconfig"], capture_output=True, text=True)
    for line in result.stdout.split('\n'):
        if 'broadcast' in line.lower():
            # 找同一段中的 inet
            break
    sections = result.stdout.split('\n\n')
    for section in sections:
        if 'broadcast' in section:
            inet = re.search(r'inet (\d+\.\d+\.\d+\.\d+)', section)
            if inet:
                return inet.group(1)
    return None


def get_subnet(local_ip):
    """从 IP 获取网段前缀"""
    parts = local_ip.split('.')
    return f"{parts[0]}.{parts[1]}.{parts[2]}"


def ping_host(ip, timeout=1):
    """Ping 单个主机"""
    try:
        result = subprocess.run(
            ["ping", "-c", "1", "-W", str(timeout), ip],
            capture_output=True, text=True, timeout=timeout + 2
        )
        if "ttl=" in result.stdout.lower() or "ttl=" in result.stderr.lower():
            return ip
    except (subprocess.TimeoutExpired, Exception):
        pass
    return None


def check_port(ip, port, timeout=0.5):
    """检查 TCP 端口是否开放"""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        result = sock.connect_ex((ip, port))
        sock.close()
        return port if result == 0 else None
    except Exception:
        return None


def lookup_oui(mac_str):
    """通过 MAC 地址 OUI 前缀识别厂商"""
    mac_clean = mac_str.upper().replace(":", "").replace("-", "")[:6]
    for oui, vendor in CAMERA_OUIS.items():
        if mac_clean.startswith(oui.replace(":", "")):
            return vendor
    return None


def get_arp_table():
    """获取 ARP 表"""
    try:
        result = subprocess.run(["arp", "-an"], capture_output=True, text=True, timeout=10)
        arp = {}
        for line in result.stdout.split('\n'):
            m = re.match(r'\?\s+\((\d+\.\d+\.\d+\.\d+)\)\s+at\s+([0-9a-fA-F:]+)', line)
            if m:
                arp[m.group(1)] = m.group(2)
        return arp
    except Exception:
        return {}


def scan(subnet=None):
    """扫描局域网摄像头"""
    local_ip = get_local_ip()
    if not local_ip:
        print("无法获取本机 IP")
        return

    subnet = subnet or get_subnet(local_ip)
    print(f"本机 IP: {local_ip}")
    print(f"扫描网段: {subnet}.0/24")

    # 1. Ping 扫描
    print("\n[1/3] Ping 扫描存活主机...")
    targets = [f"{subnet}.{i}" for i in range(1, 255)]
    alive = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=64) as executor:
        futures = {executor.submit(ping_host, ip): ip for ip in targets}
        for future in concurrent.futures.as_completed(futures):
            result = future.result()
            if result:
                alive.append(result)
    alive.sort(key=lambda x: int(x.split('.')[-1]))
    print(f"  发现 {len(alive)} 个存活主机")

    # 2. ARP 表获取 MAC
    print("\n[2/3] 获取 MAC 地址...")
    arp = get_arp_table()

    # 3. 识别摄像头 + 端口扫描
    print("\n[3/3] 识别摄像头并扫描端口...")
    cameras = []
    for ip in alive:
        mac = arp.get(ip, "")
        vendor = lookup_oui(mac) if mac else None

        if vendor or True:  # 对所有存活主机都扫描端口
            open_ports = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=32) as executor:
                futures = {executor.submit(check_port, ip, p): p for p in CAMERA_PORTS}
                for future in concurrent.futures.as_completed(futures):
                    result = future.result()
                    if result:
                        open_ports.append(result)
            open_ports.sort()

            if vendor or open_ports:
                info = {
                    "ip": ip,
                    "mac": mac,
                    "vendor": vendor,
                    "open_ports": open_ports,
                }
                cameras.append(info)

    # 输出结果
    print(f"\n{'='*60}")
    print(f"发现 {len(cameras)} 个潜在摄像头/设备:")
    print(f"{'='*60}")

    for cam in cameras:
        vendor_tag = f" [{cam['vendor']}]" if cam['vendor'] else ""
        print(f"\n  {cam['ip']}{vendor_tag}")
        if cam['mac']:
            print(f"  MAC: {cam['mac']}")
        if cam['open_ports']:
            print(f"  端口: {cam['open_ports']}")

    # 仅摄像头品牌的结果
    identified = [c for c in cameras if c['vendor']]
    if identified:
        print(f"\n{'='*60}")
        print(f"确认的摄像头品牌设备 ({len(identified)}):")
        print(f"{'='*60}")
        for cam in identified:
            print(f"  {cam['ip']:16s}  {cam['mac']:20s}  {cam['vendor']}")

    return cameras


if __name__ == "__main__":
    subnet = sys.argv[1] if len(sys.argv) > 1 else None
    scan(subnet)
