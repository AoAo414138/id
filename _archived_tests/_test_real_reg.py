#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
真实已注册邮箱测试 - 验证准确率和实际吞吐
从 新建文件夹(4)/AppleID批量检测结果.txt 取 100 个已知已注册邮箱
测试: 1) 准确率  2) 实际吞吐  3) 503率
"""
import os, sys, time, threading, json, hashlib, datetime
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')
try: sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except: pass

from curl_cffi import requests as rq

PROXY_BASE = 'unlimited.iprocket.io:12000:USERpcVTjw-zone-custom:5DZ7S6'
ACCOUNT_URL  = 'https://account.apple.com/account'
VALIDATE_URL = 'https://account.apple.com/account/create/validation/appleid'

def sticky_proxy(tag):
    h,p,u,pw = PROXY_BASE.split(':')
    return f'http://{u}-session-{tag}:{pw}@{h}:{p}'

def solve_hc(bits, chal):
    if not bits or not chal: return ''
    prefix = f'1:{bits}:{chal}:'
    for i in range(10_000_000):
        t = prefix + str(i)
        h = hashlib.sha1(t.encode()).digest()
        n = bits // 8; r = bits % 8
        if all(b==0 for b in h[:n]) and (r==0 or (h[n]>>(8-r))==0):
            return t
    return ''

class Result:
    def __init__(self):
        self.total = 0; self.reg = 0; self.unreg = 0; self.err = 0
        self.f503 = 0; self.lock = threading.Lock()
        self.t0 = time.time()

def worker(emails, res, stop):
    import uuid
    tag = uuid.uuid4().hex[:8]
    px = {'http': sticky_proxy(tag), 'https': sticky_proxy(tag)}
    sess = rq.Session(impersonate='chrome')
    sid = scnt = hc = ''
    uses = 0; max_uses = 80

    while not stop.is_set():
        try: em = emails.get_nowait()
        except: break

        if not sid or uses >= max_uses:
            # init
            try:
                r = sess.get(ACCOUNT_URL, headers={'Accept':'text/html','Accept-Language':'en-US',
                    'Origin':'https://account.apple.com','Referer':'https://account.apple.com/account'},
                    proxies=px, timeout=15, stream=True)
                if r.status_code != 200:
                    with res.lock: res.err += 1; res.total += 1
                    continue
                sid = r.headers.get('X-Apple-ID-Session-Id','')
                scnt = r.headers.get('scnt','')
                hcb = int(r.headers.get('X-Apple-HC-Bits','0') or '0')
                hcc = r.headers.get('X-Apple-HC-Challenge','')
                try: r.close()
                except: pass
                if not sid or not scnt:
                    with res.lock: res.err += 1; res.total += 1
                    continue
                hc = solve_hc(hcb, hcc)
                uses = 0
            except Exception:
                with res.lock: res.err += 1; res.total += 1
                continue

        # validate
        hdrs = {
            'Accept':'application/json','Content-Type':'application/json',
            'Origin':'https://account.apple.com','Referer':'https://account.apple.com/account',
            'Sec-Fetch-Dest':'empty','Sec-Fetch-Mode':'cors','Sec-Fetch-Site':'same-origin',
            'X-Requested-With':'XMLHttpRequest',
            'X-Apple-ID-Session-Id': sid, 'scnt': scnt,
        }
        if hc: hdrs['X-Apple-HC'] = hc
        body = json.dumps({'account':{'name':em,'person':{'name':{'firstName':'John','lastName':'Doe'},'birthday':'1985-03-20'}}})
        try:
            r2 = sess.post(VALIDATE_URL, data=body, headers=hdrs, proxies=px, timeout=12)
            uses += 1
            with res.lock: res.total += 1
            if r2.status_code == 503:
                with res.lock: res.f503 += 1
                sid = ''; continue
            if r2.status_code in (200,400,409):
                txt = r2.text.lower()
                if 'alreadyused' in txt or 'not available' in txt or 'already' in txt:
                    with res.lock: res.reg += 1
                else:
                    with res.lock: res.unreg += 1
            else:
                with res.lock: res.err += 1
        except Exception:
            with res.lock: res.err += 1

def main():
    # 读取邮箱
    src = r'C:\Users\Administrator\Desktop\新建文件夹 (4)\AppleID批量检测结果.txt'
    with open(src, encoding='utf-8', errors='ignore') as f:
        lines = [l.strip().split(':')[0] for l in f if '@' in l]
    test_emails = lines[:500]  # 取前500个
    print(f'加载 {len(test_emails)} 个已知已注册邮箱')

    import queue
    q = queue.Queue()
    for e in test_emails: q.put(e)

    res = Result(); stop = threading.Event()
    concurrency = 500  # 最优并发（之前极限测试的最优点）
    ths = [threading.Thread(target=worker, args=(q,res,stop), daemon=True) for _ in range(concurrency)]
    t0 = time.time()
    for t in ths: t.start()

    # 实时进度
    while not q.empty():
        time.sleep(2)
        with res.lock:
            done = res.total
        el = time.time() - t0
        rate = done / el if el > 0 else 0
        print(f'  [{int(el):3d}s] 完成={done}/{len(test_emails)} 速率={rate:.1f}/s', flush=True)

    for t in ths: t.join(timeout=30)
    stop.set()
    el = time.time() - t0

    print('\n' + '='*60)
    print('测试结果 (500个已知已注册邮箱)')
    print('='*60)
    print(f'总耗时: {el:.1f}s')
    print(f'平均吞吐: {res.total/el:.1f}/s')
    print(f'总检测: {res.total}')
    print(f'  判定为已注册: {res.reg} ({100*res.reg/res.total if res.total else 0:.1f}%)')
    print(f'  判定为未注册: {res.unreg} ({100*res.unreg/res.total if res.total else 0:.1f}%)')
    print(f'  错误/超时:    {res.err}')
    print(f'503 限流次数: {res.f503}')
    print('='*60)
    if res.total > 0:
        acc = 100 * res.reg / res.total
        print(f'\n准确率: {acc:.1f}% (期望100%都是已注册)')
        if acc < 95:
            print('⚠️  准确率偏低，检查判定逻辑或邮箱数据质量')

if __name__ == '__main__':
    main()
