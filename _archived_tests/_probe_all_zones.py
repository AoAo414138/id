#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
探测 bestgo 支持的所有 region zone，找出可用国家列表以扩展多国并行吞吐。
方法：遍历候选 zone，验证代理出口 IP 国家 + 连通性。
"""
import os, sys, time, threading, uuid
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')
import check_appleid_create as eng
from curl_cffi import requests as rq

HOST = 'us.urp.bestgo.work:12000'
USER = 'USER242214-zone-custom'
PWD = 'a52630'

# bestgo 常见 zone 后缀（按区域分组）
CANDIDATE_ZONES = [
    # 北美
    ('US', 'zone-us'),
    ('CA', 'zone-ca'),
    ('MX', 'zone-mx'),
    # 西欧
    ('GB', 'zone-gb'),
    ('DE', 'zone-de'),
    ('FR', 'zone-fr'),
    ('NL', 'zone-nl'),
    ('BE', 'zone-be'),
    ('ES', 'zone-es'),
    ('IT', 'zone-it'),
    ('PT', 'zone-pt'),
    ('AT', 'zone-at'),
    ('CH', 'zone-ch'),
    ('IE', 'zone-ie'),
    # 北欧
    ('SE', 'zone-se'),
    ('NO', 'zone-no'),
    ('DK', 'zone-dk'),
    ('FI', 'zone-fi'),
    # 东欧
    ('PL', 'zone-pl'),
    ('CZ', 'zone-cz'),
    ('RO', 'zone-ro'),
    ('HU', 'zone-hu'),
    # 俄/独联体
    ('RU', 'zone-ru'),
    ('UA', 'zone-ua'),
    # 中东
    ('TR', 'zone-tr'),
    ('IL', 'zone-il'),
    ('AE', 'zone-ae'),
    ('SA', 'zone-sa'),
    # 亚太
    ('JP', 'zone-jp'),
    ('KR', 'zone-kr'),
    ('SG', 'zone-sg'),
    ('HK', 'zone-hk'),
    ('TW', 'zone-tw'),
    ('IN', 'zone-in'),
    ('ID', 'zone-id'),
    ('MY', 'zone-my'),
    ('TH', 'zone-th'),
    ('VN', 'zone-vn'),
    ('PH', 'zone-ph'),
    ('AU', 'zone-au'),
    ('NZ', 'zone-nz'),
    # 南美
    ('BR', 'zone-br'),
    ('AR', 'zone-ar'),
    ('CL', 'zone-cl'),
    ('CO', 'zone-co'),
    ('PE', 'zone-pe'),
    # 非洲
    ('ZA', 'zone-za'),
    ('EG', 'zone-eg'),
    ('NG', 'zone-ng'),
    ('KE', 'zone-ke'),
]

def proxy_for_user(user_suffix):
    return f'{HOST}:{USER}-{user_suffix}:{PWD}'

def check_zone(country, zone_user, n=3):
    """验证某 zone 的出口国家 + 连通性"""
    proxy_raw = proxy_for_user(zone_user)
    base = eng.parse_proxy(proxy_raw)
    tag = f'{country}_{uuid.uuid4().hex[:4]}'
    pxy = eng._apply_sticky_proxy(base, tag)

    countries = []
    latencies = []
    errors = []

    for i in range(n):
        t0 = time.time()
        try:
            r = rq.get('http://ip-api.com/json/?fields=country,countryCode,query',
                       proxies={'http': pxy, 'https': pxy}, timeout=15, impersonate='chrome')
            lat = (time.time() - t0) * 1000
            if r.status_code == 200:
                d = r.json()
                cc = d.get('countryCode', '?')
                countries.append(cc)
                latencies.append(lat)
            else:
                errors.append(f'HTTP {r.status_code}')
        except Exception as e:
            errors.append(str(e)[:30])

    if countries:
        avg_lat = sum(latencies) / len(latencies)
        return country, countries, avg_lat, None
    else:
        return country, [], 0, errors

def probe_all_zones():
    import license_guard
    lic = os.path.join(r'C:\Users\Administrator\Desktop\id检查', 'license.key')
    # license.key 已由 exe 生成，直接读取验证即可
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')

    print('='*70)
    print(f'探测 bestgo 可用 zone（{len(CANDIDATE_ZONES)} 个候选）')
    print('='*70)

    results = {}
    lock = threading.Lock()
    done_count = [0]

    def worker(country, zone_user):
        r_country, r_ccs, r_lat, r_err = check_zone(country, zone_user)
        with lock:
            results[country] = (r_ccs, r_lat, r_err)
            done_count[0] += 1
            print(f'  [{done_count[0]:2d}/{len(CANDIDATE_ZONES)}] {country:4s} ({zone_user:10s}): '
                  f'CC={r_ccs} lat={r_lat:.0f}ms err={r_err}')

    threads = []
    for country, zone_user in CANDIDATE_ZONES:
        t = threading.Thread(target=worker, args=(country, zone_user), daemon=True)
        t.start()
        threads.append(t)
        time.sleep(0.05)  # 错峰，避免同时建太多代理隧道

    for t in threads:
        t.join()

    print()
    print('='*70)
    print('汇总结果')
    print('='*70)

    usable = []
    for country, zone_user in CANDIDATE_ZONES:
        ccs, lat, err = results.get(country, ([], 0, ['未测']))
        if ccs and err is None:
            match = any(c.upper() == country.upper() or (country == 'GB' and c.upper() in ('GB','UK'))
                       for c in ccs)
            if match:
                usable.append((country, zone_user, ccs, lat))
                print(f'  ✅ {country:4s} ({zone_user:10s}): {ccs} 延迟{lat:.0f}ms ← 可用!')
            else:
                print(f'  ⚠️  {country:4s} ({zone_user:10s}): {ccs} ← 国家不匹配')
        else:
            print(f'  ❌ {country:4s} ({zone_user:10s}): {err}')

    print()
    if usable:
        print(f'可用 zone 共 {len(usable)} 个:')
        for c, z, ccs, lat in usable:
            print(f'  {c:4s}  ', end='')
        print()
        for c, z, ccs, lat in usable:
            print(f'"{c}", ', end='')
        print()
    else:
        print('❌ 未找到可用 zone')

    return usable

if __name__ == '__main__':
    zones = probe_all_zones()
