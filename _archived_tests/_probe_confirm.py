#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
确认修复方向: 把 VALIDATION_URL 改到 account.apple.com/create 版后,
引擎判定链路是否恢复 (已注册邮箱能否被判 registered)。
手动注入判定标记(明文见 _gen_keys.py, 非秘密), 绕开授权, 专测判定。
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

# 明文判定标记(来自 _gen_keys.py._CONTENT, 非秘密)
C.ACCOUNT_PAGE_URL = 'https://account.apple.com/account'
C.VALIDATION_URL = 'https://account.apple.com/account/create/validation/appleid'  # 修复后
C.REG_CODE = 'accountName.alreadyUsed'
C.REG_SUB = 'alreadyUsed'
C.TXT_NA = 'not available'
C.TXT_ALREADY = 'already'


def _load_proxy():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               'proxy_settings.json'), encoding='utf-8') as f:
            return (json.load(f) or {}).get('apple_proxy', '')
    except Exception:
        return ''


def main():
    proxy_url = C.parse_proxy(_load_proxy())
    print(f'VALIDATION_URL = {C.VALIDATION_URL}')
    print(f'proxy = {proxy_url!r}\n')

    # 大概率已注册(单字母 icloud) vs 日志里的样本
    emails = sys.argv[1:] or ['j@icloud.com', 'a@icloud.com', 'dirk-peters@aol.com']
    apple = C.AppleIDSession(proxy_url=proxy_url, max_uses=120)
    for email in emails:
        if not apple.session_id:
            ok, reason = C.init_session(apple, verbose=False)
            if not ok:
                print(f'  init 失败 {reason!r}, 跳过 {email}')
                continue
        res = C.validate_email(apple, email, verbose=False)
        print(f'  {email:28s} -> status={res.get("status"):12s} '
              f'http={res.get("http_code")} detail={str(res.get("detail"))[:70]}')
    apple.reset()


if __name__ == '__main__':
    main()
