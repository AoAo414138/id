#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
候选验证端点探测: 旧端点已 404, 账号页已迁到 account.apple.com。
本脚本不依赖授权解密(硬编码已知账号页 URL), init 拿令牌后对多个候选
validation URL 各打一枪, 报状态码/最终URL, 判断新端点落在哪。
"""
import os
import sys
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass
import check_appleid_create as C

ACCOUNT_PAGES = [
    'https://account.apple.com/account',
    'https://appleid.apple.com/account',
]
CANDIDATES = [
    'https://account.apple.com/account/create/validation/appleid',
    'https://account.apple.com/account/validation/appleid',
    'https://appleid.apple.com/account/create/validation/appleid',   # 旧(对照, 应 404)
    'https://appleid.apple.com/account/validation/appleid',
    'https://account.apple.com/account/manage/validation/appleid',
]


def _load_proxy():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               'proxy_settings.json'), encoding='utf-8') as f:
            return (json.load(f) or {}).get('apple_proxy', '')
    except Exception:
        return ''


def main():
    email = sys.argv[1] if len(sys.argv) > 1 else 'dirk-peters@aol.com'
    proxy_url = C.parse_proxy(_load_proxy())
    print(f'proxy = {proxy_url!r}\n')

    for page in ACCOUNT_PAGES:
        print('=' * 70)
        print(f'账号页 = {page}')
        C.ACCOUNT_PAGE_URL = page
        apple = C.AppleIDSession(proxy_url=proxy_url, max_uses=120)
        ok, reason = C.init_session(apple, verbose=False)
        print(f'  init ok={ok} reason={reason!r} sid={bool(apple.session_id)} '
              f'scnt={bool(apple.scnt)} hc_bits={apple.hc_bits}')
        if not ok:
            continue
        headers = {
            **C.build_browser_headers(),
            'Accept': 'application/json', 'Content-Type': 'application/json',
            'Origin': page.rsplit('/', 1)[0],
            'Referer': page,
            'Sec-Fetch-Dest': 'empty', 'Sec-Fetch-Mode': 'cors',
            'Sec-Fetch-Site': 'same-origin', 'X-Requested-With': 'XMLHttpRequest',
        }
        if apple.session_id:
            headers['X-Apple-ID-Session-Id'] = apple.session_id
        if apple.scnt:
            headers['scnt'] = apple.scnt
        if apple.hc_solution:
            headers['X-Apple-HC'] = apple.hc_solution
        payload = {"account": {"name": email, "person": {
            "name": {"firstName": "Test", "lastName": "User"}, "birthday": "1990-01-15"}}}
        for url in CANDIDATES:
            try:
                r = apple.session.post(url, headers=headers, json=payload,
                                       proxies=apple.proxies(), timeout=15,
                                       allow_redirects=False)
                loc = r.headers.get('Location', '')
                ct = r.headers.get('Content-Type', '')
                snippet = ''
                if 'json' in ct.lower():
                    snippet = r.text[:200].replace('\n', ' ')
                print(f'  [{r.status_code}] {url}')
                print(f'        CT={ct} Loc={loc[:80]}' + (f' body={snippet}' if snippet else ''))
            except Exception as e:
                print(f'  [ERR] {url} -> {type(e).__name__}: {str(e)[:80]}')
        apple.reset()


if __name__ == '__main__':
    main()
