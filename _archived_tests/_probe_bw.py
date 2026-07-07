#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
本机网卡带宽采样 (跨语言无本地化问题, 用 psutil.net_io_counters 差值)。
与引擎压测并行跑: 判断"600线程18进程"满速时本机上行/下行是否被打满。
用法: python _probe_bw.py [秒数, 默认120] [间隔s, 默认2]
"""
import sys
import time

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass
import psutil

DUR = int(sys.argv[1]) if len(sys.argv) > 1 else 120
GAP = float(sys.argv[2]) if len(sys.argv) > 2 else 2.0


def main():
    prev = psutil.net_io_counters()
    t_prev = time.time()
    up_peak = dn_peak = 0.0
    up_samples, dn_samples = [], []
    print(f'采样 {DUR}s, 每 {GAP}s 一次 (上行=发送, 下行=接收)')
    print('-' * 64)
    t_end = time.time() + DUR
    while time.time() < t_end:
        time.sleep(GAP)
        now = psutil.net_io_counters()
        t_now = time.time()
        dt = t_now - t_prev
        up = (now.bytes_sent - prev.bytes_sent) / dt / 1024.0     # KB/s
        dn = (now.bytes_recv - prev.bytes_recv) / dt / 1024.0     # KB/s
        prev, t_prev = now, t_now
        up_peak = max(up_peak, up)
        dn_peak = max(dn_peak, dn)
        up_samples.append(up)
        dn_samples.append(dn)
        ts = time.strftime('%H:%M:%S')
        print(f'[{ts}] 上行 {up:8.1f} KB/s ({up*8/1024:6.2f} Mbps) | '
              f'下行 {dn:8.1f} KB/s ({dn*8/1024:6.2f} Mbps)')
    print('-' * 64)
    up_avg = sum(up_samples) / len(up_samples) if up_samples else 0
    dn_avg = sum(dn_samples) / len(dn_samples) if dn_samples else 0
    print(f'峰值: 上行 {up_peak:.1f} KB/s ({up_peak*8/1024:.2f} Mbps) | '
          f'下行 {dn_peak:.1f} KB/s ({dn_peak*8/1024:.2f} Mbps)')
    print(f'均值: 上行 {up_avg:.1f} KB/s ({up_avg*8/1024:.2f} Mbps) | '
          f'下行 {dn_avg:.1f} KB/s ({dn_avg*8/1024:.2f} Mbps)')


if __name__ == '__main__':
    main()
