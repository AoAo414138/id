#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
探测 idmsa.apple.com (Apple 登录认证) 的验证接口是否独立于 account.apple.com 的容量墙。
方法：同 IP 打 account.apple.com 的 create 接口撞 503 后，
      不换 IP 直接打 idmsa.apple.com 的 signin 验证接口。
idmsa 是 Apple 的独立认证服务域，可能有独立的后端容量池。
"""
import os, sys, time, threading, uuid
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')
import check_appleid_create as eng
from curl_cffi import requests as rq

HOST = 'us.urp.bestgo.work:12000'
USER = 'USER242214-zone-custom'
PWD = 'a52630'

def base_hdr(origin):
    return {
        **eng.build_browser_headers(),
        'Accept': 'application/json, text/plain, */*',
        'Content-Type': 'application/json',
        'Origin': origin,
        'Referer': origin + '/',
        'Sec-Fetch-Dest': 'empty',
        'Sec-Fetch-Mode': 'cors',
        'Sec-Fetch-Site': 'same-site',
        'X-Requested-With': 'XMLHttpRequest',
    }

def with_tokens(h, apple):
    if apple.session_id: h['X-Apple-ID-Session-Id'] = apple.session_id
    if apple.scnt: h['scnt'] = apple.scnt
    if apple.hc_solution: h['X-Apple-HC'] = apple.hc_solution
    return h

def do_post(session, url, hdrs, payload, proxies, timeout=10):
    try:
        r = session.post(url, headers=hdrs, json=payload,
                         proxies=proxies, timeout=timeout, allow_redirects=False)
        return r.status_code, r.text[:400]
    except Exception as e:
        return f'ERR:{type(e).__name__}', str(e)[:50]

def probe_idmsa():
    # license.key 已由 exe 生成，直接使用
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')

    print('='*70)
    print('探测 idmsa.apple.com 验证接口是否独立容量池')
    print('='*70)

    # idmsa 的登录验证端点（参考浏览器抓包常见路径）
    IDMSA_ENDPOINTS = [
        'https://idmsa.apple.com/appleauth/auth/signin/validation/appleid',
        'https://idmsa.apple.com/appleauth/auth/verifyAppleIdEligibility',
        'https://idmsa.apple.com/appleauth/auth/checkQualityOfService',
    ]

    proxy_raw = f'{HOST}:{USER}:{PWD}'
    proxy = eng.parse_proxy(proxy_raw)
    proxies = {'http': proxy, 'https': proxy}

    # 建立 account.apple.com 会话
    apple = eng.AppleIDSession(proxy, max_uses=100000)
    ok, reason = eng.init_session(apple)
    if not ok:
        print(f'❌ init失败({reason})'); return
    print(f'✅ init成功 session_id={apple.session_id[:20]}...')

    CREATE = eng.VALIDATION_URL

    results = {}
    for name, url in [('CREATE', CREATE)] + [(f'IDMSA_{i}', u) for i, u in enumerate(IDMSA_ENDPOINTS)]:
        results[name] = {'200': 0, '400': 0, '403': 0, '503': 0, 'other': 0, 'body_snippets': []}

    lk = threading.Lock()
    stop = threading.Event()
    counters = {'done': 0, 'phase': 0}  # phase 0=撞create 1=撞idmsa

    def worker(idx):
        tag = f't{idx}_{uuid.uuid4().hex[:4]}'
        session = eng._make_session(proxy)

        # 用 apple 会话的 token
        hdrs_base = {
            **eng.build_browser_headers(),
            'Accept': 'application/json, text/plain, */*',
            'Content-Type': 'application/json',
            'X-Requested-With': 'XMLHttpRequest',
        }
        if apple.session_id: hdrs_base['X-Apple-ID-Session-Id'] = apple.session_id
        if apple.scnt: hdrs_base['scnt'] = apple.scnt
        if apple.hc_solution: hdrs_base['X-Apple-HC'] = apple.hc_solution

        count = 0
        while not stop.is_set():
            count += 1
            email = f'p{uuid.uuid4().hex[:8]}@example.com'

            # 1. 打 CREATE 接口
            payload = {
                "account": {
                    "name": email,
                    "person": {
                        "name": {"firstName": "Test", "lastName": "User"},
                        "birthday": "1990-01-15"
                    }
                }
            }
            c, b = do_post(session, CREATE,
                           {**hdrs_base, 'Origin': 'https://appleid.apple.com',
                            'Referer': 'https://appleid.apple.com/account'},
                           payload, proxies)
            with lk:
                counters['done'] += 1
                if c == 200: results['CREATE']['200'] += 1
                elif c == 400: results['CREATE']['400'] += 1
                elif c == 403: results['CREATE']['403'] += 1
                elif c in (502,503,504): results['CREATE']['503'] += 1
                else: results['CREATE']['other'] += 1
                if counters['done'] % 10 == 0:
                    print(f'  [{counters["done"]}] CREATE: '
                          + ' '.join(f'{k}={v}' for k, v in results['CREATE'].items() if v > 0))

            if results['CREATE']['503'] >= 5 and counters['phase'] == 0:
                counters['phase'] = 1
                print(f'\n⚡ CREATE 已撞 503({results["CREATE"]["503"]}次)，切换到 idmsa...')

            if counters['phase'] == 0:
                # 还在撞 create 阶段，间歇打 idmsa 探路
                time.sleep(0.05)
                continue

            # 2. phase 1: 同时打 idmsa 各端点
            for e_name, e_url in [(f'IDMSA_{i}', u) for i, u in enumerate(IDMSA_ENDPOINTS)]:
                if stop.is_set():
                    break
                # idmsa 的 payload 不同，尝试几种格式
                for payload_variants in [
                    # 格式1: signin 风格（密码 + email）
                    {"apple_id": email, "password": "Test123456"},
                    # 格式2: create 风格
                    {"account": {"name": email, "person": {"name": {"firstName": "T", "lastName": "U"}, "birthday": "1990-01-15"}}},
                    # 格式3: 极简
                    {"id": email},
                ]:
                    c2, b2 = do_post(session, e_url,
                                     {**hdrs_base, 'Origin': 'https://idmsa.apple.com',
                                      'Referer': 'https://idmsa.apple.com/appleauth/signin'},
                                     payload_variants, proxies)
                    with lk:
                        if c2 == 200: results[e_name]['200'] += 1
                        elif c2 == 400: results[e_name]['400'] += 1
                        elif c2 == 403: results[e_name]['403'] += 1
                        elif c2 in (502,503,504): results[e_name]['503'] += 1
                        else: results[e_name]['other'] += 1
                        if results[e_name]['body_snippets'] is not None and b2 and len(b2) > 5:
                            results[e_name]['body_snippets'].append((c2, b2[:200]))

            with lk:
                if counters['done'] % 5 == 0:
                    for k, v in results.items():
                        if k != 'CREATE' and any(x > 0 for x in [v['200'],v['400'],v['503'],v['403']]):
                            print(f'  [{counters["done"]}] {k}: '
                                  + ' '.join(f'{x}={y}' for x, y in v.items() if x != 'body_snippets' and y > 0))

            # 全部撞 503 后停止
            if all(results[k]['503'] > 0 for k in results):
                stop.set()

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(600)]
    t0 = time.time()
    for t in threads: t.start()
    for t in threads: t.join()
    elapsed = time.time() - t0

    print(f'\n{"="*70}')
    print(f'【idmsa vs account.apple.com 容量对比】 用时 {elapsed:.1f}s | {counters["done"]} 次')
    print(f'{"="*70}')
    for name, v in results.items():
        if any(x > 0 for x in [v['200'],v['400'],v['503'],v['403'],v['other']]):
            print(f'  {name}: ' + ' '.join(f'{x}={y}' for x, y in v.items() if x != 'body_snippets' and y > 0))
            if v['body_snippets']:
                print(f'    样本: {v["body_snippets"][:2]}')

    create_503 = results['CREATE']['503']
    idmsa_any_200 = any(results[k]['200'] > 0 for k in results if k != 'CREATE')
    idmsa_all_503 = all(results[k]['503'] > 0 for k in results if k != 'CREATE')

    print()
    if create_503 > 0 and idmsa_any_200:
        print(f'✅ 关键发现: CREATE撞503({create_503}次)，idmsa仍有200响应!')
        print(f'   idmsa.apple.com 有独立于 account.apple.com 的容量池!')
        print(f'   可以在撞 create 503 后用 idmsa 端点继续验证 → 叠加吞吐')
    elif create_503 > 0 and idmsa_all_503:
        print(f'❌ idmsa 各端点全部 503，与 account.apple.com 共用容量墙')
    else:
        print(f'❓ 结论不确定，请人工检查输出')

    apple.reset()

if __name__ == '__main__':
    probe_idmsa()
