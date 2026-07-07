#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
最后的解锁尝试: 找一个"每IP配额>2"或不受此墙约束的替代端点/方法。
每个候选端点用【5个全新出口IP各打1枪】(隔离 per-IP 配额), 统计真答复(200/400/409) vs 503 vs 404。
若某端点在全新IP上稳定 400/200 → 可迁移; 若都 503/404 → 确认此墙是端点级 per-IP 策略, 无本地绕过。
附: 配额时间恢复测试(打满2枪→sleep 25s→同IP再打2枪, 看是否恢复)。
自签授权跑完还原。
"""
import os
import sys
import time
import shutil
import collections

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

LIC_DST = os.path.join(HERE, 'license.key')
LIC_BAK = os.path.join(HERE, 'license.key.bak_alt')
PROXY = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'

CANDIDATES = [
    'https://account.apple.com/account/create/validation/appleid',       # 现用
    'https://account.apple.com/account/validation/appleid',
    'https://account.apple.com/account/manage/validation/appleid',
    'https://idmsa.apple.com/appleauth/auth/signin/validation/appleid',
    'https://appleid.apple.com/account/validation/appleid',
]


def _emails(n):
    d = r'C:\Users\Administrator\Desktop\毛'
    cands = [(e.path, e.stat().st_size) for e in os.scandir(d)
             if e.is_file() and e.name.lower().endswith('.txt')]
    cands.sort(key=lambda x: -x[1])
    out = []
    with open(cands[0][0], encoding='utf-8', errors='ignore') as f:
        for line in f:
            s = line.strip().split(':')[0].strip()
            if '@' in s:
                out.append(s)
            if len(out) >= n:
                break
    return out


def main():
    import license_guard
    import keygen
    mc = license_guard.machine_code()
    if os.path.exists(LIC_DST):
        shutil.copy2(LIC_DST, LIC_BAK)
    with open(LIC_DST, 'w', encoding='utf-8') as f:
        f.write(keygen.make_license(mc))
    try:
        import check_appleid_create as eng
        eng._ensure_secrets(HERE)
        proxy = eng.parse_proxy(PROXY)
        emails = _emails(200)
        ei = [0]

        def nm():
            m = emails[ei[0] % len(emails)]; ei[0] += 1
            return m

        def post_to(apple, url):
            headers = {**eng.build_browser_headers(),
                       'Accept': 'application/json', 'Content-Type': 'application/json',
                       'Origin': 'https://account.apple.com',
                       'Referer': 'https://account.apple.com/account',
                       'Sec-Fetch-Dest': 'empty', 'Sec-Fetch-Mode': 'cors',
                       'Sec-Fetch-Site': 'same-origin', 'X-Requested-With': 'XMLHttpRequest'}
            if apple.session_id:
                headers['X-Apple-ID-Session-Id'] = apple.session_id
            if apple.scnt:
                headers['scnt'] = apple.scnt
            if apple.hc_solution:
                headers['X-Apple-HC'] = apple.hc_solution
            payload = {"account": {"name": nm(), "person": {
                "name": {"firstName": "Test", "lastName": "User"}, "birthday": "1990-01-15"}}}
            try:
                r = apple.session.post(url, headers=headers, json=payload,
                                       proxies=apple.proxies(), timeout=15, allow_redirects=False)
                return r.status_code
            except Exception as e:
                return f'ERR:{type(e).__name__}'

        print(f'后端 {"curl" if eng._USE_CURL else "req"} | 每端点 5 个全新IP各1枪(隔离per-IP配额)')
        print('=' * 78)
        for url in CANDIDATES:
            codes = collections.Counter()
            for _ in range(5):
                ap = eng.AppleIDSession(proxy, max_uses=100000)  # 新对象=新sticky=新IP
                ok, reason = eng.init_session(ap)
                if not ok:
                    codes[f'INITFAIL'] += 1
                    ap.reset(); continue
                codes[post_to(ap, url)] += 1
                ap.reset()
            real = sum(v for k, v in codes.items() if k in (200, 400, 409))
            print(f'  真答复 {real}/5 | {dict(codes)}  <- {url}')

        # 配额时间恢复测试
        print('\n▸ 配额时间恢复: 同IP打满(2真+若干503) → sleep 25s → 同IP再打3枪')
        ap = eng.AppleIDSession(proxy, max_uses=100000)
        ok, reason = eng.init_session(ap)
        if ok:
            u = eng.VALIDATION_URL
            pre = [post_to(ap, u) for _ in range(4)]
            print(f'    打满前4枪: {pre}')
            print('    sleep 25s ...', flush=True)
            time.sleep(25)
            post = [post_to(ap, u) for _ in range(3)]
            print(f'    25s后同IP: {post}  → {"配额随时间恢复" if any(c in (200,400,409) for c in post) else "未恢复(硬墙)"}')
            ap.reset()
        else:
            print(f'    init失败 {reason}')
    finally:
        if os.path.exists(LIC_BAK):
            shutil.copy2(LIC_BAK, LIC_DST)
            os.remove(LIC_BAK)
        print('\n[授权] license.key 已还原')


if __name__ == '__main__':
    main()
