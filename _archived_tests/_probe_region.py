#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""探测bestgo地区锁定语法,并测不同区域出口是否命中独立后端池(503容量是否独立)。"""
import os, sys, time, threading, uuid
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')
import check_appleid_create as eng
from curl_cffi import requests as rq

BASE_USER = 'USER242214-zone-custom'
HOST = 'us.urp.bestgo.work:12000'
PWD = 'a52630'

# 常见地区锁定后缀语法(试探)
REGION_SYNTAXES = {
    '默认':      f'{HOST}:{BASE_USER}:{PWD}',
    'region-us': f'{HOST}:{BASE_USER}-region-us:{PWD}',
    'country-us':f'{HOST}:{BASE_USER}-country-us:{PWD}',
    'country-gb':f'{HOST}:{BASE_USER}-country-gb:{PWD}',
    'country-jp':f'{HOST}:{BASE_USER}-country-jp:{PWD}',
    'country-de':f'{HOST}:{BASE_USER}-country-de:{PWD}',
    'region-jp': f'{HOST}:{BASE_USER}-region-jp:{PWD}',
}

def get_ip_geo(proxy_raw, tag):
    base = eng.parse_proxy(proxy_raw)
    pxy = eng._apply_sticky_proxy(base, tag)
    try:
        r = rq.get('http://ip-api.com/json/?fields=country,countryCode,query',
                   proxies={'http':pxy,'https':pxy}, timeout=15, impersonate='chrome')
        if r.status_code == 200:
            d = r.json()
            return d.get('countryCode',''), d.get('query','')
    except Exception as e:
        return 'ERR', str(e)[:40]
    return '?', '?'

def main():
    import license_guard, keygen
    lic=os.path.join(r'C:\Users\Administrator\Desktop\id检查','license.key')
    with open(lic,'w',encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')

    print('=' * 72)
    print('探测 bestgo 地区锁定语法 (看出口国家是否随后缀改变)')
    print('=' * 72)
    for name, praw in REGION_SYNTAXES.items():
        # 每种语法拉3个IP看国家
        geos = []
        for i in range(3):
            cc, ip = get_ip_geo(praw, f'{name}{i}_{uuid.uuid4().hex[:4]}')
            geos.append(f'{cc}({ip})')
        print(f'  {name:12s}: {geos}')

if __name__ == '__main__':
    main()
