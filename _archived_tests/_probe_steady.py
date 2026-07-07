#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
稳态复用探针: 直接量「吞吐公式的分母」——一个会话建立后, 连续复用打请求的稳态延迟 + 限流率。
吞吐 ≈ 有效并发 ÷ 稳态延迟 × 成功率。回到1000/s 的关键是把稳态延迟压回 1~2s、限流压到≈0。

对照三组 (都连续复用同一会话打 account 页 12 次, keep-alive):
  A) requests + 随机轮换IP     —— 当前引擎行为(基线)
  B) curl_cffi(Chrome) + 随机IP —— 只换指纹
  C) curl_cffi(Chrome) + sticky —— 指纹+固定出口IP (根治组合)
测: 首次(含握手)延迟 / 后续稳态延迟中位 / 503+错误次数。
"""
import sys
import time
import statistics
import random
import string

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

import requests
import warnings
from urllib3.exceptions import InsecureRequestWarning
warnings.simplefilter('ignore', InsecureRequestWarning)

PROXY_HOST = 'us.urp.bestgo.work'
PROXY_PORT = '12000'
BASE = 'USER242214-zone-custom'
PW = 'a52630'
ACCOUNT_PAGE = 'https://appleid.apple.com/account'
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36')
N = 12


def sid(n=8):
    return ''.join(random.choice(string.ascii_lowercase + string.digits) for _ in range(n))


def px(user):
    u = f'http://{user}:{PW}@{PROXY_HOST}:{PROXY_PORT}'
    return {'http': u, 'https': u}


def run_requests(user, label):
    s = requests.Session()
    s.headers.update({'User-Agent': UA, 'Accept-Language': 'en-US,en;q=0.9'})
    lats, bad = [], 0
    for i in range(N):
        t0 = time.time()
        try:
            r = s.get(ACCOUNT_PAGE, proxies=px(user), timeout=15, verify=False,
                      allow_redirects=True, stream=True)
            code = r.status_code
            r.close()
            if code != 200:
                bad += 1
        except Exception:
            bad += 1
        lats.append(time.time() - t0)
    s.close()
    _rep(label, lats, bad)


def run_curl(user, label):
    from curl_cffi import requests as creq
    s = creq.Session(impersonate='chrome', verify=False)
    lats, bad = [], 0
    for i in range(N):
        t0 = time.time()
        try:
            r = s.get(ACCOUNT_PAGE, proxies=px(user), timeout=15, allow_redirects=True)
            if r.status_code != 200:
                bad += 1
        except Exception:
            bad += 1
        lats.append(time.time() - t0)
    try:
        s.close()
    except Exception:
        pass
    _rep(label, lats, bad)


def _rep(label, lats, bad):
    first = lats[0] if lats else 0
    rest = lats[1:] if len(lats) > 1 else lats
    med = statistics.median(rest) if rest else 0
    print(f'  ▸ {label}')
    print(f'      首次(含握手) {first:.2f}s | 稳态复用中位 {med:.2f}s | 非200/错误 {bad}/{N}')
    print(f'      逐次: {[round(x,1) for x in lats]}')


if __name__ == '__main__':
    print('=' * 78)
    print(f'稳态复用探针 (同会话 keep-alive 连打 {N} 次, 量吞吐公式的分母=稳态延迟)')
    print('=' * 78)
    run_requests(BASE, 'A) requests + 随机轮换IP (当前引擎基线)')
    run_curl(BASE, 'B) curl_cffi(Chrome) + 随机轮换IP')
    run_curl(f'{BASE}-session-{sid()}', 'C) curl_cffi(Chrome) + sticky固定IP (根治组合)')
