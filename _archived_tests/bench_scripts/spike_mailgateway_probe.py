#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Spark / Outlook 邮件云网关 Spike · D2 复现探针

用法:
  python spike_mailgateway_probe.py --app spark --endpoints docs/spike_spark_outlook/candidate_endpoints.json
  python spike_mailgateway_probe.py --app outlook --proxy host:port:user:pass

D1 未完成前本脚本仅输出占位提示；填入 candidate_endpoints.json 后自动跑 GT 探针。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
DOCS = os.path.join(HERE, 'docs', 'spike_spark_outlook')
DEFAULT_ENDPOINTS = os.path.join(DOCS, 'candidate_endpoints.json')

GT_EMAILS = [
    ('benchprobe0@testmail.local', 'UNREG'),
    ('benchprobe1@testmail.local', 'UNREG'),
    ('benchprobe2@testmail.local', 'UNREG'),
    ('slezak@aol.com', 'REG'),
    ('avantaje69@aol.com', 'UNREG'),
    ('flavionetoh6@aol.com', 'UNREG'),
]


def load_endpoints(path: str, app: str) -> list:
    if not os.path.isfile(path):
        return []
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    return data.get(app) or []


def classify_response(body: str, status: int, rules: dict) -> str:
    """按 D1 确认的 diff 规则判定；rules 来自 candidate_endpoints.json。"""
    if not rules:
        return '?'
    low = (body or '').lower()
    for label, spec in rules.items():
        if spec.get('status') and status not in spec['status']:
            continue
        if spec.get('body_contains') and not all(x.lower() in low for x in spec['body_contains']):
            continue
        if spec.get('body_excludes') and any(x.lower() in low for x in spec['body_excludes']):
            continue
        return label
    return 'UNK'


def probe_one(session, ep: dict, email: str, proxy_url: str) -> dict:
    from curl_cffi import requests as rq
    import check_appleid_create as eng

    t0 = time.time()
    row = {'email': email, 'gt': '', 'verdict': '?', 'http': 0, 'detail': '', 'ms': 0}
    url = ep.get('url', '')
    method = (ep.get('method') or 'POST').upper()
    headers = dict(ep.get('headers') or {})
    body_tpl = ep.get('body_template') or {}
    rules = ep.get('verdict_rules') or {}

    if not url:
        row['detail'] = 'missing url in endpoint config'
        return row

    body = json.loads(json.dumps(body_tpl).replace('{{email}}', email))
    pxy = eng._apply_sticky_proxy(proxy_url, 'mg' + uuid.uuid4().hex[:6])
    proxies = {'http': pxy, 'https': pxy}

    try:
        if method == 'GET':
            r = session.get(url, headers=headers, proxies=proxies, timeout=20,
                            impersonate='chrome', allow_redirects=False)
        else:
            r = session.post(url, headers=headers, json=body, proxies=proxies, timeout=20,
                             impersonate='chrome', allow_redirects=False)
        txt = r.text or ''
        row['http'] = r.status_code
        row['verdict'] = classify_response(txt, r.status_code, rules)
        row['detail'] = txt[:200]
    except Exception as e:
        row['detail'] = type(e).__name__ + ': ' + str(e)[:80]
    row['ms'] = int((time.time() - t0) * 1000)
    return row


def main():
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass

    ap = argparse.ArgumentParser(description='Spark/Outlook mail gateway spike probe')
    ap.add_argument('--app', choices=['spark', 'outlook'], required=True)
    ap.add_argument('--endpoints', default=DEFAULT_ENDPOINTS)
    ap.add_argument('--proxy', default='')
    ap.add_argument('-o', '--output', default=os.path.join(DOCS, 'spike_results.json'))
    args = ap.parse_args()

    eps = load_endpoints(args.endpoints, args.app)
    if not eps:
        print(f'[!] 未找到 {args.app} 端点配置: {args.endpoints}')
        print('    请先完成 D1 抓包，填写 docs/spike_spark_outlook/candidate_endpoints.json')
        print('    参见 docs/Spike_Spark_Outlook_抓包任务书.md §5.4')
        return 1

    sys.path.insert(0, HERE)
    import check_appleid_create as eng
    eng._ensure_secrets(HERE)
    proxy = eng.parse_proxy(args.proxy) if args.proxy else None
    if not proxy:
        try:
            with open(os.path.join(HERE, 'proxy_settings.json'), encoding='utf-8') as f:
                proxy = eng.parse_proxy(json.load(f).get('apple_proxy', ''))
        except Exception:
            pass

    from curl_cffi import requests as rq
    session = rq.Session()
    ep = eps[0]
    results = []
    correct = 0

    print(f'[*] App={args.app} endpoint={ep.get("url", "")[:60]}...')
    print(f'[*] Proxy={str(proxy)[:50]}...')
    print('-' * 72)

    for email, gt in GT_EMAILS:
        row = probe_one(session, ep, email, proxy)
        row['gt'] = gt
        ok = (row['verdict'] == gt) or (row['verdict'] == 'REG' and gt == 'REG') or (
            row['verdict'] == 'UNREG' and gt == 'UNREG')
        if ok:
            correct += 1
        mark = 'OK' if ok else 'MISS'
        print(f'  [{mark}] {email:32} GT={gt:5} → {row["verdict"]:5} HTTP{row["http"]} {row["ms"]}ms')
        results.append(row)

    print('-' * 72)
    print(f'判准: {correct}/{len(GT_EMAILS)}')
    os.makedirs(os.path.dirname(args.output) or '.', exist_ok=True)
    with open(args.output, 'w', encoding='utf-8') as f:
        json.dump({'app': args.app, 'endpoint': ep, 'results': results, 'accuracy': f'{correct}/{len(GT_EMAILS)}'},
                  f, ensure_ascii=False, indent=2)
    print(f'结果已写: {args.output}')
    return 0 if correct >= 5 else 2


if __name__ == '__main__':
    raise SystemExit(main())
