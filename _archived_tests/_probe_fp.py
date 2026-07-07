#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
底层根治探针: 验证两个「回到1000/s」的关键杠杆, 不改引擎、自包含。

杠杆A — 浏览器 TLS 指纹 (curl_cffi impersonate Chrome):
  裸 requests 的 JA3/TLS 指纹 = Python, WAF 一眼识别 → 更易被 403/503 限流。
  curl_cffi 模拟 Chrome 握手 → 看起来像真浏览器 → 理论上 init/validate 少撞墙。
  对比同代理下 requests vs curl_cffi 打 Apple 账号页的 (状态码分布 / 拿到令牌率 / 延迟)。

杠杆B — sticky 代理会话 (固定出口IP):
  当前 zone-custom = 每请求随机轮换出口IP, 一旦某IP被Apple标记, 换新IP又被标 → 死亡螺旋、复用塌到5.4x。
  sticky = 一个会话锁定一个出口IP, 复用期间不换 → init 少、复用高。
  逐一探测 bestgo 常见 sticky 用户名后缀格式, 看哪种能让连续N次请求出口IP保持不变。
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
PROXY_USER_BASE = 'USER242214-zone-custom'
PROXY_PASS = 'a52630'

ACCOUNT_PAGE = 'https://appleid.apple.com/account'
IP_ECHO = 'https://ipinfo.io/ip'

UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36')


def proxy_url(user):
    return f'http://{user}:{PROXY_PASS}@{PROXY_HOST}:{PROXY_PORT}'


def proxies_for(user):
    u = proxy_url(user)
    return {'http': u, 'https': u}


# ---------- 杠杆B: sticky 会话格式探测 ----------
def rand_sid(n=8):
    return ''.join(random.choice(string.ascii_lowercase + string.digits) for _ in range(n))


def probe_sticky():
    print('=' * 78)
    print('杠杆B: sticky 会话格式探测 (同一 session token 连打3次 ipinfo, 看出口IP是否不变)')
    print('=' * 78)
    sid = rand_sid()
    # bestgo/常见住宅代理 sticky 后缀候选 (会话保持), 逐一验证
    candidates = [
        ('无(基线随机轮换)', PROXY_USER_BASE),
        ('-session-<id>', f'{PROXY_USER_BASE}-session-{sid}'),
        ('-sessid-<id>', f'{PROXY_USER_BASE}-sessid-{sid}'),
        ('-sess-<id>', f'{PROXY_USER_BASE}-sess-{sid}'),
        ('-session-<id>-sesstime-5', f'{PROXY_USER_BASE}-session-{sid}-sesstime-5'),
        ('_session_<id>', f'{PROXY_USER_BASE}_session_{sid}'),
    ]
    for label, user in candidates:
        ips = []
        for _ in range(3):
            try:
                r = requests.get(IP_ECHO, proxies=proxies_for(user), timeout=15,
                                 headers={'User-Agent': UA}, verify=False)
                ips.append(r.text.strip() if r.status_code == 200 else f'HTTP{r.status_code}')
            except Exception as e:
                ips.append(f'ERR:{type(e).__name__}')
            time.sleep(0.5)
        stable = len(set(ips)) == 1 and not ips[0].startswith(('HTTP', 'ERR'))
        flag = '✓ STICKY(出口IP固定)' if stable else ('· 随机轮换' if len(set(ips)) > 1 else '× 失败')
        print(f'  {label:28s} user后缀 → {flag}')
        print(f'      出口IP: {ips}')
    print()


# ---------- 杠杆A: requests vs curl_cffi 打 Apple 账号页 ----------
def init_once_requests(user):
    t0 = time.time()
    try:
        r = requests.get(ACCOUNT_PAGE, proxies=proxies_for(user), timeout=15,
                         headers={'User-Agent': UA,
                                  'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
                                  'Accept-Language': 'en-US,en;q=0.9'},
                         verify=False, allow_redirects=True, stream=True)
        sid = r.headers.get('X-Apple-ID-Session-Id', '')
        scnt = r.headers.get('scnt', '')
        code = r.status_code
        r.close()
        return time.time() - t0, code, bool(sid and scnt)
    except Exception as e:
        return time.time() - t0, f'ERR:{type(e).__name__}', False


def init_once_curl(user, sess):
    t0 = time.time()
    try:
        r = sess.get(ACCOUNT_PAGE, proxies=proxies_for(user), timeout=15,
                     allow_redirects=True)
        sid = r.headers.get('X-Apple-ID-Session-Id', '')
        scnt = r.headers.get('scnt', '')
        return time.time() - t0, r.status_code, bool(sid and scnt)
    except Exception as e:
        return time.time() - t0, f'ERR:{type(e).__name__}', False


def probe_fingerprint(n=20, concurrency=10):
    from concurrent.futures import ThreadPoolExecutor, as_completed
    print('=' * 78)
    print(f'杠杆A: TLS指纹对比 (并发{concurrency}打 Apple 账号页 ×{n}, 看状态码/拿令牌率/延迟)')
    print('  裸 requests(Python指纹)  vs  curl_cffi(Chrome指纹) —— 同一 zone-custom 代理')
    print('=' * 78)

    # requests 路
    def run_req():
        return init_once_requests(PROXY_USER_BASE)

    lats, codes, tok = [], [], 0
    with ThreadPoolExecutor(max_workers=concurrency) as ex:
        futs = [ex.submit(run_req) for _ in range(n)]
        for f in as_completed(futs):
            dt, code, got = f.result()
            lats.append(dt); codes.append(str(code)); tok += 1 if got else 0
    _report('requests(Python指纹)', lats, codes, tok, n)

    # curl_cffi 路 (impersonate chrome)
    try:
        from curl_cffi import requests as creq
    except Exception as e:
        print(f'  [curl_cffi 不可用: {e}] 跳过 curl_cffi 对比')
        return

    def run_curl():
        s = creq.Session(impersonate='chrome', verify=False)
        try:
            return init_once_curl(PROXY_USER_BASE, s)
        finally:
            try:
                s.close()
            except Exception:
                pass

    lats2, codes2, tok2 = [], [], 0
    with ThreadPoolExecutor(max_workers=concurrency) as ex:
        futs = [ex.submit(run_curl) for _ in range(n)]
        for f in as_completed(futs):
            dt, code, got = f.result()
            lats2.append(dt); codes2.append(str(code)); tok2 += 1 if got else 0
    _report('curl_cffi(Chrome指纹)', lats2, codes2, tok2, n)


def _report(name, lats, codes, tok, n):
    from collections import Counter
    med = statistics.median(lats) if lats else 0
    mx = max(lats) if lats else 0
    ok200 = sum(1 for c in codes if c == '200')
    dist = dict(Counter(codes))
    print(f'\n  ▸ {name}')
    print(f'      拿到令牌: {tok}/{n} ({tok/n*100:.0f}%)  | HTTP200: {ok200}/{n}')
    print(f'      延迟 中位 {med:.2f}s / 峰 {mx:.2f}s')
    print(f'      状态码分布: {dist}')


if __name__ == '__main__':
    probe_sticky()
    probe_fingerprint(n=20, concurrency=10)
