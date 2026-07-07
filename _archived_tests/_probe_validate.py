#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
validate 接口 404 探针
======================
复用主引擎(check_appleid_create) 的解密/建会话/验证逻辑, 对【真实 VALIDATION_URL】
打一枪, 把每一步细节全 dump 出来, 用于确认「全部待复检」根因:
  - 解密后引擎实际在打的 ACCOUNT_PAGE_URL / VALIDATION_URL 到底是什么
  - init 会话能否拿到令牌(日志显示 init 成功, 这里复核)
  - validate 请求的真实 HTTP 状态码 + 响应头 + 响应体 (复现 404, 看清 404 页面来源)
  - 账号页 HTML 里当前引用的 validation/account 接口路径 (核对 Apple 是否改了端点)

用法(必须在 id检查 源码目录、本机合法授权下运行):
  python _probe_validate.py [测试邮箱]     # 默认用运行日志里出现过的 dirk-peters@aol.com
"""
import os
import sys
import re
import json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import check_appleid_create as C  # noqa: E402


def _load_proxy() -> str:
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'proxy_settings.json')
    try:
        with open(p, encoding='utf-8') as f:
            return (json.load(f) or {}).get('apple_proxy', '')
    except Exception:
        return ''


def _sep(t=''):
    print('-' * 70 + (f' {t}' if t else ''))


def main():
    email = sys.argv[1] if len(sys.argv) > 1 else 'dirk-peters@aol.com'
    raw_proxy = _load_proxy()
    proxy_url = C.parse_proxy(raw_proxy)

    print('=' * 70)
    print('  validate 接口 404 探针')
    print('=' * 70)
    print(f'[代理] raw    = {raw_proxy!r}')
    print(f'[代理] parsed = {proxy_url!r}')

    # ---- 1) 解密关键接口地址 + 判定标记 ----
    try:
        C._ensure_secrets()
    except SystemExit as e:
        print(f'[授权] _ensure_secrets 触发退出(授权/篡改校验失败): {e}')
        return
    except Exception as e:
        print(f'[授权] _ensure_secrets 异常: {type(e).__name__}: {e}')
        return

    print(f'[接口] ACCOUNT_PAGE_URL = {C.ACCOUNT_PAGE_URL!r}')
    print(f'[接口] VALIDATION_URL   = {C.VALIDATION_URL!r}')
    print(f'[判定] REG_CODE={C.REG_CODE!r} REG_SUB={C.REG_SUB!r} '
          f'TXT_NA={bool(C.TXT_NA)} TXT_ALREADY={bool(C.TXT_ALREADY)}')
    if not C.VALIDATION_URL:
        print('!! VALIDATION_URL 为空 → 授权没解出(那会导致"全判未注册", 不是"待复检")。停止。')
        return

    # ---- 2) 建会话 + init (复核令牌获取) ----
    apple = C.AppleIDSession(proxy_url=proxy_url, max_uses=120)
    ok, reason = C.init_session(apple, verbose=True)
    print(f'[init] ok={ok} reason={reason!r} sid={bool(apple.session_id)} '
          f'scnt={bool(apple.scnt)} hc_bits={apple.hc_bits}')
    if not ok:
        print('!! init 失败, 无法继续。(注意: 运行日志显示 init 成功, 若此处失败说明代理时段性波动)')
        return

    # ---- 3) validate 一次(走引擎判定) ----
    result = C.validate_email(apple, email, verbose=False)
    _sep('validate (引擎判定)')
    print(f'  email     = {email}')
    print(f'  status    = {result.get("status")}')
    print(f'  http_code = {result.get("http_code")}')
    print(f'  detail    = {result.get("detail")}')

    # ---- 3b) 裸 POST 一次, dump 原始状态码/头/体 ----
    headers = {
        **C.build_browser_headers(),
        'Accept': 'application/json',
        'Content-Type': 'application/json',
        'Origin': 'https://appleid.apple.com',
        'Referer': 'https://appleid.apple.com/account',
        'Sec-Fetch-Dest': 'empty',
        'Sec-Fetch-Mode': 'cors',
        'Sec-Fetch-Site': 'same-origin',
        'X-Requested-With': 'XMLHttpRequest',
    }
    if apple.session_id:
        headers['X-Apple-ID-Session-Id'] = apple.session_id
    if apple.scnt:
        headers['scnt'] = apple.scnt
    if apple.hc_solution:
        headers['X-Apple-HC'] = apple.hc_solution
    payload = {"account": {"name": email, "person": {
        "name": {"firstName": "Test", "lastName": "User"}, "birthday": "1990-01-15"}}}
    try:
        r = apple.session.post(C.VALIDATION_URL, headers=headers, json=payload,
                               proxies=apple.proxies(), timeout=15)
        _sep('RAW POST 响应')
        print(f'  POST {C.VALIDATION_URL}')
        print(f'  status = {r.status_code}  (reason={r.reason})')
        print(f'  final url = {r.url}')
        print('  resp headers:')
        for k, v in r.headers.items():
            print(f'    {k}: {v}')
        body = r.text
        print(f'  body len = {len(body)}')
        print('  body head (1500 chars):')
        print(body[:1500])
    except Exception as e:
        print(f'  [RAW] 异常 {type(e).__name__}: {e}')

    # ---- 4) GET 账号页, 抓当前真实接口路径 ----
    try:
        pg = apple.session.get(C.ACCOUNT_PAGE_URL, headers=C.build_browser_headers(),
                               proxies=apple.proxies(), timeout=15)
        txt = pg.text or ''
        _sep('账号页接口路径核对')
        print(f'  GET {C.ACCOUNT_PAGE_URL} status={pg.status_code} len={len(txt)}')
        hits = set(re.findall(r'["\'](/[a-zA-Z0-9_\-/]*validat[a-zA-Z0-9_\-/]*)["\']', txt, re.I))
        hits |= set(re.findall(r'["\'](/account/[a-zA-Z0-9_\-/]+)["\']', txt))
        hits |= set(re.findall(r'(https?://[a-zA-Z0-9.\-]+/account/[a-zA-Z0-9_\-/]*validat[a-zA-Z0-9_\-/]*)', txt, re.I))
        if hits:
            print('  页面内 validation/account 相关路径候选:')
            for h in sorted(hits):
                print(f'    {h}')
        else:
            print('  (HTML 未直接命中; 接口路径可能在打包后的 JS bundle 内, 需抓 XHR)')
    except Exception as e:
        print(f'  [PAGE] 异常 {type(e).__name__}: {e}')

    print('=' * 70)
    print('探针完成。若 RAW status=404 且 body 为 HTML → 确认接口路径失效/变更。')


if __name__ == '__main__':
    main()
