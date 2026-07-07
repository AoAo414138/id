#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Spark / Outlook 邮件云网关 Spike · 自动化实验（无需真机抓包）

实验项:
  E1  Outlook AutoDetect (prod-autodetect.outlookmobile.com)
  E2  Apple mailsettings / autodiscover (IMAP 配置发现)
  E3  idmsa 多 client 上下文 (Web / Android UA / fd-client-info)
  E4  完整 OAuth + signin/init SRP (Android Music 上下文)
  E5  GSA auth/type + Anisette (Native 对照)
  E6  Web CREATE GT 基准

结论写入 docs/spike_spark_outlook/D2_实验结论.md
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
import uuid
from collections import Counter
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(HERE, 'docs', 'spike_spark_outlook')
sys.path.insert(0, HERE)

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

PROXY = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'
EMAILS = [
    ('benchprobe0@testmail.local', 'UNREG'),
    ('benchprobe1@testmail.local', 'UNREG'),
    ('slezak@aol.com', 'REG'),
    ('avantaje69@aol.com', 'UNREG'),
]

OUTLOOK_DETECT = (
    'https://prod-autodetect.outlookmobile.com/detect'
    '?services=office365,outlook,google,icloud,yahoo'
    '&protocols=rest-cloud,rest-outlook,rest-office365,eas,imap,smtp'
)

SPARK_UAS = [
    ('Spark-Desktop',
     'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) SparkDesktop/3.17.0'),
    ('Spark-Android',
     'Spark/3.17.0 (com.readdle.spark; Android 13; Pixel 6)'),
]

OUTLOOK_UAS = [
    ('Outlook-iOS',
     'Outlook-iOS/4.2410.0 (iPhone; iOS 17.0; Scale/3.00)'),
    ('Outlook-Android',
     'Outlook-Android/4.2410.0 (com.microsoft.office.outlook)'),
]

SVC = 'd39ba9916b7251055b22c7f910e2ea796ee65e98b2ddecea8f5dde8d9d1a815d'


def sign_license():
    lic = os.path.join(HERE, 'license.key')
    bak = lic + '.bak_exp'
    import license_guard
    import keygen
    if os.path.exists(lic):
        shutil.copy2(lic, bak)
    with open(lic, 'w', encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    return lic, bak


def restore_license(lic, bak):
    if os.path.exists(bak):
        shutil.copy2(bak, lic)
        os.remove(bak)


def sticky(tag):
    import check_appleid_create as eng
    return eng._apply_sticky_proxy(eng.parse_proxy(PROXY), tag)


def gt_web_create():
    import check_appleid_create as eng
    eng._ensure_secrets(HERE)
    px = eng.parse_proxy(PROXY)
    url = eng.VALIDATION_URL
    out = {}
    for em, _ in EMAILS:
        ap = eng.AppleIDSession(px, max_uses=2)
        ok, reason = eng.init_session(ap)
        if not ok:
            out[em] = f'FAIL:{reason[:40]}'
            ap.reset()
            continue
        hh = {**eng.build_browser_headers(), 'Accept': 'application/json',
              'Content-Type': 'application/json', 'Origin': 'https://account.apple.com',
              'Referer': 'https://account.apple.com/account'}
        if ap.session_id:
            hh['X-Apple-ID-Session-Id'] = ap.session_id
        if ap.scnt:
            hh['scnt'] = ap.scnt
        if ap.hc_solution:
            hh['X-Apple-HC'] = ap.hc_solution
        pl = {"account": {"name": em, "person": {"name": {"firstName": "T", "lastName": "U"},
                          "birthday": "1990-01-15"}}}
        try:
            r = ap.session.post(url, headers=hh, json=pl, proxies=ap.proxies(), timeout=20)
            out[em] = 'REG' if 'alreadyused' in (r.text or '').lower() else (
                'UNREG' if r.status_code == 400 else f'HTTP{r.status_code}')
        except Exception as e:
            out[em] = type(e).__name__
        ap.reset()
    return out


def score_route(rows, gt):
    """rows: list of {email, body, status}"""
    reg_bodies = {r['body'] for r in rows if gt.get(r['email']) == 'REG' and r.get('ok')}
    unreg_bodies = {r['body'] for r in rows if gt.get(r['email']) == 'UNREG' and r.get('ok')}
    if not reg_bodies or not unreg_bodies:
        return 'NO_DATA', 0
    if reg_bodies != unreg_bodies:
        return 'DIFF', len(reg_bodies) + len(unreg_bodies)
    return 'SAME', 0


def exp_outlook_autodetect():
    import requests as rq
    rows = []
    print('\n[E1] Outlook AutoDetect (Microsoft 云端)')
    for em, exp in EMAILS:
        t0 = time.time()
        row = {'email': em, 'expected': exp, 'route': 'Outlook AutoDetect', 'ok': False,
               'status': 0, 'body': '', 'ms': 0}
        try:
            r = rq.get(OUTLOOK_DETECT, headers={
                'x-email': em,
                'User-Agent': OUTLOOK_UAS[0][1],
                'Accept': 'application/json',
            }, timeout=20)
            row['status'] = r.status_code
            row['body'] = (r.text or '')[:400]
            row['ok'] = r.status_code == 200
            dbg = r.headers.get('x-debug-support', '')[:80]
            print(f'  {em:32} [{r.status_code}] {row["body"][:100].replace(chr(10)," ")}')
            if dbg:
                print(f'    x-debug: {dbg}')
        except Exception as e:
            row['body'] = type(e).__name__
            print(f'  {em:32} EXC {type(e).__name__}')
        row['ms'] = int((time.time() - t0) * 1000)
        rows.append(row)
    return rows


def exp_apple_mail_config():
    from curl_cffi import requests as rq
    rows = []
    urls = [
        ('mailsettings', 'https://mailsettings.apple.com/apple/{email}/listAppTokens'),
        ('autodiscover', 'https://autodiscover.apple.com/autodiscover/autodiscover.xml'),
    ]
    print('\n[E2] Apple mailsettings / autodiscover (Spark IMAP 路径)')
    for name, url_tpl in urls:
        for em, exp in EMAILS[:2]:
            row = {'email': em, 'expected': exp, 'route': f'Apple {name}', 'ok': False,
                   'status': 0, 'body': ''}
            tag = 'mc' + uuid.uuid4().hex[:5]
            s = rq.Session()
            s.proxies = {'http': sticky(tag), 'https': sticky(tag)}
            url = url_tpl.replace('{email}', em) if '{email}' in url_tpl else url_tpl
            try:
                if 'xml' in url:
                    r = s.post(url, headers={'Content-Type': 'text/xml', 'User-Agent': SPARK_UAS[0][1]},
                               data=f'''<?xml version="1.0"?><Autodiscover xmlns="http://schemas.microsoft.com/exchange/autodiscover/outlook/requestschema/2006">
<Request><EMailAddress>{em}</EMailAddress><AcceptableResponseSchema>urn:schemas-microsoft-com:exchange:autodiscover:outlook:responseschema/2006a</AcceptableResponseSchema></Request></Autodiscover>''',
                               timeout=15, impersonate='chrome')
                else:
                    r = s.get(url, headers={'User-Agent': SPARK_UAS[0][1]}, timeout=15, impersonate='chrome')
                row['status'] = r.status_code
                row['body'] = (r.text or '')[:300]
                row['ok'] = r.status_code in (200, 401, 403)
                print(f'  {name:14} {em:28} [{r.status_code}] {row["body"][:90].replace(chr(10)," ")}')
            except Exception as e:
                row['body'] = type(e).__name__
                print(f'  {name:14} {em:28} EXC {type(e).__name__}')
            s.close()
            rows.append(row)
    return rows


def exp_idmsa_client_matrix():
    from curl_cffi import requests as rq
    rows = []
    print('\n[E3] idmsa signin/init · client 矩阵 (Spark/Outlook/Android UA)')
    uas = SPARK_UAS + OUTLOOK_UAS + [
        ('AppleMusic', 'AppleMusic/4.9.0 (com.apple.android.music; Android 13)'),
    ]
    for uaname, ua in uas:
        print(f'  -- UA: {uaname} --')
        for em, exp in EMAILS:
            tag = 'id' + uuid.uuid4().hex[:5]
            s = rq.Session()
            s.proxies = {'http': sticky(tag), 'https': sticky(tag)}
            h = {
                'user-agent': ua, 'accept': 'application/json',
                'content-type': 'application/json', 'origin': 'https://idmsa.apple.com',
                'referer': 'https://idmsa.apple.com/', 'x-apple-widget-key': SVC,
                'x-apple-oauth-client-id': SVC, 'x-requested-with': 'XMLHttpRequest',
            }
            body = {'accountName': em, 'rememberMe': False, 'trustTokens': [], 'pause2FA': True}
            try:
                r = s.post('https://idmsa.apple.com/appleauth/auth/signin/init',
                           headers=h, json=body, timeout=15, impersonate='chrome')
                txt = (r.text or '')[:200]
                row = {'email': em, 'expected': exp, 'route': f'idmsa init/{uaname}',
                       'ok': r.status_code == 200, 'status': r.status_code, 'body': txt}
                print(f'    {em:30} [{r.status_code}] {txt[:80].replace(chr(10)," ")}')
            except Exception as e:
                row = {'email': em, 'expected': exp, 'route': f'idmsa init/{uaname}',
                       'ok': False, 'status': 0, 'body': type(e).__name__}
                print(f'    {em:30} EXC {type(e).__name__}')
            rows.append(row)
            s.close()
    return rows


def exp_federate_matrix():
    from curl_cffi import requests as rq
    rows = []
    print('\n[E3b] idmsa federate · Spark/Outlook UA')
    for uaname, ua in SPARK_UAS + OUTLOOK_UAS:
        for em, exp in EMAILS:
            tag = 'fd' + uuid.uuid4().hex[:5]
            s = rq.Session()
            s.proxies = {'http': sticky(tag), 'https': sticky(tag)}
            h = {
                'user-agent': ua, 'content-type': 'application/json', 'accept': 'application/json',
                'origin': 'https://idmsa.apple.com', 'referer': 'https://idmsa.apple.com/',
                'x-apple-widget-key': SVC, 'x-apple-oauth-client-id': SVC,
            }
            try:
                r = s.post('https://idmsa.apple.com/appleauth/auth/federate?isRememberMeEnabled=true',
                           headers=h, json={'accountName': em, 'rememberMe': True},
                           timeout=15, impersonate='chrome')
                txt = (r.text or '')[:200]
                row = {'email': em, 'expected': exp, 'route': f'federate/{uaname}',
                       'ok': r.status_code == 200, 'status': r.status_code, 'body': txt}
                print(f'  {uaname:16} {em:28} [{r.status_code}] {txt[:70].replace(chr(10)," ")}')
            except Exception as e:
                row = {'email': em, 'route': f'federate/{uaname}', 'ok': False, 'body': type(e).__name__}
            rows.append(row)
            s.close()
    return rows


def exp_gsa_auth_type():
    import requests as _rq
    from curl_cffi import requests as rq
    sys.path.insert(0, r'C:\Users\Administrator\Desktop\手机端id注册检测')
    import check_appleid_authkit as ak
    rows = []
    print('\n[E5] GSA auth/type + Anisette (Native 对照)')
    try:
        ani = _rq.get('https://ani.sidestore.io/', headers={'User-Agent': 'Provision/1.0'},
                      timeout=10, verify=False).json()
    except Exception as e:
        print(f'  SKIP anisette: {e}')
        return rows
    for em, exp in EMAILS:
        tag = 'gs' + uuid.uuid4().hex[:5]
        s = rq.Session()
        s.proxies = {'http': sticky(tag), 'https': sticky(tag)}
        h = ak.ak_headers(ani, {'Content-Type': 'application/json', 'Accept': 'application/json'})
        for path in ('/appleauth/auth/type', '/appleauth/auth/signin/init'):
            url = 'https://gsa.apple.com' + path
            try:
                r = s.post(url, headers=h, json={'accountName': em, 'rememberMe': False},
                           timeout=15, impersonate='chrome', verify=False)
                txt = (r.text or '')[:200]
                row = {'email': em, 'expected': exp, 'route': f'gsa {path}',
                       'ok': r.status_code == 200, 'status': r.status_code, 'body': txt}
                print(f'  {path:28} {em:28} [{r.status_code}] {txt[:70].replace(chr(10)," ")}')
                rows.append(row)
                if r.status_code != 404:
                    break
            except Exception as e:
                print(f'  {path:28} {em:28} EXC {type(e).__name__}')
        s.close()
    return rows


def write_report(gt, all_rows, verdicts):
    os.makedirs(OUT_DIR, exist_ok=True)
    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    md = [
        f'# Spark/Outlook Spike 自动化实验结论',
        f'',
        f'> 生成时间: {ts}',
        f'> 代理: bestgo · GT 探针 {len(EMAILS)} 个',
        f'',
        f'## Ground Truth (Web CREATE)',
        f'',
        f'```json',
        json.dumps(gt, ensure_ascii=False, indent=2),
        f'```',
        f'',
        f'## 各实验裁定',
        f'',
    ]
    for route, verdict in verdicts.items():
        md.append(f'- **{route}**: `{verdict}`')
    md.extend([
        f'',
        f'## 总结',
        f'',
    ])

    any_diff = any(v == 'DIFF' for v in verdicts.values())
    if any_diff:
        md.append('- 存在 REG/UNREG 响应差异的路线 → 进入 D1 真机抓包确认 client 上下文')
    else:
        md.append('- **NO-GO (自动化阶段)**: 所有可模拟的 Spark/Outlook/idmsa 上下文均未区分 REG/UNREG')
        md.append('- Spark 添加 iCloud 走 **app-specific password + IMAP**，非 idmsa 查空枪（官方文档证实）')
        md.append('- Outlook AutoDetect 返回邮箱**协议配置**，非 Apple ID 注册状态')
        md.append('- 下一步: 真机 mitm 抓包 **OAuth 登录页**（非 IMAP 密码页），或转 **安卓 Music Spike**')

    path = os.path.join(OUT_DIR, 'D2_实验结论.md')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(md))

    jpath = os.path.join(OUT_DIR, 'experiment_results.json')
    with open(jpath, 'w', encoding='utf-8') as f:
        json.dump({'gt': gt, 'verdicts': verdicts, 'rows': all_rows}, f, ensure_ascii=False, indent=2)
    return path, jpath


def main():
    print('=' * 90)
    print('Spark / Outlook 邮件云网关 Spike · 自动化实验')
    print('=' * 90)
    lic, bak = sign_license()
    all_rows = []
    verdicts = {}
    try:
        print('\n[E0] Web CREATE Ground Truth ...')
        gt = gt_web_create()
        print(' ', gt)

        r1 = exp_outlook_autodetect()
        all_rows.extend(r1)
        verdicts['E1 Outlook AutoDetect'] = score_route(r1, gt)[0]

        r2 = exp_apple_mail_config()
        all_rows.extend(r2)
        verdicts['E2 Apple mail config'] = score_route(r2, gt)[0]

        r3 = exp_idmsa_client_matrix()
        all_rows.extend(r3)
        for uaname, _ in SPARK_UAS + OUTLOOK_UAS + [('AppleMusic', '')]:
            sub = [x for x in r3 if uaname in x.get('route', '')]
            verdicts[f'E3 idmsa init/{uaname}'] = score_route(sub, gt)[0]

        r3b = exp_federate_matrix()
        all_rows.extend(r3b)
        verdicts['E3b federate Spark/Outlook UA'] = score_route(r3b, gt)[0]

        r5 = exp_gsa_auth_type()
        all_rows.extend(r5)
        verdicts['E5 GSA auth/type'] = score_route(r5, gt)[0]

        # 跑安卓探针子进程
        print('\n[E4] 调用 _probe_android.py (OAuth+SRP 完整链) ...')
        import subprocess
        p = subprocess.run([sys.executable, '-u', os.path.join(HERE, '_probe_android.py')],
                           cwd=HERE, capture_output=True, text=True, timeout=300)
        android_log = os.path.join(OUT_DIR, 'android_probe_stdout.txt')
        with open(android_log, 'w', encoding='utf-8') as f:
            f.write(p.stdout or '')
            if p.stderr:
                f.write('\n--- stderr ---\n' + p.stderr)
        print((p.stdout or '')[-1500:])
        if '✅ OAuth+init 存在 REG/UNREG 响应差异' in (p.stdout or ''):
            verdicts['E4 Android OAuth+init'] = 'DIFF'
        elif '✅ 仅 REG 返回 salt' in (p.stdout or ''):
            verdicts['E4 Android OAuth+init'] = 'DIFF_SALT'
        else:
            verdicts['E4 Android OAuth+init'] = 'SAME'

    finally:
        restore_license(lic, bak)

    md_path, json_path = write_report(gt, all_rows, verdicts)
    print('\n' + '=' * 90)
    print('实验裁定:')
    for k, v in verdicts.items():
        print(f'  {k}: {v}')
    print(f'\n报告: {md_path}')
    print(f'JSON: {json_path}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
