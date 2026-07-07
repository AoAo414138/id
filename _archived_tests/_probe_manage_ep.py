#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
探测 /account/manage/validation/appleid 是否独立于 /account/create/ 的容量墙。
方法：
  - 同 IP 同会话 先打 create 接口 → 撞 503
  - 不换 IP 直接打 manage 接口 → 观察是否仍 503
  - 若 manage 不 503 → 独立容量池 → 可以叠加吞吐
"""
import os, sys, time, threading, uuid
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')
import check_appleid_create as eng
from curl_cffi import requests as rq

HOST = 'us.urp.bestgo.work:12000'
USER = 'USER242214-zone-custom'
PWD = 'a52630'

# 候选 manage 页面 URL
MANAGE_URLS = [
    'https://account.apple.com/account/manage/validation/appleid',
    'https://account.apple.com/account/manage',
]

CREATE_PAYLOAD = {
    "account": {
        "name": "test@example.com",
        "person": {
            "name": {"firstName": "Test", "lastName": "User"},
            "birthday": "1990-01-15"
        }
    }
}

def base_hdr(origin):
    return {
        **eng.build_browser_headers(),
        'Accept': 'application/json', 'Content-Type': 'application/json',
        'Origin': origin, 'Referer': origin + '/',
        'Sec-Fetch-Dest': 'empty', 'Sec-Fetch-Mode': 'cors',
        'Sec-Fetch-Site': 'same-origin', 'X-Requested-With': 'XMLHttpRequest'
    }

def with_tokens(h, apple):
    if apple.session_id: h['X-Apple-ID-Session-Id'] = apple.session_id
    if apple.scnt: h['X-Apple-Scnt'] = apple.scnt
    if apple.hc_solution: h['X-Apple-HC'] = apple.hc_solution
    return h

def do_post(apple, url, hdrs, payload, tag):
    try:
        r = apple.session.post(url, headers=hdrs, json=payload,
                               proxies=apple.proxies(), timeout=10, allow_redirects=False)
        return r.status_code, r.text[:300]
    except Exception as e:
        return f'ERR:{type(e).__name__}', ''

def probe_manage_independent(n_requests=30, concurrency=800):
    """同 IP 打 create→撞墙→看 manage 是否仍通"""
    # license.key 已由 exe 生成，直接使用
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')
    proxy = eng.parse_proxy(f'{HOST}:{USER}:{PWD}')

    # 建立一个会话
    apple = eng.AppleIDSession(proxy, max_uses=100000)
    ok, reason = eng.init_session(apple)
    if not ok:
        print(f'❌ init失败({reason})'); return
    print(f'✅ init成功 session_id={apple.session_id[:20]}...')

    CREATE = eng.VALIDATION_URL
    MANAGE = 'https://account.apple.com/account/manage/validation/appleid'
    ORIGIN = 'https://appleid.apple.com'
    ORIGIN2 = 'https://account.apple.com'

    results = {'create_200': 0, 'create_400': 0, 'create_409': 0,
               'create_503': 0, 'manage_200': 0, 'manage_400': 0,
               'manage_409': 0, 'manage_503': 0, 'other': 0}

    lk = threading.Lock()
    stop = threading.Event()
    done = [0]

    def worker(idx):
        tag = f'w{idx}_{uuid.uuid4().hex[:4]}'
        emails = [f'p{uuid.uuid4().hex[:8]}@example.com' for _ in range(n_requests // concurrency + 1)]

        for i, em in enumerate(emails[:n_requests // concurrency + 2]):
            if stop.is_set():
                break
            # 轮流打 create 和 manage
            for url, payload_fn, origin_key in [
                (CREATE, lambda e: {"account": {"name": e, "person": {"name": {"firstName": "T", "lastName": "U"}, "birthday": "1990-01-15"}}}, 'appleid'),
                (MANAGE, lambda e: {"account": {"name": e, "person": {"name": {"firstName": "T", "lastName": "U"}, "birthday": "1990-01-15"}}}, 'account'),
            ]:
                if stop.is_set():
                    break
                hdrs = with_tokens(base_hdr(f'https://{origin_key}.apple.com'), apple)
                c, b = do_post(apple, url, hdrs, payload_fn(em), tag)

                with lk:
                    done[0] += 1
                    if url == CREATE:
                        if c == 200: results['create_200'] += 1
                        elif c == 400: results['create_400'] += 1
                        elif c == 409: results['create_409'] += 1
                        elif c in (502,503,504): results['create_503'] += 1
                        else: results['other'] += 1
                    else:
                        if c == 200: results['manage_200'] += 1
                        elif c == 400: results['manage_400'] += 1
                        elif c == 409: results['manage_409'] += 1
                        elif c in (502,503,504): results['manage_503'] += 1
                        else: results['other'] += 1

                    if done[0] % 20 == 0:
                        print(f'  [{done[0]}] create: 200={results["create_200"]} 400={results["create_400"]} 409={results["create_409"]} 503={results["create_503"]} | '
                              f'manage: 200={results["manage_200"]} 400={results["manage_400"]} 409={results["manage_409"]} 503={results["manage_503"]}')

                # 如果 create 已经撞 503 但 manage 还在 200，说明独立
                if results['create_503'] > 3 and results['manage_503'] == 0 and results['manage_200'] > 0:
                    print(f'\n🎯 关键信号: create已503({results["create_503"]})，manage仍200({results["manage_200"]})！→ 独立容量池')
                    stop.set()
                    return

                # 如果 manage 也撞 503，说明共用墙
                if results['manage_503'] > 3 and results['create_503'] > 0:
                    print(f'\n❌ manage 也503({results["manage_503"]})，与 create 共用墙')

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(concurrency)]
    t0 = time.time()
    for t in threads: t.start()
    for t in threads: t.join()
    elapsed = time.time() - t0

    print(f'\n{"="*60}')
    print(f'【/account/manage vs /account/create 容量对比】')
    print(f'  用时: {elapsed:.1f}s | 请求: {done[0]}')
    rate = done[0] / elapsed
    print(f'  CREATE 接口: 200={results["create_200"]} 400={results["create_400"]} 409={results["create_409"]} 503={results["create_503"]} 其他={results["other"]}')
    print(f'  MANAGE 接口: 200={results["manage_200"]} 400={results["manage_400"]} 409={results["manage_409"]} 503={results["manage_503"]} 其他={results["other"]}')
    print(f'  总吞吐: {rate:.1f}/s')

    if results['create_503'] > 0 and results['manage_503'] == 0:
        print(f'\n✅ 结论: MANAGE 接口【独立于】CREATE 的 503 容量墙！可叠加吞吐')
    elif results['create_503'] > 0 and results['manage_503'] > 0:
        print(f'\n❌ 结论: MANAGE 与 CREATE 共用 503 墙，无独立收益')
    else:
        print(f'\n❓ 未触发 503，需要更高并发或更长测试')
    apple.reset()

if __name__ == '__main__':
    print('='*60)
    print('探测 /account/manage/validation/appleid 是否独立容量池')
    print('='*60)
    probe_manage_independent(n_requests=60, concurrency=800)
