#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
逆向 appleid.apple.com 账号创建 widget 会话 · 第1步: 探清 session-id + scnt 从哪个请求下发。
GET 若干候选入口, 打印【全部响应头】(找 scnt / x-apple-id-session-id / set-cookie) + 扫描 body
里的 widgetKey/serviceKey/scnt/sessionId/bootstrap 线索。直连(可加 --proxy)。
"""
import sys

try:
    from curl_cffi import requests as rq
    BK = "curl"
except Exception:
    import requests as rq
    BK = "req"

WIDGET_KEY = "d39ba9916b7251055b22c7f910e2ea796ee65e98b2ddecea8f5dde8d9d1a815d"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36")

CANDIDATES = [
    ("GET", "https://appleid.apple.com/account"),
    ("GET", "https://appleid.apple.com/account/"),
    ("GET", "https://appleid.apple.com/bootstrap/portal"),
    ("GET", "https://appleid.apple.com/account/manage/gs/ws/token"),
]

INTEREST = ("scnt", "x-apple-id-session-id", "x-apple-widget-key", "set-cookie",
            "x-apple-i-ercd", "location", "x-apple-jingle-correlation-key",
            "x-apple-auth-attributes")
BODY_HINTS = ("scnt", "sessionid", "session_id", "widgetkey", "servicekey",
              "authattributes", "bootstrap", "validation", "boot_args", "appidkey")


def hdrs():
    return {
        "user-agent": UA,
        "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "accept-language": "en-US,en;q=0.9",
        "x-apple-widget-key": WIDGET_KEY,
        "referer": "https://appleid.apple.com/",
    }


def main():
    print(f"后端 {BK}")
    for method, url in CANDIDATES:
        kw = {"timeout": 20, "allow_redirects": False}
        if BK == "curl":
            kw["impersonate"] = "chrome"
        try:
            r = rq.request(method, url, headers=hdrs(), **kw)
        except Exception as e:
            print(f"\n### {method} {url}\n    EXC {type(e).__name__}: {str(e)[:120]}")
            continue
        print(f"\n### {method} {url}  -> {r.status_code}")
        for k, v in r.headers.items():
            if k.lower() in INTEREST:
                print(f"    {k}: {str(v)[:160]}")
        body = r.text or ""
        low = body.lower()
        hits = [h for h in BODY_HINTS if h in low]
        print(f"    body {len(body)}B | 命中: {hits}")
        # 打印含 scnt/sessionId/widgetKey 的短上下文
        import re
        for pat in (r'scnt["\':= ]{1,4}[\w\-\.]{6,}',
                    r'session[_-]?id["\':= ]{1,4}[\w\-]{6,}',
                    r'(?:widgetKey|serviceKey|appIdKey)["\':= ]{1,4}[\w\-]{6,}'):
            m = re.search(pat, body, re.I)
            if m:
                print(f"      ~ {m.group(0)[:80]}")


if __name__ == "__main__":
    main()
