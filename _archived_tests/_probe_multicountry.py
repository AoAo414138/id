#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""决定性测试:锁不同国家出口并行跑Apple验证,看是否命中独立边缘容量。
总吞吐>90 → 不同区域独立后端池 → 单机多区域可破500。"""
import os, sys, time, threading, uuid, multiprocessing as mp
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')

HOST='us.urp.bestgo.work:12000'; USER='USER242214-zone-custom'; PWD='a52630'

def proxy_for(country):
    return f'{HOST}:{USER}-country-{country}:{PWD}'

def proc_run(country, concurrency, duration, q, pid):
    import check_appleid_create as eng
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')
    st={'ok':0,'att':0,'f503':0,'other':0}
    lk=threading.Lock(); stop=threading.Event()
    pb=eng.parse_proxy(proxy_for(country))

    def w(idx):
        tag=f'{country}{pid}_{idx}_{uuid.uuid4().hex[:4]}'
        apple=eng.AppleIDSession(eng._apply_sticky_proxy(pb,tag),max_uses=300)
        while not stop.is_set():
            if not apple.ready or apple.expired:
                ok,_=eng.init_session(apple,verbose=False)
                if not ok:
                    apple.reset()
                    with lk: st['other']+=1
                    continue
            em=f'p_{uuid.uuid4().hex[:10]}@example.com'
            with lk: st['att']+=1
            try:
                r=eng.validate_email(apple,em,verbose=False)
                code=r.get('http_code',0)
            except Exception:
                code=-1
            if code in (200,400,409):
                with lk: st['ok']+=1
            elif code==503:
                with lk: st['f503']+=1
                apple.reset()
            else:
                with lk: st['other']+=1

    ths=[threading.Thread(target=w,args=(i,),daemon=True) for i in range(concurrency)]
    t0=time.time()
    for t in ths: t.start()
    time.sleep(duration)
    stop.set()
    st['rate']=st['ok']/(time.time()-t0); st['country']=country
    q.put((pid,st))

def run(countries, conc, duration, label):
    q=mp.Queue()
    procs=[mp.Process(target=proc_run,args=(countries[i],conc,duration,q,i)) for i in range(len(countries))]
    for p in procs: p.start()
    res=[q.get() for _ in procs]
    for p in procs: p.join()
    res.sort()
    total=sum(r['rate'] for _,r in res)
    print(f'\n[{label}] 总吞吐={total:.1f}/s')
    for pid,r in res:
        f503=100*r['f503']/r['att'] if r['att'] else 0
        print(f'    {r["country"]}: {r["rate"]:5.1f}/s (503率{f503:.0f}% ok{r["ok"]})')
    time.sleep(6)
    return total

def main():
    import license_guard, keygen
    lic=os.path.join(r'C:\Users\Administrator\Desktop\id检查','license.key')
    with open(lic,'w',encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    print('='*70); print('决定性测试: 多国家出口并行 Apple验证'); print('='*70)
    run(['US'], 800, 22, '基线:仅US')
    run(['US','GB','DE','JP','CA'], 400, 22, '5国并行')

if __name__=='__main__':
    main()
