#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
validate 墙成分定性探针 (最高信息量实验):
  真实 init 拿令牌 → 对真 validate 端点按不同「单IP请求速率」发压, 精确统计返回码分布。
  回答核心分叉:
    - 大量 403/429  → WAF/风控 或 per-IP 速率限制 (换指纹/降单IP速率/多IP可解)
    - 大量 503      → Apple 端点容量墙 (共享层, 换代理/指纹都绕不开, 只能错峰/降总量)
    - 200/400 为主  → 端点健康, 瓶颈另有其因
  分三组: sticky单会话高频 / sticky单会话中频 / 多会话各自低频, 看 per-IP 速率与码分布关系。
自包含(临时自签授权解密真实端点)。跑完还原 license。
"""
import os
import sys
import time
import shutil
import threading
import collections
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

LIC_DST = os.path.join(HERE, 'license.key')
LIC_BAK = os.path.join(HERE, 'license.key.bak_v2')
PROXY = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'


def _emails(n):
    d = r'C:\Users\Administrator\Desktop\毛'
    p = ''
    try:
        cands = [(e.path, e.stat().st_size) for e in os.scandir(d)
                 if e.is_file() and e.name.lower().endswith('.txt')]
        cands.sort(key=lambda x: -x[1])
        p = cands[0][0] if cands else ''
    except Exception:
        pass
    out = []
    if p:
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
        proxy = eng.parse_proxy(PROXY)
        print(f'validate 端点: {eng.VALIDATION_URL}')
        print(f'后端: {"curl_cffi(chrome)" if eng._USE_CURL else "requests"} | sticky={eng._STICKY_ENABLED}')
        print('=' * 78)

        def run_group(label, n_sessions, reqs_per_session, concurrency):
            emails = _emails(n_sessions * reqs_per_session + 10)
            codes = collections.Counter()
            lats = []
            lock = threading.Lock()

            def one_session(sess_idx):
                apple = eng.AppleIDSession(proxy, max_uses=10000)
                ok, reason = eng.init_session(apple)
                if not ok:
                    with lock:
                        codes[f'INIT_FAIL:{reason[:20]}'] += 1
                    return
                base = sess_idx * reqs_per_session
                for j in range(reqs_per_session):
                    em = emails[(base + j) % len(emails)]
                    t0 = time.time()
                    res = eng.validate_email(apple, em)
                    with lock:
                        codes[res.get('http_code', 0)] += 1
                        lats.append(time.time() - t0)
                apple.reset()

            t0 = time.time()
            with ThreadPoolExecutor(max_workers=concurrency) as ex:
                futs = [ex.submit(one_session, i) for i in range(n_sessions)]
                for _ in as_completed(futs):
                    pass
            wall = time.time() - t0
            tot = sum(v for k, v in codes.items() if isinstance(k, int))
            import statistics
            med = statistics.median(lats) if lats else 0
            print(f'\n▸ {label}')
            print(f'    {n_sessions}会话 × {reqs_per_session}validate/会话, 并发{concurrency}, 耗时{wall:.1f}s')
            print(f'    validate返回码分布: {dict(codes)}')
            print(f'    validate中位延迟 {med:.2f}s | 有效validate速度 {tot/wall:.1f}/s')

        # 组1: 单IP高频 (1会话连打80次) — 暴露 per-IP 速率限制
        run_group('单IP高频 (1会话×80连发)', 1, 80, 1)
        # 组2: 中等并发 (20会话各20次) — 接近引擎稳态单会话强度
        run_group('中并发 (20会话×20)', 20, 20, 20)
        # 组3: 高并发多IP (60会话各8次) — 接近引擎612并发下的单会话强度
        run_group('高并发多IP (60会话×8)', 60, 8, 60)
    finally:
        if os.path.exists(LIC_BAK):
            shutil.copy2(LIC_BAK, LIC_DST)
            os.remove(LIC_BAK)
        print('\n[授权] license.key 已还原')


if __name__ == '__main__':
    main()
