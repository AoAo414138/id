#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从Apple真实响应判定后端分桶:打印200和503的【完整】原始响应头,一字不漏。
不grep、不猜,直接看Apple返回了什么。"""
import os, sys, time, threading, uuid
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')
import check_appleid_create as eng

PROXY_RAW = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'

got_200 = []
got_503 = []
lock = threading.Lock()

def do_validate(apple, em):
    headers = {
        **eng.build_browser_headers(),
        'Accept': 'application/json',
        'Content-Type': 'application/json',
        'Origin': 'https://appleid.apple.com',
        'Referer': 'https://appleid.apple.com/account',
        'X-Requested-With': 'XMLHttpRequest',
    }
    if apple.session_id: headers['X-Apple-ID-Session-Id'] = apple.session_id
    if apple.scnt: headers['scnt'] = apple.scnt
    if apple.hc_solution: headers['X-Apple-HC'] = apple.hc_solution
    payload = {"account":{"name":em,"person":{"name":{"firstName":"Test","lastName":"User"},"birthday":"1990-01-15"}}}
    return apple.session.post(eng.VALIDATION_URL, headers=headers, json=payload,
                             proxies=apple.proxies(), timeout=12)

def worker(stop):
    tag=f'H{uuid.uuid4().hex[:6]}'
    pb=eng.parse_proxy(PROXY_RAW)
    apple=eng.AppleIDSession(eng._apply_sticky_proxy(pb,tag),max_uses=300)
    while not stop.is_set() and (len(got_200)<3 or len(got_503)<3):
        if not apple.ready or apple.expired:
            ok,_=eng.init_session(apple,verbose=False)
            if not ok: apple.reset(); continue
        try:
            r=do_validate(apple, f'p_{uuid.uuid4().hex[:10]}@example.com')
            apple.uses+=1
            if r.status_code in (200,400,409):
                with lock:
                    if len(got_200)<3: got_200.append(dict(r.headers))
                apple.refresh_from_response(r)
            elif r.status_code in (503,429,502):
                with lock:
                    if len(got_503)<3: got_503.append((r.status_code, dict(r.headers)))
        except Exception:
            apple.reset()

def main():
    import license_guard, keygen
    lic=os.path.join(r'C:\Users\Administrator\Desktop\id检查','license.key')
    with open(lic,'w',encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')
    print('VALIDATION_URL =', eng.VALIDATION_URL)
    print('抓取中(并发200)...')
    stop=threading.Event()
    ths=[threading.Thread(target=worker,args=(stop,),daemon=True) for _ in range(200)]
    for t in ths: t.start()
    t0=time.time()
    while (len(got_200)<3 or len(got_503)<3) and time.time()-t0<45:
        time.sleep(1)
    stop.set(); time.sleep(2)

    print('\n' + '='*72)
    print('=== 200 成功响应 完整头 ===')
    for i,h in enumerate(got_200[:2]):
        print(f'\n--- 200 样本{i+1} ---')
        for k,v in h.items(): print(f'  {k}: {v}')
    print('\n' + '='*72)
    print('=== 503 卸载响应 完整头 ===')
    for i,(code,h) in enumerate(got_503[:2]):
        print(f'\n--- {code} 样本{i+1} ---')
        for k,v in h.items(): print(f'  {k}: {v}')

if __name__ == '__main__':
    main()
