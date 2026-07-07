#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按Apple当前规则优化:每IP只用N次就主动换新IP,绝不在死IP上等待。
测吞吐上限 —— 验证"最大化新鲜IP供给"的策略。"""
import os, sys, time, threading, uuid, multiprocessing as mp
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')

PROXY_RAW='us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'

def proc_run(uses_per_ip, concurrency, duration, q, pid):
    import check_appleid_create as eng
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')
    st={'ok':0,'att':0,'f503':0}; lk=threading.Lock(); stop=threading.Event()
    pb=eng.parse_proxy(PROXY_RAW)
    def do_validate(apple,em):
        h={**eng.build_browser_headers(),'Accept':'application/json','Content-Type':'application/json',
           'Origin':'https://appleid.apple.com','Referer':'https://appleid.apple.com/account','X-Requested-With':'XMLHttpRequest'}
        if apple.session_id: h['X-Apple-ID-Session-Id']=apple.session_id
        if apple.scnt: h['scnt']=apple.scnt
        if apple.hc_solution: h['X-Apple-HC']=apple.hc_solution
        p={"account":{"name":em,"person":{"name":{"firstName":"Test","lastName":"User"},"birthday":"1990-01-15"}}}
        return apple.session.post(eng.VALIDATION_URL,headers=h,json=p,proxies=apple.proxies(),timeout=10)
    def w(idx):
        while not stop.is_set():
            tag=f'{pid}_{idx}_{uuid.uuid4().hex[:5]}'
            apple=eng.AppleIDSession(eng._apply_sticky_proxy(pb,tag),max_uses=99)
            ok,_=eng.init_session(apple,verbose=False)
            if not ok:
                apple.reset(); continue
            used=0
            while used<uses_per_ip and not stop.is_set():
                with lk: st['att']+=1
                try:
                    r=do_validate(apple,f'x_{uuid.uuid4().hex[:9]}@example.com')
                    code=r.status_code
                except Exception:
                    code=-1
                if code in (200,400,409):
                    with lk: st['ok']+=1
                    apple.refresh_from_response(r); used+=1
                elif code==503:
                    with lk: st['f503']+=1
                    break  # 死IP立刻弃,换新
                else:
                    break
            apple.reset()  # 主动换新IP
    ths=[threading.Thread(target=w,args=(i,),daemon=True) for i in range(concurrency)]
    t0=time.time()
    for t in ths: t.start()
    time.sleep(duration); stop.set()
    st['rate']=st['ok']/(time.time()-t0)
    q.put((pid,st))

def run(uses, nprocs, conc, dur, label):
    q=mp.Queue()
    procs=[mp.Process(target=proc_run,args=(uses,conc,dur,q,i)) for i in range(nprocs)]
    for p in procs: p.start()
    res=[q.get() for _ in procs]
    for p in procs: p.join()
    total=sum(r['rate'] for _,r in res)
    att=sum(r['att'] for _,r in res); f503=sum(r['f503'] for _,r in res)
    print(f'[{label}] 总吞吐={total:.1f}/s (每IP用{uses}次, {nprocs}进程×{conc}, 503率{100*f503/att if att else 0:.0f}%)')
    time.sleep(5); return total

def main():
    import license_guard, keygen
    lic=os.path.join(r'C:\Users\Administrator\Desktop\id检查','license.key')
    with open(lic,'w',encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    print('='*66); print('新鲜IP供给最大化: 每IP用2次即换, 多进程拉满'); print('='*66)
    run(2, 1, 400, 22, '1进程×400')
    run(2, 3, 400, 22, '3进程×400')
    run(2, 6, 300, 22, '6进程×300')

if __name__=='__main__':
    main()
