#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
三路对照定层探针: 直连 / bestgo / iprocket, 各测 [非Apple域 + Apple域]。
目的: 两家不同代理都变慢 → 用"直连"做基准, 判断瓶颈在哪一层:
  - 直连也慢            → 本机网络/ISP 出口问题 (换代理救不了)
  - 直连快, 两代理都慢  → 代理层 (两家共享上游 或 本机→代理网关路由劣化)
  - 直连+代理对非Apple快, 唯独 Apple 慢 → Apple 侧针对性限流/风控收紧
自包含, 不依赖引擎/授权。
"""
import sys
import time
import statistics
from concurrent.futures import ThreadPoolExecutor, as_completed

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

import requests

# 两家代理 (host:port:user:pass)
PROXIES = {
    '直连': None,
    'bestgo': 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630',
    'iprocket': 'unlimited.iprocket.io:12000:USERpcVTjw-zone-custom:5DZ7S6',
}

# 测试目标: 非Apple(裸链路) + Apple业务域
TARGETS = {
    '非Apple(ipinfo)': 'https://ipinfo.io/ip',
    '非Apple(cloudflare)': 'https://www.cloudflare.com/cdn-cgi/trace',
    'Apple首页': 'https://www.apple.com/',
    'Apple账号域': 'https://account.apple.com/',
}


def to_proxies(raw):
    if not raw:
        return None
    p = raw.split(':')
    if len(p) == 4:
        h, port, u, pw = p
        url = f'http://{u}:{pw}@{h}:{port}'
        return {'http': url, 'https': url}
    return None


def one(url, proxies, timeout=20):
    t0 = time.time()
    try:
        r = requests.get(url, proxies=proxies, timeout=timeout,
                         headers={'User-Agent': 'Mozilla/5.0'})
        return (time.time() - t0, r.status_code)
    except Exception as e:
        return (time.time() - t0, f'ERR:{type(e).__name__}')


def serial(name, url, proxies, n=4):
    lats, codes = [], []
    for _ in range(n):
        dt, code = one(url, proxies)
        lats.append(dt)
        codes.append(str(code))
    med = statistics.median(lats)
    mx = max(lats)
    ok = sum(1 for c in codes if c.startswith('2'))
    print(f'    {name:22s} 中位 {med:6.2f}s  峰 {mx:6.2f}s  成功 {ok}/{n}  码={codes}')
    return med, mx


def concurrent(url, proxies, concurrency=30, total=60, timeout=20):
    lats, ok, err = [], 0, 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=concurrency) as ex:
        futs = [ex.submit(one, url, proxies, timeout) for _ in range(total)]
        for f in as_completed(futs):
            dt, code = f.result()
            lats.append(dt)
            if str(code).startswith('2'):
                ok += 1
            else:
                err += 1
    wall = time.time() - t0
    rps = total / wall if wall else 0
    med = statistics.median(lats) if lats else 0
    print(f'    并发{concurrency} 总{total}: rps={rps:5.1f}  中位延迟={med:.2f}s  '
          f'成功{ok}/{total}  失败率={err/total*100:.0f}%')


def main():
    print('=' * 78)
    print('三路对照定层 (直连做基准; 每路串行4次)')
    print('=' * 78)
    for pname, raw in PROXIES.items():
        proxies = to_proxies(raw)
        print(f'\n### 路线: {pname}  ({raw or "本机直连"})')
        for tname, url in TARGETS.items():
            serial(tname, url, proxies)
    print('\n' + '=' * 78)
    print('并发压测对照 (account.apple.com, 并发30×2)')
    print('=' * 78)
    for pname, raw in PROXIES.items():
        proxies = to_proxies(raw)
        print(f'\n### {pname}')
        concurrent('https://account.apple.com/', proxies, 30, 60)


if __name__ == '__main__':
    main()
