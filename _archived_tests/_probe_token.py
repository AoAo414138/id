#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
决定性实验: "每令牌配额"假说 —— Apple 是否对每个新会话令牌只放行前 1~2 次 validate, 之后 503?
若成立: 修复 = 拉低 max_uses(近似 1 init : 1~2 validate), 吞吐瓶颈从"validate 503墙"转回"init 吞吐"。

实验:
  组1: N 个【全新会话】各只打【第1次】validate → 统计第1枪的 400(真答复) 比例
  组2: 单会话连打 30 次, 逐次记录码序列 → 看 400 是否只集中在最前面几枪
  组3: 每会话打 K 次, 变 K=1/2/3/5, 看"真答复率"随会话内序号的衰减曲线
经 bestgo 代理(生产同款)。自签授权跑完还原。
"""
import os
import sys
import time
import shutil
import collections
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

LIC_DST = os.path.join(HERE, 'license.key')
LIC_BAK = os.path.join(HERE, 'license.key.bak_tok')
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
        proxy = eng.parse_proxy(PROXY)
        emails = _emails(400)
        REAL = lambda c: c in (200, 400, 409)
        print(f'端点: {eng.VALIDATION_URL} | 后端 {"curl" if eng._USE_CURL else "req"}')
        print('=' * 78)

        # 组1: 40 个全新会话, 各只打第1枪
        print('\n▸ 组1: 40 个全新会话, 各只打【第1次】validate (看新令牌首枪真答复率)')
        first_codes = collections.Counter()
        idx = [0]
        lock_i = __import__('threading').Lock()

        def fresh_one():
            with lock_i:
                em = emails[idx[0] % len(emails)]; idx[0] += 1
            apple = eng.AppleIDSession(proxy, max_uses=10000)
            ok, reason = eng.init_session(apple)
            if not ok:
                apple.reset(); return ('INITFAIL', reason)
            res = eng.validate_email(apple, em)
            apple.reset()
            return (res.get('http_code', 0), '')

        with ThreadPoolExecutor(max_workers=20) as ex:
            for c, _ in [f.result() for f in as_completed([ex.submit(fresh_one) for _ in range(40)])]:
                first_codes[c] += 1
        real1 = sum(v for k, v in first_codes.items() if isinstance(k, int) and REAL(k))
        print(f'    首枪码分布: {dict(first_codes)}')
        print(f'    首枪真答复率: {real1}/40 = {real1/40*100:.0f}%')

        # 组2: 单会话连打30, 记录码序列
        print('\n▸ 组2: 单会话连打 30 次, 逐次码序列 (看 400 是否只在最前面)')
        apple = eng.AppleIDSession(proxy, max_uses=100000)
        ok, reason = eng.init_session(apple)
        if ok:
            seq = []
            for j in range(30):
                res = eng.validate_email(apple, emails[j % len(emails)])
                seq.append(res.get('http_code', 0))
            apple.reset()
            marks = ''.join('O' if REAL(c) else ('x' if c in (503, 502, 504) else '?') for c in seq)
            print(f'    序列(O=真答复 x=503 ?=其它): {marks}')
            print(f'    码: {seq}')
            first_real_run = 0
            for c in seq:
                if REAL(c):
                    first_real_run += 1
                else:
                    break
            print(f'    开头连续真答复枪数: {first_real_run}')
        else:
            print(f'    init 失败 {reason}')

        # 组3: 真答复率 vs 会话内序号 (聚合多会话, 每会话打到第k枪)
        print('\n▸ 组3: 真答复率随"会话内第k次"衰减 (10会话聚合)')
        per_pos = collections.defaultdict(lambda: [0, 0])  # pos -> [real, total]
        for s in range(10):
            apple = eng.AppleIDSession(proxy, max_uses=100000)
            ok, _ = eng.init_session(apple)
            if not ok:
                continue
            for k in range(6):
                res = eng.validate_email(apple, emails[(s * 6 + k) % len(emails)])
                c = res.get('http_code', 0)
                per_pos[k][1] += 1
                if REAL(c):
                    per_pos[k][0] += 1
            apple.reset()
        for k in sorted(per_pos):
            r, t = per_pos[k]
            print(f'    第{k+1}枪: 真答复 {r}/{t} = {(r/t*100 if t else 0):.0f}%')
    finally:
        if os.path.exists(LIC_BAK):
            shutil.copy2(LIC_BAK, LIC_DST)
            os.remove(LIC_BAK)
        print('\n[授权] license.key 已还原')


if __name__ == '__main__':
    main()
