#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""杠杆1验证:503退避重试 vs 503快速换连接。
同一并发(1000)下对比两种策略的吞吐,看能否突破100/s单机墙。"""
import os, sys, time, threading, uuid
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')
import check_appleid_create as eng

PROXY_RAW = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'

class Stat:
    def __init__(self):
        self.ok = 0            # 成功验证(拿到判定)
        self.attempts = 0      # 总验证尝试(含503)
        self.f503 = 0
        self.lock = threading.Lock()

def worker_backoff(stat, stop):
    """策略A(现状):撞503在同会话原地退避重试。"""
    tag = f'A{uuid.uuid4().hex[:6]}'
    pb = eng.parse_proxy(PROXY_RAW)
    apple = eng.AppleIDSession(eng._apply_sticky_proxy(pb, tag), max_uses=300)
    while not stop.is_set():
        if not apple.ready or apple.expired:
            ok, _ = eng.init_session(apple, verbose=False)
            if not ok:
                apple.reset(); continue
        em = f'probe_{uuid.uuid4().hex[:10]}@example.com'
        # 原地退避重试最多3次
        for att in range(3):
            with stat.lock: stat.attempts += 1
            try:
                r = eng.validate_email(apple, em, verbose=False)
                code = r.get('http_code', 0)
            except Exception:
                code = -1
            if code in (200, 400, 409):
                with stat.lock: stat.ok += 1
                break
            elif code == 503:
                with stat.lock: stat.f503 += 1
                time.sleep(0.3 * (att + 1))  # 退避
            else:
                break

def worker_fastfail(stat, stop):
    """策略B(新):撞503立刻放弃这封、换新令牌,不退避、不原地重试。"""
    tag = f'B{uuid.uuid4().hex[:6]}'
    pb = eng.parse_proxy(PROXY_RAW)
    apple = eng.AppleIDSession(eng._apply_sticky_proxy(pb, tag), max_uses=300)
    while not stop.is_set():
        if not apple.ready or apple.expired:
            ok, _ = eng.init_session(apple, verbose=False)
            if not ok:
                apple.reset(); continue
        em = f'probe_{uuid.uuid4().hex[:10]}@example.com'
        with stat.lock: stat.attempts += 1
        try:
            r = eng.validate_email(apple, em, verbose=False)
            code = r.get('http_code', 0)
        except Exception:
            code = -1
        if code in (200, 400, 409):
            with stat.lock: stat.ok += 1
        elif code == 503:
            with stat.lock: stat.f503 += 1
            apple.reset()   # 立刻丢会话换新IP,不退避

def run(worker_fn, name, concurrency=1000, duration=25):
    stat = Stat()
    stop = threading.Event()
    ths = [threading.Thread(target=worker_fn, args=(stat, stop), daemon=True)
           for _ in range(concurrency)]
    t0 = time.time()
    for t in ths: t.start()
    time.sleep(duration)
    stop.set()
    el = time.time() - t0
    rate = stat.ok / el
    f503r = 100 * stat.f503 / stat.attempts if stat.attempts else 0
    print(f'  [{name}] 吞吐={rate:6.1f}/s | 成功{stat.ok} 尝试{stat.attempts} 503率={f503r:.0f}%')
    time.sleep(5)
    return rate

def main():
    import license_guard, keygen
    lic = os.path.join(r'C:\Users\Administrator\Desktop\id检查', 'license.key')
    with open(lic, 'w', encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')
    print('=' * 72)
    print('杠杆1: 503退避 vs 503快速换连接 (并发1000, 各25s)')
    print('=' * 72)
    a = run(worker_backoff, '策略A 退避重试', 1000, 25)
    b = run(worker_fastfail, '策略B 快速换连接', 1000, 25)
    print('-' * 72)
    print(f'退避={a:.1f}/s  快速换={b:.1f}/s  提升={100*(b-a)/a if a else 0:+.0f}%')

if __name__ == '__main__':
    main()
