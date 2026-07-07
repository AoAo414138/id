#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""最终判别:这台机器经代理打【非Apple端点】能到多少/s?
若也卡~100 → 机器/网络链路墙(与Apple无关)
若飙到500+ → 机器没问题,100是Apple验证专属限"""
import os, sys, time, threading, uuid
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')
import check_appleid_create as eng
from curl_cffi import requests as rq

PROXY_RAW = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'
# 轻量非Apple端点
TARGET = 'https://api.ipify.org?format=json'

class Stat:
    def __init__(self):
        self.ok = 0; self.err = 0; self.inflight = 0; self.peak = 0
        self.lock = threading.Lock()

def worker(stat, stop):
    tag = f'X{uuid.uuid4().hex[:6]}'
    base = eng.parse_proxy(PROXY_RAW)
    pxy = eng._apply_sticky_proxy(base, tag)
    sess = rq.Session()
    sess.proxies = {'http': pxy, 'https': pxy}
    while not stop.is_set():
        with stat.lock:
            stat.inflight += 1
            stat.peak = max(stat.peak, stat.inflight)
        try:
            r = sess.get(TARGET, timeout=15, impersonate='chrome')
            code = r.status_code
        except Exception:
            code = -1
        finally:
            with stat.lock: stat.inflight -= 1
        if code == 200:
            with stat.lock: stat.ok += 1
        else:
            with stat.lock: stat.err += 1

def run(concurrency, duration=20):
    stat = Stat(); stop = threading.Event()
    ths = [threading.Thread(target=worker, args=(stat, stop), daemon=True)
           for _ in range(concurrency)]
    t0 = time.time()
    for t in ths: t.start()
    time.sleep(duration)
    stop.set()
    el = time.time() - t0
    rate = stat.ok / el
    print(f'  并发={concurrency:4d} | 吞吐={rate:6.1f}/s | 峰值在途={stat.peak:4d} | 错误={stat.err}')
    time.sleep(4)
    return rate

def main():
    print('=' * 72)
    print('机器网络极限: 经代理打非Apple端点(ipify)能到多少/s')
    print('=' * 72)
    for c in [200, 500, 1000, 2000]:
        run(c, 20)

if __name__ == '__main__':
    main()
