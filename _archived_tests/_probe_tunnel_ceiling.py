#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""隧道天花板探针:测"完整验证吞吐"随并发数怎么变,找平台拐点。
若吞吐在某并发数后不再涨 → 本机隧道池上限(单机墙);
同时记录峰值在途连接数和首次503率,分辨本机墙 vs Apple墙。"""
import os, sys, time, threading, uuid
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')
import check_appleid_create as eng

PROXY_RAW = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'

class Stat:
    def __init__(self):
        self.done = 0          # 完成验证数
        self.first_503 = 0     # 首次尝试就503
        self.first_ok = 0      # 首次尝试成功
        self.inflight = 0      # 当前在途
        self.peak_inflight = 0
        self.lock = threading.Lock()

def worker(stat, stop, emails_iter):
    """完整链路:拿令牌 → 验证,统计首次响应。"""
    tag = f'W{uuid.uuid4().hex[:6]}'
    proxy_base = eng.parse_proxy(PROXY_RAW)
    apple = eng.AppleIDSession(eng._apply_sticky_proxy(proxy_base, tag), max_uses=300)
    while not stop.is_set():
        # 确保会话就绪
        if not apple.ready or apple.expired:
            ok, _ = eng.init_session(apple, verbose=False)
            if not ok:
                apple.reset(); continue
        em = f'probe_{uuid.uuid4().hex[:10]}@example.com'
        with stat.lock:
            stat.inflight += 1
            stat.peak_inflight = max(stat.peak_inflight, stat.inflight)
        try:
            r = eng.validate_email(apple, em, verbose=False)
            code = r.get('http_code', 0)
            with stat.lock:
                if code in (200, 400, 409):
                    stat.first_ok += 1
                    stat.done += 1
                elif code == 503:
                    stat.first_503 += 1
                else:
                    stat.done += 1
        except Exception:
            pass
        finally:
            with stat.lock:
                stat.inflight -= 1

def run(concurrency, duration=20):
    stat = Stat()
    stop = threading.Event()
    ths = [threading.Thread(target=worker, args=(stat, stop, None), daemon=True)
           for _ in range(concurrency)]
    t0 = time.time()
    for t in ths: t.start()
    time.sleep(duration)
    stop.set()
    el = time.time() - t0
    rate = stat.first_ok / el
    total_first = stat.first_ok + stat.first_503
    f503_rate = 100 * stat.first_503 / total_first if total_first else 0
    print(f'  并发={concurrency:4d} | 吞吐={rate:6.1f}/s | '
          f'峰值在途={stat.peak_inflight:4d} | 首次503率={f503_rate:.0f}%')
    time.sleep(4)
    return rate, stat.peak_inflight

def main():
    import license_guard, keygen
    lic = os.path.join(r'C:\Users\Administrator\Desktop\id检查', 'license.key')
    with open(lic, 'w', encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')
    print('=' * 72)
    print('隧道天花板探针: 完整验证吞吐 vs 并发数')
    print('平台拐点=本机隧道墙 | 首次503率飙升=Apple墙')
    print('=' * 72)
    for c in [100, 300, 600, 1000, 1500]:
        run(c, duration=18)

if __name__ == '__main__':
    main()
