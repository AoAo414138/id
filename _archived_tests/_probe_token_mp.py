#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""多进程纯令牌探针：绕过单进程线程瓶颈，测高IP数下令牌速率能否继续涨。"""
import os, sys, time, threading, uuid, multiprocessing as mp
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')

PROXY_RAW = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'

def proc_worker(ips_per_proc, duration, ret_queue, proc_id):
    import check_appleid_create as eng
    import license_guard, keygen
    lic = os.path.join(r'C:\Users\Administrator\Desktop\id检查', 'license.key')
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')

    st = {'ok': 0, 'f503': 0, 'fo': 0}
    lk = threading.Lock()
    stop = threading.Event()
    proxy_base = eng.parse_proxy(PROXY_RAW)

    def w(idx):
        tag = f'P{proc_id}T{idx:04d}_{uuid.uuid4().hex[:4]}'
        while not stop.is_set():
            apple = eng.AppleIDSession(eng._apply_sticky_proxy(proxy_base, tag), max_uses=300)
            try:
                ok, reason = eng.init_session(apple, verbose=False)
                with lk:
                    if ok: st['ok'] += 1
                    elif '503' in str(reason): st['f503'] += 1
                    else: st['fo'] += 1
            except Exception:
                with lk: st['fo'] += 1
            finally:
                try: apple.reset()
                except: pass

    ths = [threading.Thread(target=w, args=(i,), daemon=True) for i in range(ips_per_proc)]
    for t in ths: t.start()
    time.sleep(duration)
    stop.set()
    ret_queue.put(st)

def run(total_ips, num_procs, duration=18):
    ips_per = total_ips // num_procs
    q = mp.Queue()
    procs = [mp.Process(target=proc_worker, args=(ips_per, duration, q, pid)) for pid in range(num_procs)]
    t0 = time.time()
    for p in procs: p.start()
    agg = {'ok': 0, 'f503': 0, 'fo': 0}
    for _ in procs:
        s = q.get()
        for k in agg: agg[k] += s[k]
    for p in procs: p.join()
    elapsed = time.time() - t0
    rate = agg['ok'] / elapsed
    total = sum(agg.values())
    print(f'  IP={total_ips:4d}({num_procs}进程) | 令牌速率={rate:6.1f}/s | '
          f'ok{agg["ok"]:4d} 503封{agg["f503"]:4d} 其他{agg["fo"]:3d} | '
          f'503率={100*agg["f503"]/total if total else 0:.0f}%')
    time.sleep(3)
    return rate

def main():
    import license_guard, keygen
    lic = os.path.join(r'C:\Users\Administrator\Desktop\id检查', 'license.key')
    with open(lic, 'w', encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    print('=' * 70)
    print('多进程令牌探针: 高IP数下令牌速率能否突破单进程67/s上限?')
    print('=' * 70)
    run(200, 4, 18)
    run(400, 8, 18)
    run(600, 10, 18)
    run(800, 10, 18)

if __name__ == '__main__':
    main()
