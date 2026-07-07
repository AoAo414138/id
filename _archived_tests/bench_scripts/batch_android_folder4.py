#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对指定邮箱列表跑安卓 signin/init 批量判空。"""
import os
import sys
import json
import time
import threading
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

from bench_android_500 import _shot, _init_engine, IPROCKET

INPUT = r'C:\Users\Administrator\Desktop\新建文件夹 (4)\AppleID批量检测结果.txt'
OUTDIR = r'C:\Users\Administrator\Desktop\新建文件夹 (4)'
WORKERS = 80


def main():
    with open(INPUT, encoding='utf-8', errors='ignore') as f:
        emails = [ln.strip() for ln in f if '@' in ln.strip()]
    print('[batch] 邮箱数: %d | 并发: %d' % (len(emails), WORKERS))

    eng = _init_engine()
    base = eng.parse_proxy(IPROCKET)
    rows = []
    lock = threading.Lock()
    done = [0]
    t0 = time.time()

    def work(em):
        lab, j = _shot(base, em)
        row = {
            'email': em,
            'verdict': lab,
            'iteration': j.get('iteration') if isinstance(j, dict) else None,
            'protocol': j.get('protocol') if isinstance(j, dict) else None,
        }
        with lock:
            done[0] += 1
            if done[0] % 100 == 0 or done[0] == len(emails):
                el = max(0.1, time.time() - t0)
                print('  进度 %d/%d  %.1f/s' % (done[0], len(emails), done[0] / el))
        return row

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = [ex.submit(work, em) for em in emails]
        for fut in as_completed(futs):
            rows.append(fut.result())

    el = max(0.1, time.time() - t0)
    rows.sort(key=lambda r: emails.index(r['email']) if r['email'] in emails else 0)

    reg = sum(1 for r in rows if r['verdict'] == 'reg')
    unreg = sum(1 for r in rows if r['verdict'] == 'unreg')
    err = sum(1 for r in rows if r['verdict'].startswith('err'))
    http503 = sum(1 for r in rows if r['verdict'] == 'http503')
    ambig = sum(1 for r in rows if r['verdict'] == 'ambig')
    other = len(rows) - reg - unreg - err - http503 - ambig

    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    out_txt = os.path.join(OUTDIR, 'android_init_检测结果_%s.txt' % ts)
    out_reg = os.path.join(OUTDIR, 'android_init_已注册_%s.txt' % ts)
    out_unreg = os.path.join(OUTDIR, 'android_init_未注册_%s.txt' % ts)
    out_json = os.path.join(OUTDIR, 'android_init_报告_%s.json' % ts)

    with open(out_txt, 'w', encoding='utf-8') as f:
        f.write('email\tverdict\titeration\tprotocol\n')
        for r in rows:
            f.write('%s\t%s\t%s\t%s\n' % (r['email'], r['verdict'], r['iteration'], r['protocol']))

    with open(out_reg, 'w', encoding='utf-8') as f:
        for r in rows:
            if r['verdict'] == 'reg':
                f.write(r['email'] + '\n')

    with open(out_unreg, 'w', encoding='utf-8') as f:
        for r in rows:
            if r['verdict'] == 'unreg':
                f.write(r['email'] + '\n')

    summary = {
        'input': INPUT,
        'total': len(rows),
        'elapsed_s': round(el, 1),
        'rps': round(len(rows) / el, 1),
        'registered': reg,
        'unregistered': unreg,
        'http503': http503,
        'err': err,
        'ambig': ambig,
        'other': other,
        'outputs': {'all': out_txt, 'reg': out_reg, 'unreg': out_unreg, 'json': out_json},
    }
    with open(out_json, 'w', encoding='utf-8') as f:
        json.dump({'summary': summary, 'rows': rows}, f, ensure_ascii=False, indent=2)

    print('\n=== 完成 ===')
    print('总数: %d | 耗时: %.1fs | 速度: %.1f/s' % (len(rows), el, len(rows) / el))
    print('已注册(REG): %d | 未注册(UNREG): %d | 503: %d | err: %d | 不可判: %d | 其他: %d'
          % (reg, unreg, http503, err, ambig, other))
    print('结果: %s' % out_txt)
    print('已注册: %s' % out_reg)
    print('未注册: %s' % out_unreg)


if __name__ == '__main__':
    main()
