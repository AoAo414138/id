#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
validate 503 定层决定性实验: 同一真实 validate 端点, 单会话低频(1会话连打30次, ~0.9/s),
分别经 [直连 / bestgo / iprocket] 发压, 看 503 vs 400 分布。
  - 直连也 90% 503        → Apple 端点【全局限流/容量】(共享墙, 换代理/指纹绕不开, 只能错峰/等)
  - 直连多 400, 代理多 503 → 代理【出口IP池被Apple标记】(换更干净池/换商/datacenter 可解)
  - 都健康(多400)         → 之前是瞬时波动, 现已恢复
自签授权解密真实端点, 跑完还原。
"""
import os
import sys
import time
import shutil
import collections
import statistics

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

LIC_DST = os.path.join(HERE, 'license.key')
LIC_BAK = os.path.join(HERE, 'license.key.bak_v3')
PROXIES = {
    '直连': None,
    'bestgo': 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630',
    'iprocket': 'unlimited.iprocket.io:12000:USERpcVTjw-zone-custom:5DZ7S6',
}
N = 30


def _emails(n):
    d = r'C:\Users\Administrator\Desktop\毛'
    cands = [(e.path, e.stat().st_size) for e in os.scandir(d)
             if e.is_file() and e.name.lower().endswith('.txt')]
    cands.sort(key=lambda x: -x[1])
    p = cands[0][0]
    out = []
    with open(p, encoding='utf-8', errors='ignore') as f:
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
        emails = _emails(N + 5)
        print(f'validate 端点: {eng.VALIDATION_URL}')
        print(f'后端: {"curl_cffi(chrome)" if eng._USE_CURL else "requests"} | 单会话连打{N}次(~<1/s), 隔离 per-IP 速率变量')
        print('=' * 78)
        for pname, raw in PROXIES.items():
            proxy = eng.parse_proxy(raw) if raw else None
            apple = eng.AppleIDSession(proxy, max_uses=100000)
            ok, reason = eng.init_session(apple)
            if not ok:
                print(f'\n▸ {pname}: init 失败 [{reason}] — 跳过')
                continue
            codes = collections.Counter()
            lats = []
            for j in range(N):
                em = emails[j % len(emails)]
                t0 = time.time()
                res = eng.validate_email(apple, em)
                codes[res.get('http_code', 0)] += 1
                lats.append(time.time() - t0)
            apple.reset()
            med = statistics.median(lats) if lats else 0
            n400 = codes.get(400, 0) + codes.get(200, 0) + codes.get(409, 0)
            n503 = codes.get(503, 0) + codes.get(502, 0) + codes.get(504, 0)
            verdict = ('端点健康(多为真答复400)' if n400 > n503
                       else '503墙(端点拒答)')
            print(f'\n▸ {pname}  ({raw or "本机直连"})')
            print(f'    返回码分布: {dict(codes)}')
            print(f'    真答复(200/400/409) {n400}/{N} | 503类 {n503}/{N} | 中位延迟 {med:.2f}s → {verdict}')
    finally:
        if os.path.exists(LIC_BAK):
            shutil.copy2(LIC_BAK, LIC_DST)
            os.remove(LIC_BAK)
        print('\n[授权] license.key 已还原')


if __name__ == '__main__':
    main()
