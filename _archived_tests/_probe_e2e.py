#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
端到端(走引擎真实解密链路)验证修复:
  调 _ensure_secrets() 从 content_guard._BLOB 解出 VALIDATION_URL(证明密文已刷新),
  再对已注册/未注册样本各判定一次, 确认判定恢复。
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


def _load_proxy():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               'proxy_settings.json'), encoding='utf-8') as f:
            return (json.load(f) or {}).get('apple_proxy', '')
    except Exception:
        return ''


def main():
    try:
        C._ensure_secrets()   # 真实解密(需本机有效授权)
    except SystemExit as e:
        print(f'[授权] 解密退出 code={e} — 需有效 license.key')
        return
    print(f'[解密] ACCOUNT_PAGE_URL = {C.ACCOUNT_PAGE_URL}')
    print(f'[解密] VALIDATION_URL   = {C.VALIDATION_URL}')
    ok_domain = 'account.apple.com/account/create/validation/appleid' in C.VALIDATION_URL
    print(f'[校验] VALIDATION_URL 已切到新域? {ok_domain}\n')

    proxy_url = C.parse_proxy(_load_proxy())
    emails = sys.argv[1:] or ['j@icloud.com', 'a@icloud.com', 'dirk-peters@aol.com']
    apple = C.AppleIDSession(proxy_url=proxy_url, max_uses=120)
    for email in emails:
        if not apple.session_id:
            okk, reason = C.init_session(apple, verbose=False)
            if not okk:
                print(f'  init 失败 {reason!r}, 跳过 {email}')
                continue
        res = C.validate_email(apple, email, verbose=False)
        print(f'  {email:26s} -> {res.get("status"):12s} '
              f'http={res.get("http_code")}  {str(res.get("detail"))[:60]}')
    apple.reset()


if __name__ == '__main__':
    main()
