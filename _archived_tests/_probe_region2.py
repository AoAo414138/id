#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实测发现bestgo地区锁定语法:试多种候选,从真实出口IP国家判定哪个生效。"""
import os, sys, threading, uuid
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')
import check_appleid_create as eng
from curl_cffi import requests as rq

HOST='us.urp.bestgo.work:12000'; USER='USER242214-zone-custom'; PWD='a52630'

# 候选语法 × 目标国家GB(英国,与默认US区分明显)
CANDIDATES = {
    '默认(无后缀)':          f'{HOST}:{USER}:{PWD}',
    '-region-gb':            f'{HOST}:{USER}-region-gb:{PWD}',
    '-region-GB':            f'{HOST}:{USER}-region-GB:{PWD}',
    '-country-gb':           f'{HOST}:{USER}-country-gb:{PWD}',
    '-country-GB':           f'{HOST}:{USER}-country-GB:{PWD}',
    '-area-gb':              f'{HOST}:{USER}-area-gb:{PWD}',
    '-cc-gb':                f'{HOST}:{USER}-cc-gb:{PWD}',
    '-geo-gb':               f'{HOST}:{USER}-geo-gb:{PWD}',
    'zone-gb(换zone)':       f'{HOST}:USER242214-zone-gb:{PWD}',
    '-country-uk':           f'{HOST}:{USER}-country-uk:{PWD}',
}

def country_of(proxy_raw, tag):
    base=eng.parse_proxy(proxy_raw)
    pxy=eng._apply_sticky_proxy(base,tag)
    for url in ('https://ipinfo.io/country','https://api.ip.sb/geoip'):
        try:
            r=rq.get(url,proxies={'http':pxy,'https':pxy},timeout=15,impersonate='chrome')
            if r.status_code==200:
                t=r.text.strip()
                if url.endswith('country'): return t[:4]
                else:
                    import json
                    return json.loads(t).get('country_code','?')
        except Exception as e:
            last=str(e)[:30]
    return 'ERR'

def main():
    import license_guard, keygen
    lic=os.path.join(r'C:\Users\Administrator\Desktop\id检查','license.key')
    with open(lic,'w',encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    print('='*70); print('实测bestgo地区语法(目标GB, 默认应为US)'); print('='*70)
    for name,praw in CANDIDATES.items():
        cc=[country_of(praw,f'{name[:4]}{i}_{uuid.uuid4().hex[:4]}') for i in range(3)]
        hit='  ← 生效!' if any(c and c.upper().startswith(('GB','UK')) for c in cc) else ''
        print(f'  {name:20s}: {cc}{hit}')

if __name__=='__main__':
    main()
