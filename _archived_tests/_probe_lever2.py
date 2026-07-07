#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""杠杆1+2:快速换连接策略下,拉高并发看单机能冲到多少。"""
import os, sys, time, threading, uuid
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')
import check_appleid_create as eng

PROXY_RAW = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'

class Stat:
    def __init__(self):
        self.ok = 0; self.attempts = 0; self.f503 = 0
        self.inflight = 0; self.peak = 0
        self.lock = threading.Lock()

def worker(stat, stop):
    tag = f'F{uuid.uuid4().hex[:6]}'
    pb = eng.parse_proxy(PROXY_RAW)
    apple = eng.AppleIDSession(eng._apply_sticky_proxy(pb, tag), max_uses=300)
    while not stop.is_set():
        if not apple.ready or apple.expired:
            ok, _ = eng.init_session(apple, verbose=False)
            if not ok:
                apple.reset(); continue
        em = f'p_{uuid.uuid4().hex[:10]}@example.com'
        with stat.lock:
            stat.attempts += 1; stat.inflight += 1
            stat.peak = max(stat.peak, stat.inflight)
        try:
            r = eng.validate_email(apple, em, verbose=False)
            code = r.get('http_code', 0)
        except Exception:
            code = -1
        finally:
            with stat.lock: stat.inflight -= 1
        if code in (200, 400, 409):
            with stat.lock: stat.ok += 1
        elif code == 503:
            with stat.lock: stat.f503 += 1
            apple.reset()

def run(concurrency, duration=22):
    stat = Stat(); stop = threading.Event()
    ths = [threading.Thread(target=worker, args=(stat, stop), daemon=True)
           for _ in range(concurrency)]
    t0 = time.time()
    for t in ths: t.start()
    time.sleep(duration)
    stop.set()
    el = time.time() - t0
    rate = stat.ok / el
    f503r = 100 * stat.f503 / stat.attempts if stat.attempts else 0
    print(f'  并发={concurrency:4d} | 吞吐={rate:6.1f}/s | 峰值在途={stat.peak:4d} | 503率={f503r:.0f}%')
    time.sleep(5)
    return rate

def main():
    import license_guard, keygen
    lic = os.path.join(r'C:\Users\Administrator\Desktop\id检查', 'license.key')
    with open(lic, 'w', encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')
    print('=' * 72)
    print('杠杆1+2: 快速换连接策略 + 拉高并发, 单机极限探测')
    print('=' * 72)
    for c in [1000, 2000, 3000, 4000]:
        run(c, 22)

if __name__ == '__main__':
    main()
