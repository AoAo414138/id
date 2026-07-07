#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
增强版多国并行吞吐测试：支持任意 region 组合，测出 500/s 路径。
用法: 运行时直接指定国家列表
"""
import os, sys, time, threading, uuid, multiprocessing as mp
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')

HOST = 'us.urp.bestgo.work:12000'
USER = 'USER242214-zone-custom'
PWD = 'a52630'

def proxy_for(country):
    return f'{HOST}:{USER}-country-{country}:{PWD}'

def proc_run(country, concurrency, duration, q, pid):
    import check_appleid_create as eng
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')
    st = {'ok': 0, 'att': 0, 'f503': 0, 'other': 0}
    lk = threading.Lock()
    stop = threading.Event()
    pb = eng.parse_proxy(proxy_for(country))

    def w(idx):
        tag = f'{country}{pid}_{idx}_{uuid.uuid4().hex[:4]}'
        apple = eng.AppleIDSession(eng._apply_sticky_proxy(pb, tag), max_uses=300)
        while not stop.is_set():
            if not apple.ready or apple.expired:
                ok, _ = eng.init_session(apple, verbose=False)
                if not ok:
                    apple.reset()
                    with lk: st['other'] += 1
                    continue
            em = f'p_{uuid.uuid4().hex[:10]}@example.com'
            with lk: st['att'] += 1
            try:
                r = eng.validate_email(apple, em, verbose=False)
                code = r.get('http_code', 0)
            except Exception:
                code = -1
            if code in (200, 400, 409):
                with lk: st['ok'] += 1
            elif code == 503:
                with lk: st['f503'] += 1
                apple.reset()
            else:
                with lk: st['other'] += 1

    ths = [threading.Thread(target=w, args=(i,), daemon=True) for i in range(concurrency)]
    t0 = time.time()
    for t in ths: t.start()
    time.sleep(duration)
    stop.set()
    st['rate'] = st['ok'] / (time.time() - t0)
    st['country'] = country
    q.put((pid, st))

def run_test(countries, conc, duration, label):
    q = mp.Queue()
    procs = [mp.Process(target=proc_run, args=(countries[i], conc, duration, q, i))
             for i in range(len(countries))]
    for p in procs: p.start()
    res = [q.get() for _ in procs]
    for p in procs: p.join()
    res.sort()
    total = sum(r['rate'] for _, r in res)
    print(f'\n[{label}] 总吞吐={total:.1f}/s')
    for pid, r in res:
        f503 = 100 * r['f503'] / r['att'] if r['att'] else 0
        print(f'    {r["country"]:4s}: {r["rate"]:5.1f}/s (503率{f503:.0f}% ok={r["ok"]})')
    time.sleep(6)
    return total

def main():
    # license.key 已由 exe 生成，直接使用
    print('='*70)
    print('增强版多国并行吞吐测试 — 目标: 500/s')
    print('='*70)

    # 测试1: 已知有效区域（基线）
    total1 = run_test(['US', 'GB', 'DE', 'JP', 'CA'], 400, 22, '5国(已知有效)')

    # 测试2: 尝试加 AU
    total2 = run_test(['US', 'GB', 'DE', 'JP', 'CA', 'AU'], 333, 22, '6国(+AU)')

    # 测试3: 尝试加 FR
    total3 = run_test(['US', 'GB', 'DE', 'JP', 'CA', 'AU', 'FR'], 285, 22, '7国(+FR)')

    # 测试4: 尝试加 BR
    total4 = run_test(['US', 'GB', 'DE', 'JP', 'CA', 'AU', 'FR', 'BR'], 250, 22, '8国(+BR)')

    print('\n' + '='*70)
    print('速度汇总')
    print('='*70)
    print(f'  5国: {total1:.1f}/s')
    print(f'  6国: {total2:.1f}/s')
    print(f'  7国: {total3:.1f}/s')
    print(f'  8国: {total4:.1f}/s')
    best = max(total1, total2, total3, total4)
    best_label = ['', '5国', '6国', '7国', '8国'][[total1,total2,total3,total4].index(best)]
    print(f'\n  最高: {best:.1f}/s ({best_label})')
    if best >= 500:
        print(f'  🎯 达成 500/s 目标!')
    else:
        print(f'  距目标还差 {500-best:.1f}/s, 需要更多 region')

if __name__ == '__main__':
    main()
