#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
诊断版本 - 找出80% err的真实原因
"""
import os, sys, time, threading, json, hashlib, uuid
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

class Stats:
    def __init__(self):
        self.total = 0; self.reg = 0; self.unreg = 0
        self.f503 = 0
        # 详细错误分类
        self.err_status = {}  # {status_code: count}
        self.err_exception = 0
        self.err_no_keyword = 0  # 200/400/409但没有关键词
        self.lock = threading.Lock()

class Session:
    def __init__(self, tag):
        self.tag = tag
        self.proxy = sticky_proxy(tag)
        self.sess = None
        self.sid = ''; self.scnt = ''; self.hc = ''
        self.uses = 0; self.max_uses = 100

    def reset(self, new_tag=False):
        if new_tag:
            self.tag = uuid.uuid4().hex[:8]
            self.proxy = sticky_proxy(self.tag)
        if self.sess:
            try: self.sess.close()
            except: pass
        self.sess = None
        self.sid = self.scnt = self.hc = ''
        self.uses = 0

    def init(self):
        self.reset()
        self.sess = rq.Session(impersonate='chrome')
        try:
            r = self.sess.get(ACCOUNT_URL,
                headers={'Accept':'text/html','Accept-Language':'en-US',
                         'Origin':'https://account.apple.com',
                         'Referer':'https://account.apple.com/account'},
                proxies={'http': self.proxy, 'https': self.proxy},
                timeout=15, stream=True)
            if r.status_code != 200:
                self.reset(new_tag=True)
                return False
            self.sid  = r.headers.get('X-Apple-ID-Session-Id','')
            self.scnt = r.headers.get('scnt','')
            hcb = int(r.headers.get('X-Apple-HC-Bits','0') or '0')
            hcc = r.headers.get('X-Apple-HC-Challenge','')
            try: r.close()
            except: pass
            if not self.sid or not self.scnt:
                self.reset(new_tag=True)
                return False
            self.hc = solve_hc(hcb, hcc)
            self.uses = 0
            return True
        except Exception:
            self.reset(new_tag=True)
            return False

    def validate(self, email, stats):
        """返回: 'reg'|'unreg'|'503'|'err', 并记录详细错误"""
        hdrs = {
            'Accept':'application/json','Content-Type':'application/json',
            'Origin':'https://account.apple.com',
            'Referer':'https://account.apple.com/account',
            'Sec-Fetch-Dest':'empty','Sec-Fetch-Mode':'cors',
            'Sec-Fetch-Site':'same-origin','X-Requested-With':'XMLHttpRequest',
            'X-Apple-ID-Session-Id': self.sid, 'scnt': self.scnt,
        }
        if self.hc: hdrs['X-Apple-HC'] = self.hc
        body = json.dumps({'account':{'name':email,'person':{
            'name':{'firstName':'Test','lastName':'User'},'birthday':'1988-05-10'}}})
        try:
            r = self.sess.post(VALIDATE_URL, data=body, headers=hdrs,
                proxies={'http': self.proxy, 'https': self.proxy}, timeout=12)
            self.uses += 1
            status = r.status_code

            if status == 503:
                return '503'

            if status in (200,400,409):
                txt = r.text.lower()
                if 'alreadyused' in txt or 'not available' in txt or 'already' in txt:
                    return 'reg'
                else:
                    # 200/400/409但没有关键词
                    with stats.lock:
                        stats.err_no_keyword += 1
                    return 'unreg'

            # 其他status code
            with stats.lock:
                stats.err_status[status] = stats.err_status.get(status, 0) + 1
            return 'err'

        except Exception as e:
            with stats.lock:
                stats.err_exception += 1
            return 'err'

def worker(email_pool, pool_lock, stats, stop):
    s = Session(uuid.uuid4().hex[:8])
    email_idx = 0

    while not stop.is_set():
        with pool_lock:
            if not email_pool:
                break
            em = email_pool[email_idx % len(email_pool)]
            email_idx += 1

        # init (无限重试)
        while not s.sid or s.uses >= s.max_uses:
            if s.init():
                break
            time.sleep(0.05)

        # validate
        result = s.validate(em, stats)
        with stats.lock:
            stats.total += 1
            if result == 'reg':
                stats.reg += 1
            elif result == 'unreg':
                stats.unreg += 1
            elif result == '503':
                stats.f503 += 1
                s.reset(new_tag=True)

def main():
    src = r'C:\Users\Administrator\Desktop\新建文件夹 (4)\AppleID批量检测结果.txt'
    with open(src, encoding='utf-8', errors='ignore') as f:
        email_pool = [l.strip().split(':')[0] for l in f if '@' in l]

    print(f'邮箱池: {len(email_pool)} 个')
    print(f'诊断测试: 运行30秒，统计详细错误\n')

    pool_lock = threading.Lock()
    stats = Stats()
    stop = threading.Event()

    concurrency = 500
    ths = [threading.Thread(target=worker, args=(email_pool, pool_lock, stats, stop), daemon=True)
           for _ in range(concurrency)]

    t0 = time.time()
    for t in ths: t.start()

    time.sleep(30)
    stop.set()
    for t in ths: t.join(timeout=5)
    el = time.time() - t0

    print('\n' + '='*70)
    print('诊断结果')
    print('='*70)
    print(f'总检测: {stats.total}')
    print(f'吞吐:   {stats.total/el:.1f}/s')
    print(f'')
    print(f'判定分布:')
    print(f'  已注册(reg):    {stats.reg:6d} ({100*stats.reg/stats.total if stats.total else 0:5.1f}%)')
    print(f'  未注册(unreg):  {stats.unreg:6d} ({100*stats.unreg/stats.total if stats.total else 0:5.1f}%)')
    print(f'  503限流:        {stats.f503:6d} ({100*stats.f503/stats.total if stats.total else 0:5.1f}%)')
    err_total = stats.total - stats.reg - stats.unreg - stats.f503
    print(f'  错误(err):      {err_total:6d} ({100*err_total/stats.total if stats.total else 0:5.1f}%)')
    print(f'')
    print(f'错误详情:')
    print(f'  请求异常(超时/网络): {stats.err_exception}')
    print(f'  200/400/409无关键词:  {stats.err_no_keyword}')
    print(f'  其他status code:')
    for status, count in sorted(stats.err_status.items()):
        print(f'    HTTP {status}: {count}')
    print('='*70)

if __name__ == '__main__':
    main()
