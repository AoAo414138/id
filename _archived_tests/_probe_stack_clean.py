#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""决定性:干净换IP(每IP2次,0%503)策略下,多账号的新鲜IP供给能否叠加。
若2账号≈2×单账号 → 新鲜IP供给可叠加 → 单机堆账号破500可行。"""
import os, sys, time, threading, uuid, multiprocessing as mp
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')

ACCTS=[
    'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630',
    'unlimited.iprocket.io:12000:USERpcVTjw-zone-custom:5DZ7S6',
]

def proc_run(proxy_raw, concurrency, duration, uses_per_ip, q, pid):
    import check_appleid_create as eng
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')
    st={'ok':0,'att':0,'f503':0,'initfail':0}; lk=threading.Lock(); stop=threading.Event()
    pb=eng.parse_proxy(proxy_raw)
    def dv(apple,em):
        h={**eng.build_browser_headers(),'Accept':'application/json','Content-Type':'application/json',
           'Origin':'https://appleid.apple.com','Referer':'https://appleid.apple.com/account','X-Requested-With':'XMLHttpRequest'}
        if apple.session_id: h['X-Apple-ID-Session-Id']=apple.session_id
        if apple.scnt: h['scnt']=apple.scnt
        if apple.hc_solution: h['X-Apple-HC']=apple.hc_solution
        p={"account":{"name":em,"person":{"name":{"firstName":"T","lastName":"U"},"birthday":"1990-01-15"}}}
        return apple.session.post(eng.VALIDATION_URL,headers=h,json=p,proxies=apple.proxies(),timeout=10)
    def w(idx):
        while not stop.is_set():
            tag=f'{pid}_{idx}_{uuid.uuid4().hex[:5]}'
            apple=eng.AppleIDSession(eng._apply_sticky_proxy(pb,tag),max_uses=99)
            ok,_=eng.init_session(apple,verbose=False)
            if not ok:
                with lk: st['initfail']+=1
                apple.reset(); continue
            used=0
            while used<uses_per_ip and not stop.is_set():
                with lk: st['att']+=1
                try:
                    r=dv(apple,f'x_{uuid.uuid4().hex[:9]}@example.com'); code=r.status_code
                except Exception: code=-1
                if code in (200,400,409):
                    with lk: st['ok']+=1
                    apple.refresh_from_response(r); used+=1
                elif code==503:
                    with lk: st['f503']+=1; break
                else: break
            apple.reset()
    ths=[threading.Thread(target=w,args=(i,),daemon=True) for i in range(concurrency)]
    t0=time.time()
    for t in ths: t.start()
    time.sleep(duration); stop.set()
    st['rate']=st['ok']/(time.time()-t0)
    q.put((pid,st))

def run(accts, conc, dur, label):
    q=mp.Queue()
    procs=[mp.Process(target=proc_run,args=(accts[i],conc,dur,2,q,i)) for i in range(len(accts))]
    for p in procs: p.start()
    res=[q.get() for _ in procs]; res.sort()
    for p in procs: p.join()
    total=sum(r['rate'] for _,r in res)
    print(f'[{label}] 总吞吐={total:.1f}/s')
    for pid,r in res:
        print(f'    账号{pid}: {r["rate"]:.1f}/s (init失败{r["initfail"]} 503={r["f503"]})')
    time.sleep(5); return total

def main():
    import license_guard, keygen
    lic=os.path.join(r'C:\Users\Administrator\Desktop\id检查','license.key')
    with open(lic,'w',encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    print('='*66); print('干净换IP策略下: 多账号新鲜IP供给能否叠加'); print('='*66)
    run([ACCTS[0]], 400, 22, '单账号bestgo')
    run(ACCTS, 400, 22, '双账号(bestgo+iprocket)')

if __name__=='__main__':
    main()
