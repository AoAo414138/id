#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""决定性测试:bestgo 和 iprocket 的出口IP池是否重叠?
各拉N个出口IP,比对去重数、交集、ASN。
若高度重叠→共享上游池(解释2账号不叠加);若完全不同→两池独立。"""
import os, sys, time, threading, uuid
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')
import check_appleid_create as eng
from curl_cffi import requests as rq

ACCOUNTS = {
    'bestgo':   'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630',
    'iprocket': 'unlimited.iprocket.io:12000:USERpcVTjw-zone-custom:5DZ7S6',
}
IP_ECHO = 'https://api.ipify.org?format=json'

def pull_ips(proxy_raw, n, label):
    """用n个不同sticky tag各拉一次出口IP。"""
    base = eng.parse_proxy(proxy_raw)
    ips = set()
    lock = threading.Lock()

    def one(i):
        tag = f'{label}{i}_{uuid.uuid4().hex[:5]}'
        pxy = eng._apply_sticky_proxy(base, tag)
        try:
            r = rq.get(IP_ECHO, proxies={'http': pxy, 'https': pxy},
                       timeout=15, impersonate='chrome')
            if r.status_code == 200:
                ip = r.json().get('ip', '')
                if ip:
                    with lock: ips.add(ip)
        except Exception:
            pass

    ths = [threading.Thread(target=one, args=(i,)) for i in range(n)]
    for t in ths: t.start()
    for t in ths: t.join()
    return ips

def subnet16(ip):
    """取 /16 段 (前两段) 粗判子网归属。"""
    p = ip.split('.')
    return '.'.join(p[:2]) if len(p) >= 2 else ip

def main():
    import license_guard, keygen
    lic = os.path.join(r'C:\Users\Administrator\Desktop\id检查', 'license.key')
    with open(lic, 'w', encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')

    N = 60
    print('=' * 72)
    print(f'出口IP池比对: 各拉{N}次')
    print('=' * 72)

    ip_bestgo = pull_ips(ACCOUNTS['bestgo'], N, 'BG')
    print(f'bestgo:   拉到 {len(ip_bestgo)} 个不同IP')
    ip_iprocket = pull_ips(ACCOUNTS['iprocket'], N, 'IP')
    print(f'iprocket: 拉到 {len(ip_iprocket)} 个不同IP')

    inter = ip_bestgo & ip_iprocket
    print(f'\n=== IP级重叠 ===')
    print(f'交集(完全相同IP): {len(inter)} 个')
    if inter:
        for ip in list(inter)[:5]:
            print(f'   共享IP: {ip}')

    sub_bg = {subnet16(ip) for ip in ip_bestgo}
    sub_ip = {subnet16(ip) for ip in ip_iprocket}
    sub_inter = sub_bg & sub_ip
    print(f'\n=== /16子网级重叠 ===')
    print(f'bestgo子网数: {len(sub_bg)} | iprocket子网数: {len(sub_ip)}')
    print(f'共享/16子网: {len(sub_inter)} 个')
    if sub_inter:
        print(f'   共享子网: {sorted(sub_inter)[:10]}')

    print(f'\n=== 判定 ===')
    overlap_ip = len(inter) / max(1, min(len(ip_bestgo), len(ip_iprocket)))
    overlap_sub = len(sub_inter) / max(1, min(len(sub_bg), len(sub_ip)))
    if overlap_ip > 0.1 or overlap_sub > 0.3:
        print('→ 高度重叠: 两家共享上游住宅池 → 2账号不叠加已解释')
        print('→ 要叠加必须找上游真正独立的代理商')
    else:
        print('→ 池独立: 2账号本应叠加却没有 → 瓶颈不在账号/IP池, 需重新定位')

if __name__ == '__main__':
    main()
