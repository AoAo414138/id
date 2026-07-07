#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""决定性测试:~1000连接墙是单进程内部 还是 机器/代理级?
多进程各开800并发快速换连接,看总在途能否突破1130、总吞吐能否破100。"""
import os, sys, time, threading, uuid, multiprocessing as mp
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')

PROXY_RAW = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'

def proc_run(concurrency, duration, q, pid):
    import check_appleid_create as eng
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')
    st = {'ok': 0, 'att': 0, 'f503': 0, 'inflight': 0, 'peak': 0}
    lk = threading.Lock()
    stop = threading.Event()
    pb = eng.parse_proxy(PROXY_RAW)

    def w(idx):
        tag = f'P{pid}F{idx:04d}_{uuid.uuid4().hex[:4]}'
        apple = eng.AppleIDSession(eng._apply_sticky_proxy(pb, tag), max_uses=300)
        while not stop.is_set():
            if not apple.ready or apple.expired:
                ok, _ = eng.init_session(apple, verbose=False)
                if not ok:
                    apple.reset(); continue
            em = f'p_{uuid.uuid4().hex[:10]}@example.com'
            with lk:
                st['att'] += 1; st['inflight'] += 1
                st['peak'] = max(st['peak'], st['inflight'])
            try:
                r = eng.validate_email(apple, em, verbose=False)
                code = r.get('http_code', 0)
            except Exception:
                code = -1
            finally:
                with lk: st['inflight'] -= 1
            if code in (200, 400, 409):
                with lk: st['ok'] += 1
            elif code == 503:
                with lk: st['f503'] += 1
                apple.reset()

    ths = [threading.Thread(target=w, args=(i,), daemon=True) for i in range(concurrency)]
    t0 = time.time()
    for t in ths: t.start()
    time.sleep(duration)
    stop.set()
    el = time.time() - t0
    st['rate'] = st['ok'] / el
    q.put(st)

def run(num_procs, conc_per, duration=22):
    q = mp.Queue()
    procs = [mp.Process(target=proc_run, args=(conc_per, duration, q, i)) for i in range(num_procs)]
    t0 = time.time()
    for p in procs: p.start()
    results = [q.get() for _ in procs]
    for p in procs: p.join()
    total_rate = sum(r['rate'] for r in results)
    total_peak = sum(r['peak'] for r in results)
    total_att = sum(r['att'] for r in results)
    total_503 = sum(r['f503'] for r in results)
    f503r = 100 * total_503 / total_att if total_att else 0
    print(f'  {num_procs}进程×{conc_per} | 总吞吐={total_rate:6.1f}/s | 总峰值在途={total_peak:4d} | 503率={f503r:.0f}%')
    for i, r in enumerate(results):
        print(f'      进程{i}: {r["rate"]:.1f}/s 在途峰{r["peak"]}')
    time.sleep(5)

def main():
    import license_guard, keygen
    lic = os.path.join(r'C:\Users\Administrator\Desktop\id检查', 'license.key')
    with open(lic, 'w', encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    print('=' * 72)
    print('决定性测试: 1000连接墙是单进程内部 还是 机器/代理级?')
    print('单进程800并发≈70/s在途873 → 若多进程总在途>1130则墙是单进程内部')
    print('=' * 72)
    run(1, 800, 22)
    run(2, 800, 22)
    run(4, 700, 22)

if __name__ == '__main__':
    main()
