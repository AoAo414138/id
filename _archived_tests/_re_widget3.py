#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
逆向 appleid widget · 第3步(决定性): 区分 503 的根因是【我直连IP被烧】还是【反欺诈指纹F】。
通过【全新干净代理出口IP】: 同一IP上 GET gs/ws/token 自建会话 → POST validation/appleid。
测 3 个全新IP。若仍全 503 → 墙=fd 指纹F(需硬逆向); 若出 200/JSON → 是IP问题, 端点可用→看信号。
"""
import os
import sys
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

from curl_cffi import requests as rq

WIDGET_KEY = "d39ba9916b7251055b22c7f910e2ea796ee65e98b2ddecea8f5dde8d9d1a815d"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36")
BOOT = "https://appleid.apple.com/account/manage/gs/ws/token"
EP = "https://appleid.apple.com/account/validation/appleid"
FD = ('{"U":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, '
      'like Gecko) Chrome/149.0.0.0 Safari/537.36","L":"en","Z":"GMT+08:00",'
      '"V":"1.1","F":"7la44j1e3NlY5BNlY5BSmHACVZXnNAApI2ApA93.1rurJhBR.uMp4UdHz13N'
      'ldjV2pNk0ug9WJ.uJtE_vEpSbuFY5BNlY5cklY5BqNAE.lTjV.ChK"}')
EMAILS = ["1227647226@aol.com", "18082951108@aol.com", "187pascal.nice@aol.com"]


def sticky_proxy(tag):
    import check_appleid_create as eng
    base = eng.parse_proxy('us.urp.bestgo.work:12000:USER242214-zone-custom:a52630')
    return eng._apply_sticky_proxy(base, tag)


def main():
    print("后端 curl | 全新代理IP: 同IP mint+validate, 区分 IP烧穿 vs fd指纹墙")
    print("=" * 90)
    for i in range(3):
        tag = "rw" + uuid.uuid4().hex[:8]
        pxy = sticky_proxy(tag)
        s = rq.Session()
        s.proxies = {"http": pxy, "https": pxy}
        # mint
        try:
            rb = s.get(BOOT, headers={"user-agent": UA, "accept": "*/*",
                                      "x-apple-widget-key": WIDGET_KEY,
                                      "referer": "https://appleid.apple.com/"},
                       timeout=20, impersonate="chrome", allow_redirects=False)
        except Exception as e:
            print(f"[IP{i+1}] mint 异常 {type(e).__name__}"); continue
        scnt = rb.headers.get("scnt", "")
        sid = rb.headers.get("x-apple-id-session-id", "")
        print(f"\n[IP{i+1}] mint gs/ws/token -> {rb.status_code} | sid={'有' if sid else '无'} scnt={'有' if scnt else '无'}")
        if not (scnt and sid):
            continue
        for em in EMAILS:
            h = {"user-agent": UA, "accept": "application/json, text/plain, */*",
                 "accept-language": "en", "content-type": "application/json",
                 "origin": "https://appleid.apple.com", "referer": "https://appleid.apple.com/",
                 "scnt": scnt, "x-apple-id-session-id": sid, "x-apple-widget-key": WIDGET_KEY,
                 "x-apple-i-fd-client-info": FD, "x-apple-i-request-context": "icloud",
                 "x-apple-i-timezone": "Asia/Shanghai", "sec-fetch-dest": "empty",
                 "sec-fetch-mode": "cors", "sec-fetch-site": "same-origin"}
            body = '{"account":{"name":"%s"}}' % em
            try:
                r = s.post(EP, headers=h, data=body.encode("utf-8"), timeout=15,
                           impersonate="chrome", allow_redirects=False)
                scnt = r.headers.get("scnt", "") or scnt
                ercd = r.headers.get("x-apple-i-ercd", "")
                txt = (r.text or "").replace("\n", " ")[:160]
                print(f"    {em:26} [{r.status_code}] ercd={ercd!r} {txt}")
            except Exception as e:
                print(f"    {em:26} EXC {type(e).__name__}")
        try:
            s.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
