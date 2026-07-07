#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""决定性测试:Apple验证限流是否按TLS指纹?
5个进程各用完全不同的指纹,同一账号,看能否叠加突破85/s。
叠加→单机多指纹=500可行;不叠加→更深层(行为指纹)"""
import os, sys, time, threading, uuid, multiprocessing as mp
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')

PROXY_RAW = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'
FINGERPRINTS = ['chrome131', 'edge101', 'safari180', 'firefox133', 'chrome99_android']

def proc_run(fingerprint, concurrency, duration, q, pid):
    # 关键:进程内全局覆盖 impersonate
    os.environ['APPLE_IMPERSONATE'] = fingerprint
    import check_appleid_create as eng
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')
    # 强制引擎用这个指纹
    eng._IMPERSONATE = fingerprint
    st = {'ok': 0, 'att': 0, 'f503': 0}
    lk = threading.Lock()
    stop = threading.Event()
    pb = eng.parse_proxy(PROXY_RAW)

    def w(idx):
        tag = f'{fingerprint[:4]}{pid}_{idx}_{uuid.uuid4().hex[:4]}'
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
    st['fp'] = fingerprint
    q.put((pid, st))

def run(fps, conc, duration, label):
    q = mp.Queue()
    procs = [mp.Process(target=proc_run, args=(fps[i], conc, duration, q, i))
             for i in range(len(fps))]
    for p in procs: p.start()
    res = [q.get() for _ in procs]
    for p in procs: p.join()
    res.sort()
    total = sum(r['rate'] for _, r in res)
    print(f'  [{label}] 合计={total:.1f}/s')
    for pid, r in res:
        f503 = 100*r['f503']/r['att'] if r['att'] else 0
        print(f'      {r["fp"]:18s}: {r["rate"]:.1f}/s (503率{f503:.0f}%)')
    time.sleep(5)
    return total

def main():
    import license_guard, keygen
    lic = os.path.join(r'C:\Users\Administrator\Desktop\id检查', 'license.key')
    with open(lic, 'w', encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    print('=' * 72)
    print('决定性测试: Apple验证限流是否按TLS指纹?')
    print('=' * 72)
    run([FINGERPRINTS[0]], 700, 22, '基线:单指纹chrome131')
    run(FINGERPRINTS[:2], 500, 22, '2种指纹')
    run(FINGERPRINTS, 400, 22, '5种指纹')

if __name__ == '__main__':
    main()
