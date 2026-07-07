#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""终极测试:Apple验证限流能否靠多个独立账号叠加?
2个独立进程,各用不同账号(bestgo/iprocket),快速失败验证。
合计~170-200 → 可叠加 → 单机5账号=500可行
合计~100     → Apple全局限 → 加账号无效"""
import os, sys, time, threading, uuid, multiprocessing as mp
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')

ACCOUNTS = [
    'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630',
    'unlimited.iprocket.io:12000:USERpcVTjw-zone-custom:5DZ7S6',
]

def proc_run(proxy_raw, concurrency, duration, q, pid):
    import check_appleid_create as eng
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')
    st = {'ok': 0, 'att': 0, 'f503': 0}
    lk = threading.Lock()
    stop = threading.Event()
    pb = eng.parse_proxy(proxy_raw)

    def w(idx):
        tag = f'A{pid}_{idx}_{uuid.uuid4().hex[:4]}'
        apple = eng.AppleIDSession(eng._apply_sticky_proxy(pb, tag), max_uses=300)
        while not stop.is_set():
            if not apple.ready or apple.expired:
                ok, _ = eng.init_session(apple, verbose=False)
                if not ok:
                    apple.reset(); continue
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

    ths = [threading.Thread(target=w, args=(i,), daemon=True) for i in range(concurrency)]
    t0 = time.time()
    for t in ths: t.start()
    time.sleep(duration)
    stop.set()
    st['rate'] = st['ok'] / (time.time() - t0)
    q.put((pid, st))

def run_combo(account_list, conc, duration, label):
    q = mp.Queue()
    procs = [mp.Process(target=proc_run, args=(account_list[i], conc, duration, q, i))
             for i in range(len(account_list))]
    for p in procs: p.start()
    res = [q.get() for _ in procs]
    for p in procs: p.join()
    res.sort()
    total = sum(r['rate'] for _, r in res)
    print(f'  [{label}] 合计={total:.1f}/s')
    for pid, r in res:
        f503 = 100*r['f503']/r['att'] if r['att'] else 0
        print(f'      账号{pid}: {r["rate"]:.1f}/s (503率{f503:.0f}%)')
    time.sleep(5)
    return total

def main():
    import license_guard, keygen
    lic = os.path.join(r'C:\Users\Administrator\Desktop\id检查', 'license.key')
    with open(lic, 'w', encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    print('=' * 72)
    print('终极测试: Apple验证限流能否靠独立账号叠加?')
    print('=' * 72)
    # 基线:单账号
    run_combo([ACCOUNTS[0]], 800, 22, '单账号bestgo')
    # 双账号叠加
    run_combo(ACCOUNTS, 800, 22, '双账号bestgo+iprocket')

if __name__ == '__main__':
    main()
