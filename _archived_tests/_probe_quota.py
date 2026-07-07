#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
决定性: 2次配额是 per-令牌 还是 per-IP? (决定修复设计)
  固定同一个出口IP(同一 sticky tag 不轮换), 连做 5 轮, 每轮 = 重新GET账号页拿【新令牌】 + 打3次validate。
  - 每轮前2枪都 400        → per-令牌: 新令牌即重置配额(同IP也行) → 修复=频繁换令牌, sticky IP 可留 → init 便宜
  - 仅第1轮400, 后续全503  → per-IP: 该IP被打到配额, 换令牌无用 → 修复=每2枪换IP(轮换代理)
再对照: 同一轮内第3枪503后, 立刻换新IP(新sticky)重新init, 看是否恢复400 → 佐证换IP能否解。
自签授权跑完还原。
"""
import os
import sys
import time
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

LIC_DST = os.path.join(HERE, 'license.key')
LIC_BAK = os.path.join(HERE, 'license.key.bak_q')
PROXY = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'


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
        emails = _emails(200)
        REAL = lambda c: c in (200, 400, 409)
        ei = [0]

        def nextmail():
            m = emails[ei[0] % len(emails)]; ei[0] += 1
            return m

        # 固定一个出口IP: 手工构造一个 sticky 代理URL, 全程不换
        fixed_tag = eng._rand_session_tag()
        fixed_proxy = eng._apply_sticky_proxy(eng.parse_proxy(PROXY), fixed_tag)
        print(f'固定出口IP代理(同一sticky tag 全程不换): ...-session-{fixed_tag}')
        print(f'端点: {eng.VALIDATION_URL}')
        print('=' * 78)

        # 用底层 session 直接操作, 绕开 reset() 的换tag逻辑, 保证同IP
        def fresh_token_same_ip(apple):
            """在同一IP上重新GET账号页拿新令牌(不换sticky tag)。"""
            # 复用 init_session 但它会 reset→换tag; 这里手工重建 session 但代理URL固定
            try:
                if apple.session is not None:
                    apple.session.close()
            except Exception:
                pass
            apple.session = eng._make_session(fixed_proxy)
            apple.session_id = None; apple.scnt = None
            apple.hc_bits = 0; apple.hc_challenge = ''; apple.hc_solution = ''; apple.uses = 0
            import warnings
            _nav = {**eng.build_browser_headers(),
                    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'}
            try:
                r = apple.session.get(eng.ACCOUNT_PAGE_URL, headers=_nav,
                                      proxies={'http': fixed_proxy, 'https': fixed_proxy},
                                      timeout=15, allow_redirects=True, stream=True)
                sid = r.headers.get('X-Apple-ID-Session-Id', '')
                scnt = r.headers.get('scnt', '')
                hb = int(r.headers.get('X-Apple-HC-Bits', '0') or '0')
                hc = r.headers.get('X-Apple-HC-Challenge', '')
                r.close()
                if not (sid and scnt):
                    return False
                apple.session_id = sid; apple.scnt = scnt
                apple.hc_bits = hb; apple.hc_challenge = hc
                apple.hc_solution = eng.solve_hashcash(hb, hc) if (hb and hc) else ''
                return True
            except Exception as e:
                print('   token GET err', type(e).__name__)
                return False

        apple = eng.AppleIDSession(fixed_proxy, max_uses=100000)
        apple.proxy_url = fixed_proxy  # 强制固定
        print('\n▸ 同一出口IP, 连做 5 轮 (每轮=新令牌 + 3枪validate)')
        for rnd in range(5):
            if not fresh_token_same_ip(apple):
                print(f'  轮{rnd+1}: 拿令牌失败'); continue
            codes = []
            for _ in range(3):
                res = eng.validate_email(apple, nextmail())
                codes.append(res.get('http_code', 0))
            marks = ''.join('O' if REAL(c) else 'x' for c in codes)
            print(f'  轮{rnd+1} (新令牌·同IP): {marks}  码={codes}')

        print('\n▸ 对照: 换全新IP(新sticky)重新init, 看是否恢复真答复')
        for rnd in range(3):
            ap2 = eng.AppleIDSession(eng.parse_proxy(PROXY), max_uses=100000)  # 每个新对象=新tag=新IP
            ok, reason = eng.init_session(ap2)
            if not ok:
                print(f'  换IP轮{rnd+1}: init失败 {reason}'); ap2.reset(); continue
            codes = []
            for _ in range(3):
                res = eng.validate_email(ap2, nextmail())
                codes.append(res.get('http_code', 0))
            ap2.reset()
            marks = ''.join('O' if REAL(c) else 'x' for c in codes)
            print(f'  换IP轮{rnd+1} (新IP+新令牌): {marks}  码={codes}')
    finally:
        if os.path.exists(LIC_BAK):
            shutil.copy2(LIC_BAK, LIC_DST)
            os.remove(LIC_BAK)
        print('\n[授权] license.key 已还原')


if __name__ == '__main__':
    main()
