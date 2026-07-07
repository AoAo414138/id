#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Web CREATE 极限裸探针 — 不依赖 engine/license
直接调 Apple API，梯度并发 500→1000→1500→2000→3000，每档 30s
策略: 503 fast-fail(立刻丢会话换IP)
"""
import os, sys, time, threading, uuid, hashlib, struct, datetime, json
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

from curl_cffi import requests as rq

# ── 代理 (iprocket zone-custom sticky) ──
PROXY_BASE = 'unlimited.iprocket.io:12000:USERpcVTjw-zone-custom:5DZ7S6'

ACCOUNT_URL  = 'https://account.apple.com/account'
VALIDATE_URL = 'https://account.apple.com/account/create/validation/appleid'

NAV_HEADERS = {
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'en-US,en;q=0.9',
    'Accept-Encoding': 'gzip, deflate, br',
    'Origin': 'https://account.apple.com',
    'Referer': 'https://account.apple.com/account',
    'Sec-Fetch-Dest': 'document',
    'Sec-Fetch-Mode': 'navigate',
    'Sec-Fetch-Site': 'none',
    'Upgrade-Insecure-Requests': '1',
}

def sticky_proxy(tag):
    host, port, user, pw = PROXY_BASE.split(':')
    return f'http://{user}-session-{tag}:{pw}@{host}:{port}'

# ── 极简 HashCash solver ──
def solve_hashcash(bits: int, challenge: str) -> str:
    if not bits or not challenge:
        return ''
    prefix = f'1:{bits}:{challenge}:'
    counter = 0
    need = bits // 8
    rem  = bits % 8
    while True:
        token = prefix + str(counter)
        h = hashlib.sha1(token.encode()).digest()
        if h[0] == 0 and (need == 0 or all(b == 0 for b in h[1:need])):
            if rem == 0 or (h[need] >> (8 - rem)) == 0:
                return token
        counter += 1
        if counter > 10_000_000:
            return ''

class Session:
    def __init__(self, tag):
        self.tag = tag
        self.proxy = sticky_proxy(tag)
        self.sess = None
        self.sid  = ''
        self.scnt = ''
        self.hc   = ''
        self.uses = 0
        self.max_uses = 120

    def reset(self, new_tag=False):
        if new_tag:
            self.tag   = uuid.uuid4().hex[:8]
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
            r = self.sess.get(ACCOUNT_URL, headers=NAV_HEADERS,
                              proxies={'http': self.proxy, 'https': self.proxy},
                              timeout=15, stream=True)
            if r.status_code != 200:
                self.reset(new_tag=True); return False
            self.sid  = r.headers.get('X-Apple-ID-Session-Id', '')
            self.scnt = r.headers.get('scnt', '')
            hc_bits   = int(r.headers.get('X-Apple-HC-Bits', '0') or '0')
            hc_chal   = r.headers.get('X-Apple-HC-Challenge', '')
            try: r.close()
            except: pass
            if not self.sid or not self.scnt:
                self.reset(new_tag=True); return False
            self.hc   = solve_hashcash(hc_bits, hc_chal)
            self.uses = 0
            return True
        except Exception:
            self.reset(new_tag=True); return False

    def validate(self, email):
        """Returns: 'ok'|'503'|'err'"""
        hdrs = {
            'Accept': 'application/json',
            'Content-Type': 'application/json',
            'Origin': 'https://account.apple.com',
            'Referer': 'https://account.apple.com/account',
            'Sec-Fetch-Dest': 'empty',
            'Sec-Fetch-Mode': 'cors',
            'Sec-Fetch-Site': 'same-origin',
            'X-Requested-With': 'XMLHttpRequest',
            'X-Apple-ID-Session-Id': self.sid,
            'scnt': self.scnt,
        }
        if self.hc:
            hdrs['X-Apple-HC'] = self.hc
        body = json.dumps({
            'account': {
                'name': email,
                'person': {
                    'name': {'firstName': 'John', 'lastName': 'Smith'},
                    'birthday': '1988-06-15',
                },
            }
        })
        try:
            r = self.sess.post(VALIDATE_URL, data=body, headers=hdrs,
                               proxies={'http': self.proxy, 'https': self.proxy},
                               timeout=12)
            self.uses += 1
            if r.status_code in (200, 400, 409):
                return 'ok'
            if r.status_code == 503:
                return '503'
            return 'err'
        except Exception:
            return 'err'

# ── Worker ──
class Stat:
    def __init__(self):
        self.ok = self.f503 = self.ferr = self.att = 0
        self.lock = threading.Lock()

def worker(stat, stop):
    s = Session(uuid.uuid4().hex[:8])
    while not stop.is_set():
        if not s.sid or s.uses >= s.max_uses:
            if not s.init():
                time.sleep(0.2); continue
        em = f'p{uuid.uuid4().hex[:12]}@gmail.com'
        with stat.lock: stat.att += 1
        res = s.validate(em)
        if res == 'ok':
            with stat.lock: stat.ok += 1
        elif res == '503':
            with stat.lock: stat.f503 += 1
            s.reset(new_tag=True)   # fast-fail: 换IP
        else:
            with stat.lock: stat.ferr += 1
            s.reset(new_tag=True)

def run_tier(concurrency, duration=30):
    stat = Stat(); stop = threading.Event()
    ths  = [threading.Thread(target=worker, args=(stat, stop), daemon=True)
            for _ in range(concurrency)]
    t0 = time.time()
    for t in ths: t.start()

    prev_ok = 0
    for tick in range(duration // 5):
        time.sleep(5)
        with stat.lock:
            cur_ok, cur_503 = stat.ok, stat.f503
        inst = (cur_ok - prev_ok) / 5
        prev_ok = cur_ok
        el  = time.time() - t0
        avg = cur_ok / el
        print(f'  [{concurrency:4d}并发] {int(el):2d}s | 瞬时={inst:5.1f}/s 均速={avg:5.1f}/s 503={cur_503}', flush=True)

    stop.set()
    el = time.time() - t0
    with stat.lock:
        ok, att, f503 = stat.ok, stat.att, stat.f503
    avg   = ok / el
    f503r = 100 * f503 / att if att else 0
    print(f'  ─ 档位{concurrency} 结束: 均速={avg:.1f}/s 503率={f503r:.0f}% ok={ok}/{att} ─', flush=True)
    time.sleep(10)
    return avg

def main():
    tiers = [500, 1000, 1500, 2000, 3000]
    print('=' * 65, flush=True)
    print(f'Web CREATE 裸探针极限测试  {datetime.datetime.now():%H:%M}', flush=True)
    print(f'代理: iprocket  策略: 503 fast-fail  每档: 30s+10s冷却', flush=True)
    print('=' * 65, flush=True)
    results = []
    for c in tiers:
        print(f'\n▶ 档位 {c} 并发', flush=True)
        r = run_tier(c, 30)
        results.append((c, r))

    print('\n' + '=' * 65, flush=True)
    print('汇总', flush=True)
    peak = max(r for _, r in results)
    for c, r in results:
        mark = ' ◀ 峰值' if r == peak else ''
        print(f'  {c:5d}并发  {r:7.1f}/s{mark}', flush=True)
    print(f'\n单账号(iprocket)天花板: ≈{peak:.1f}/s', flush=True)
    print('=' * 65, flush=True)

if __name__ == '__main__':
    main()
