#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
503 根因决定性实验: HashCash 是不是 validate 503 墙的钥匙?
背景: 引擎"快路径"把 init 那一次的 HashCash 解【复用】到之后所有 validate(不每次重算),
      基于 2026-06 实测"validate 不校验 X-Apple-HC"。若 Apple 在 2026-07 重新对 validate
      强制 HashCash, 且用 503(而非 403)拒答, 则复用/缺失 HC → 恒 503, 且现有 403 自愈永不触发。
实验(同一真实端点, 单会话低频, 隔离并发/IP变量), 三组各 N 次, 对比 503 vs 400:
  X) 复用 init 的 HC        (当前快路径行为)
  Y) 每次重算全新 HC        (真浏览器行为; APPLE_HC_RESOLVE=1)
  Z) 完全不带 HC 头
若 Y 的 503 显著低于 X/Z → HashCash 就是 503 墙钥匙, 修复=validate 每次带新鲜 HC。
经 bestgo 与 直连 各测一遍(排除 IP 因素)。自签授权, 跑完还原。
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
LIC_BAK = os.path.join(HERE, 'license.key.bak_hc')
PROXY = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'
N = 25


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
        emails = _emails(N + 5)
        print(f'validate 端点: {eng.VALIDATION_URL}')
        print(f'后端: {"curl_cffi(chrome)" if eng._USE_CURL else "requests"}')
        print('=' * 78)

        def group(proxy_label, proxy, mode):
            """mode: reuse / fresh / none"""
            apple = eng.AppleIDSession(proxy, max_uses=100000)
            ok, reason = eng.init_session(apple)
            if not ok:
                print(f'  [{proxy_label}/{mode}] init 失败 [{reason}]')
                return
            codes = collections.Counter()
            lats = []
            for j in range(N):
                em = emails[j % len(emails)]
                if mode == 'fresh':
                    # 每次重算全新 HC (真浏览器行为)
                    if apple.hc_bits and apple.hc_challenge:
                        apple.hc_solution = eng.solve_hashcash(apple.hc_bits, apple.hc_challenge)
                elif mode == 'none':
                    apple.hc_solution = ''
                # reuse: 原样(init 的解)
                t0 = time.time()
                res = eng.validate_email(apple, em)
                codes[res.get('http_code', 0)] += 1
                lats.append(time.time() - t0)
                # validate_email 内部会 refresh scnt/挑战; fresh 模式下次循环再解新挑战
            apple.reset()
            med = statistics.median(lats) if lats else 0
            n_real = codes.get(400, 0) + codes.get(200, 0) + codes.get(409, 0)
            n_503 = codes.get(503, 0) + codes.get(502, 0) + codes.get(504, 0)
            print(f'  [{proxy_label}/{mode:5s}] 真答复 {n_real:2d}/{N} | 503类 {n_503:2d}/{N} | '
                  f'中位{med:.2f}s | 码={dict(codes)}')

        for plabel, praw in [('直连', None), ('bestgo', PROXY)]:
            proxy = eng.parse_proxy(praw) if praw else None
            print(f'\n▸ 路线 {plabel}')
            group(plabel, proxy, 'reuse')
            group(plabel, proxy, 'fresh')
            group(plabel, proxy, 'none')
    finally:
        if os.path.exists(LIC_BAK):
            shutil.copy2(LIC_BAK, LIC_DST)
            os.remove(LIC_BAK)
        print('\n[授权] license.key 已还原')


if __name__ == '__main__':
    main()
