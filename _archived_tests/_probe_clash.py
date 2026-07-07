#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""测试:经Clash节点(不走住宅代理)直连Apple验证能跑多少/s。
若单Clash节点能拿~90/s,且多节点可叠加 → 单机挂N个Clash节点=N×90。"""
import os, sys, time, threading, uuid
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')
import check_appleid_create as eng

CLASH = 'http://127.0.0.1:7897'  # Clash HTTP代理

class Stat:
    def __init__(self):
        self.ok=0; self.att=0; self.f503=0; self.other=0
        self.lock=threading.Lock()

def worker(stat, stop):
    apple = eng.AppleIDSession(CLASH, max_uses=300)
    while not stop.is_set():
        if not apple.ready or apple.expired:
            ok, reason = eng.init_session(apple, verbose=False)
            if not ok:
                apple.reset();
                with stat.lock: stat.other += 1
                continue
        em = f'p_{uuid.uuid4().hex[:10]}@example.com'
        with stat.lock: stat.att += 1
        try:
            r = eng.validate_email(apple, em, verbose=False)
            code = r.get('http_code', 0)
        except Exception:
            code = -1
        if code in (200,400,409):
            with stat.lock: stat.ok += 1
        elif code == 503:
            with stat.lock: stat.f503 += 1
        else:
            with stat.lock: stat.other += 1

def run(conc, duration=20):
    stat=Stat(); stop=threading.Event()
    ths=[threading.Thread(target=worker,args=(stat,stop),daemon=True) for _ in range(conc)]
    t0=time.time()
    for t in ths: t.start()
    time.sleep(duration)
    stop.set()
    el=time.time()-t0
    rate=stat.ok/el
    f503=100*stat.f503/stat.att if stat.att else 0
    print(f'  并发={conc:4d} | 吞吐={rate:6.1f}/s | ok={stat.ok} 503率={f503:.0f}% 其他={stat.other}')
    time.sleep(4)
    return rate

def main():
    import license_guard, keygen
    lic=os.path.join(r'C:\Users\Administrator\Desktop\id检查','license.key')
    with open(lic,'w',encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')
    # 先确认经Clash能通Apple
    apple=eng.AppleIDSession(CLASH,max_uses=300)
    ok,reason=eng.init_session(apple,verbose=False)
    print(f'Clash直连Apple init: {"成功" if ok else "失败:"+str(reason)}')
    if not ok:
        print('经Clash无法init,可能Clash规则未放行Apple或节点不通')
        return
    print('=' * 72)
    print('经Clash节点直连Apple验证 吞吐测试')
    print('=' * 72)
    for c in [100, 300, 600]:
        run(c, 18)

if __name__ == '__main__':
    main()
