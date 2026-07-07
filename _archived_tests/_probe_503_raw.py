#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓取Apple验证503的完整响应:状态+响应头+body。
直接读Apple的限流信号(Retry-After / X-RateLimit / b3 / 具体错误码),
而不是从吞吐反推。"""
import os, sys, time, threading, uuid, json
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')
import check_appleid_create as eng

PROXY_RAW = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'

captured = []
lock = threading.Lock()

def worker(stop):
    tag = f'C{uuid.uuid4().hex[:6]}'
    pb = eng.parse_proxy(PROXY_RAW)
    apple = eng.AppleIDSession(eng._apply_sticky_proxy(pb, tag), max_uses=300)
    while not stop.is_set() and len(captured) < 8:
        if not apple.ready or apple.expired:
            ok, _ = eng.init_session(apple, verbose=False)
            if not ok:
                apple.reset(); continue
        em = f'p_{uuid.uuid4().hex[:10]}@example.com'
        # 直接手动发验证请求,抓原始响应
        try:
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
            r = apple.session.post(eng.VALIDATION_URL, headers=headers, json=payload,
                                   proxies=apple.proxies(), timeout=12)
            apple.uses += 1
            if r.status_code == 503 or r.status_code == 429:
                with lock:
                    if len(captured) < 8:
                        captured.append({
                            'code': r.status_code,
                            'headers': dict(r.headers),
                            'body': r.text[:800],
                        })
            elif r.status_code in (200,400,409):
                apple.refresh_from_response(r)
        except Exception:
            apple.reset()

def main():
    import license_guard, keygen
    lic=os.path.join(r'C:\Users\Administrator\Desktop\id检查','license.key')
    with open(lic,'w',encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')

    print('高并发触发503, 抓取原始响应...')
    stop=threading.Event()
    ths=[threading.Thread(target=worker,args=(stop,),daemon=True) for _ in range(300)]
    for t in ths: t.start()
    t0=time.time()
    while len(captured) < 6 and time.time()-t0 < 40:
        time.sleep(1)
    stop.set()
    time.sleep(2)

    print('=' * 72)
    print(f'抓到 {len(captured)} 个限流响应')
    print('=' * 72)
    for i, c in enumerate(captured[:3]):
        print(f'\n--- 样本{i+1}: HTTP {c["code"]} ---')
        print('关键响应头:')
        for k, v in c['headers'].items():
            kl = k.lower()
            if any(x in kl for x in ['retry','rate','limit','ratelimit','x-','b3','apple','remaining','reset','server','via','cf-','age']):
                print(f'   {k}: {v}')
        print(f'body前300字: {c["body"][:300]}')

if __name__ == '__main__':
    main()
