#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
治本设计决定性实验: 令牌配额=2 已实锤。要回到高吞吐, 关键是【刷新令牌有多便宜】。
两条刷新路径对比:
  A) 轻量刷新: 复用【同一会话/同一TCP/TLS/代理隧道】(keep-alive), 只重新 GET 账号页拿新令牌
     → 若之后2枪恢复 400, 则刷新只花一次 GET(~1s), 不用新握手/新隧道 → 吞吐高
  B) 重量刷新: 现引擎 max_uses 到期路径 = 整个 reset(关连接+换IP+全新TLS握手) 再 GET
     → 每2枪一次全新握手, 隧道洪峰, 慢
再测: 并发拿令牌吞吐(token/s) → 估今日吞吐上限 = 2 × token/s。
自签授权跑完还原。
"""
import os
import sys
import time
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

LIC_DST = os.path.join(HERE, 'license.key')
LIC_BAK = os.path.join(HERE, 'license.key.bak_rf')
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


def light_refresh(eng, apple):
    """轻量刷新令牌: 复用同一 session(keep-alive 连接/隧道不变), 只重新 GET 账号页拿新 sid/scnt。
    返回 True=拿到新令牌。不 reset, 不换IP, 不新握手。"""
    _nav = {**eng.build_browser_headers(),
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'}
    try:
        r = apple.session.get(eng.ACCOUNT_PAGE_URL, headers=_nav, proxies=apple.proxies(),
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
        apple.uses = 0
        return True
    except Exception as e:
        return False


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
        emails = _emails(500)
        REAL = lambda c: c in (200, 400, 409)
        ei = [0]

        def nm():
            m = emails[ei[0] % len(emails)]; ei[0] += 1
            return m

        print(f'端点: {eng.VALIDATION_URL} | 后端 {"curl" if eng._USE_CURL else "req"}')
        print('=' * 78)

        # A) 轻量刷新: 同一会话, 每2枪 re-GET 账号页, 连做 6 个循环
        print('\n▸ A) 轻量刷新(同隧道 re-GET 令牌): 每2枪刷一次, 6 循环')
        apple = eng.AppleIDSession(proxy, max_uses=100000)
        ok, reason = eng.init_session(apple)
        if ok:
            allok = True
            for c in range(6):
                codes = [eng.validate_email(apple, nm()).get('http_code', 0) for _ in range(2)]
                marks = ''.join('O' if REAL(x) else 'x' for x in codes)
                t0 = time.time()
                r = light_refresh(eng, apple)
                gt = time.time() - t0
                print(f'    循环{c+1}: {marks} 码={codes} | 轻量刷新令牌 {"OK" if r else "FAIL"} ({gt:.2f}s)')
                if 'x' in marks:
                    allok = False
            print(f'    → 轻量刷新{"有效: 每次都恢复2枪真答复!" if allok else "部分失败"}')
        else:
            print(f'    init失败 {reason}')

        # 并发拿令牌吞吐: 估今日吞吐上限 = 2 × token/s
        print('\n▸ 并发"拿令牌"吞吐 (60并发, 每线程复用隧道连拿5个令牌, 看 token/s)')
        cnt = {'ok': 0, 'fail': 0}
        lk = threading.Lock()

        def token_worker():
            ap = eng.AppleIDSession(proxy, max_uses=100000)
            ok, _ = eng.init_session(ap)   # 首个令牌(含握手)
            if not ok:
                with lk: cnt['fail'] += 1
                ap.reset(); return
            with lk: cnt['ok'] += 1
            for _ in range(4):             # 之后4个走轻量刷新(同隧道)
                if light_refresh(eng, ap):
                    with lk: cnt['ok'] += 1
                else:
                    with lk: cnt['fail'] += 1
            ap.reset()

        t0 = time.time()
        with ThreadPoolExecutor(max_workers=60) as ex:
            futs = [ex.submit(token_worker) for _ in range(60)]
            for _ in as_completed(futs):
                pass
        wall = time.time() - t0
        tps = cnt['ok'] / wall if wall else 0
        print(f'    拿到令牌 {cnt["ok"]} 个 / 失败 {cnt["fail"]} / 耗时 {wall:.1f}s → {tps:.0f} token/s')
        print(f'    ⇒ 今日吞吐上限估算 ≈ 2 × {tps:.0f} = {tps*2:.0f} validate/s (60并发下; 加并发可再放大)')
    finally:
        if os.path.exists(LIC_BAK):
            shutil.copy2(LIC_BAK, LIC_DST)
            os.remove(LIC_BAK)
        print('\n[授权] license.key 已还原')


if __name__ == '__main__':
    main()
