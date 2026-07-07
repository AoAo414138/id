#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Web CREATE 极限探测
目标:找出单代理账号的真实吞吐天花板
策略:503 立刻丢会话换新IP(fast-fail),梯度拉高并发
梯度:[500, 1000, 1500, 2000, 3000]  每档跑 30 秒
"""
import os, sys, time, threading, uuid, datetime
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

import check_appleid_create as eng

# ── 代理(用 iprocket) ──
PROXY_RAW = 'unlimited.iprocket.io:12000:USERpcVTjw-zone-custom:5DZ7S6'

class Stat:
    def __init__(self):
        self.ok = 0; self.attempts = 0
        self.f503 = 0; self.ferr = 0
        self.lock = threading.Lock()

def worker(stat, stop):
    tag   = f'C{uuid.uuid4().hex[:6]}'
    pb    = eng.parse_proxy(PROXY_RAW)
    apple = eng.AppleIDSession(eng._apply_sticky_proxy(pb, tag), max_uses=300)
    while not stop.is_set():
        if not apple.ready or apple.expired:
            ok, _ = eng.init_session(apple, verbose=False)
            if not ok:
                apple.reset(); continue
        em = f'p_{uuid.uuid4().hex[:12]}@example.com'
        with stat.lock:
            stat.attempts += 1
        try:
            r    = eng.validate_email(apple, em, verbose=False)
            code = r.get('http_code', 0)
        except Exception:
            code = -1
        if code in (200, 400, 409):
            with stat.lock: stat.ok += 1
        elif code == 503:
            with stat.lock: stat.f503 += 1
            apple.reset()   # fast-fail: 立刻换 IP
        else:
            with stat.lock: stat.ferr += 1

def run_tier(concurrency, duration=30):
    stat = Stat(); stop = threading.Event()
    ths  = [threading.Thread(target=worker, args=(stat, stop), daemon=True)
            for _ in range(concurrency)]
    t0 = time.time()
    for t in ths: t.start()

    # 实时进度(每5秒打一次)
    last_ok = 0
    for tick in range(duration // 5):
        time.sleep(5)
        with stat.lock:
            cur_ok = stat.ok
        delta = cur_ok - last_ok
        last_ok = cur_ok
        elapsed = time.time() - t0
        inst_rate = delta / 5
        avg_rate  = cur_ok / elapsed
        print(f'  [{concurrency:4d}并发] {int(elapsed):2d}s | 瞬时={inst_rate:5.1f}/s 均速={avg_rate:5.1f}/s | 累计OK={cur_ok}', flush=True)

    stop.set()
    elapsed = time.time() - t0
    with stat.lock:
        ok, att, f503, ferr = stat.ok, stat.attempts, stat.f503, stat.ferr
    avg   = ok / elapsed
    f503r = 100 * f503 / att if att else 0
    print(f'  ── 结束 并发={concurrency} 均速={avg:.1f}/s 503率={f503r:.0f}% ok={ok} att={att} ──', flush=True)
    time.sleep(8)  # 冷却让 Apple 限流恢复
    return avg

def main():
    # 使用已有 license.key，不重新生成
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')

    tiers = [500, 1000, 1500, 2000, 3000]
    print('=' * 70, flush=True)
    print(f'Web CREATE 极限探测  {datetime.datetime.now():%Y-%m-%d %H:%M}', flush=True)
    print(f'代理: iprocket  策略: 503 fast-fail  每档: 30s', flush=True)
    print('=' * 70, flush=True)

    results = []
    for c in tiers:
        print(f'\n▶ 档位 {c} 并发', flush=True)
        rate = run_tier(c, duration=30)
        results.append((c, rate))

    print('\n' + '=' * 70, flush=True)
    print('汇总:', flush=True)
    print(f'  {"并发":>6}  {"均速":>8}', flush=True)
    peak = 0
    for c, r in results:
        mark = ' ← 峰值' if r == max(x[1] for x in results) else ''
        print(f'  {c:6d}  {r:8.1f}/s{mark}', flush=True)
        peak = max(peak, r)
    print(f'\n单账号(iprocket)实测天花板: {peak:.1f}/s', flush=True)
    print('=' * 70, flush=True)

if __name__ == '__main__':
    main()
