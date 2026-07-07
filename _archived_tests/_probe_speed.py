#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
代理健康/吞吐即时探针 (自包含, 不依赖引擎/授权)。
目的: 判断"今天变慢"是代理层问题还是别处。
- Phase1: 串行测出口IP + 延迟 (看 IP 池是否在换)
- Phase2: 串行测 Apple 业务域延迟 (validate 走这个域)
- Phase3: 并发压测, 出 rps / 成功率 / 延迟分布 (对比昨天基准 939/s@1.03s)
"""
import os
import sys
import json
import time
import statistics
from concurrent.futures import ThreadPoolExecutor, as_completed

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

import requests

HERE = os.path.dirname(os.path.abspath(__file__))


def load_proxy():
    with open(os.path.join(HERE, 'proxy_settings.json'), encoding='utf-8') as f:
        raw = (json.load(f) or {}).get('apple_proxy', '')
    parts = raw.split(':')
    if len(parts) == 4:
        host, port, user, pw = parts
        url = f'http://{user}:{pw}@{host}:{port}'
        return {'http': url, 'https': url}, raw
    return None, raw


PROXIES, RAW = load_proxy()


def one_get(url, timeout=15):
    t0 = time.time()
    try:
        r = requests.get(url, proxies=PROXIES, timeout=timeout,
                         headers={'User-Agent': 'Mozilla/5.0'})
        return (time.time() - t0, r.status_code, r.text[:60].strip())
    except Exception as e:
        return (time.time() - t0, 'ERR', f'{type(e).__name__}: {str(e)[:50]}')


def phase_serial(name, url, n=5):
    print(f'\n=== {name} ({url}) x{n} 串行 ===')
    for i in range(n):
        dt, code, body = one_get(url)
        print(f'  #{i+1}: {dt:6.2f}s  [{code}]  {body}')


def phase_concurrent(url, concurrency, total):
    print(f'\n=== 并发压测 {url} | 并发={concurrency} 总请求={total} ===')
    lats, ok, err = [], 0, 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=concurrency) as ex:
        futs = [ex.submit(one_get, url) for _ in range(total)]
        for f in as_completed(futs):
            dt, code, _ = f.result()
            lats.append(dt)
            if code == 'ERR':
                err += 1
            else:
                ok += 1
    wall = time.time() - t0
    rps = total / wall if wall > 0 else 0
    print(f'  耗时 {wall:.2f}s | rps={rps:.1f} | ok={ok} err={err} '
          f'失败率={err/total*100:.1f}%')
    if lats:
        lats.sort()
        print(f'  延迟: min={min(lats):.2f}s  中位={statistics.median(lats):.2f}s  '
              f'p90={lats[int(len(lats)*0.9)-1]:.2f}s  max={max(lats):.2f}s')
    return rps, err / total


def main():
    print(f'代理 = {RAW}')
    print(f'解析 = {PROXIES}')
    if not PROXIES:
        print('!! 代理解析失败')
        return
    phase_serial('出口IP/延迟', 'https://ipinfo.io/ip', 5)
    phase_serial('Apple业务域', 'https://account.apple.com/', 5)
    print('\n--- 并发档位扫描 (对比昨天基准: 990并发→939/s, RTT~1.03s) ---')
    for c in (30, 60):
        phase_concurrent('https://account.apple.com/', c, c * 2)
        time.sleep(1)


if __name__ == '__main__':
    main()
