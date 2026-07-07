#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
决定性: 替代端点 /account/validation/appleid (返200, 不受2次配额墙) 的响应体是否能区分【已注册/未注册】?
  - 若 200 体里对已注册邮箱含 accountName.alreadyUsed(或等价信号), 对未注册不含 → 可迁移, 治本回高速!
  - 若 200 恒空/只校验格式 → 无法判定注册, 不能用。
方法: 取若干邮箱, 每个用【全新IP+新令牌】同时打两个端点, 打印【完整响应体】人工比对语义。
  用现端点(create)的 400 判定做 ground-truth, 看 alt 端点 200 体是否携带同款信号。
自签授权跑完还原。
"""
import os
import sys
import json
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

LIC_DST = os.path.join(HERE, 'license.key')
LIC_BAK = os.path.join(HERE, 'license.key.bak_ab2')
PROXY = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'
CREATE = 'https://account.apple.com/account/create/validation/appleid'
ALT = 'https://account.apple.com/account/validation/appleid'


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
        emails = _emails(12)

        def hdrs(apple):
            h = {**eng.build_browser_headers(),
                 'Accept': 'application/json', 'Content-Type': 'application/json',
                 'Origin': 'https://account.apple.com',
                 'Referer': 'https://account.apple.com/account',
                 'Sec-Fetch-Dest': 'empty', 'Sec-Fetch-Mode': 'cors',
                 'Sec-Fetch-Site': 'same-origin', 'X-Requested-With': 'XMLHttpRequest'}
            if apple.session_id:
                h['X-Apple-ID-Session-Id'] = apple.session_id
            if apple.scnt:
                h['scnt'] = apple.scnt
            if apple.hc_solution:
                h['X-Apple-HC'] = apple.hc_solution
            return h

        def post(apple, url, email):
            payload = {"account": {"name": email, "person": {
                "name": {"firstName": "Test", "lastName": "User"}, "birthday": "1990-01-15"}}}
            try:
                r = apple.session.post(url, headers=hdrs(apple), json=payload,
                                       proxies=apple.proxies(), timeout=15, allow_redirects=False)
                return r.status_code, r.text[:400]
            except Exception as e:
                return f'ERR:{type(e).__name__}', ''

        print(f'CREATE={CREATE}\nALT   ={ALT}')
        print('=' * 90)
        for em in emails:
            # 每个端点各用全新IP+令牌(隔离配额), 各取该端点首枪(必在配额内)
            ap1 = eng.AppleIDSession(proxy, max_uses=100000)
            ok1, _ = eng.init_session(ap1)
            c_code, c_body = post(ap1, CREATE, em) if ok1 else ('INITFAIL', '')
            ap1.reset()

            ap2 = eng.AppleIDSession(proxy, max_uses=100000)
            ok2, _ = eng.init_session(ap2)
            a_code, a_body = post(ap2, ALT, em) if ok2 else ('INITFAIL', '')
            ap2.reset()

            print(f'\n■ {em}')
            print(f'  CREATE[{c_code}]: {c_body}')
            print(f'  ALT   [{a_code}]: {a_body}')
    finally:
        if os.path.exists(LIC_BAK):
            shutil.copy2(LIC_BAK, LIC_DST)
            os.remove(LIC_BAK)
        print('\n[授权] license.key 已还原')


if __name__ == '__main__':
    main()
