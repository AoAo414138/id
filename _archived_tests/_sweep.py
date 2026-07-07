#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
并发甜点扫描 (今日实况): 用新引擎(curl_cffi+sticky)在同一时段背靠背跑多档并发,
找出「validate 503 墙」今天到底在哪一档塌陷, 以及哪一档能把 有效吞吐/延迟 拉回。
每档小样本, 打印: 速度 / 平均请求延迟 / 复用 / 限流重试%/封 / init失败。
吞吐 ≈ 有效并发 ÷ 平均延迟 × 成功率; 找"限流骤降 且 延迟回落"的那一档 = 今日甜点。
"""
import os
import sys
import shutil
import subprocess
import re

HERE = os.path.dirname(os.path.abspath(__file__))
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

INPUT_DIR = r'C:\Users\Administrator\Desktop\毛'
LIC_DST = os.path.join(HERE, 'license.key')
LIC_BAK = os.path.join(HERE, 'license.key.bak_sweep')
PROXY = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'

# (总并发, 进程数, 每档样本)  —— 低→高, 观察墙在哪塌
GRID = [
    (120, 6, 1500),
    (300, 10, 2500),
    (600, 18, 3000),
    (1000, 28, 3500),
    (1500, 40, 4000),
]
if len(sys.argv) > 1:   # 传 'quick' 用更小样本快速过一遍
    if sys.argv[1] == 'quick':
        GRID = [(120, 6, 800), (300, 10, 1200), (600, 18, 1500),
                (1000, 28, 1800), (1500, 40, 2000)]


def _find_input():
    cands = [(e.path, e.stat().st_size) for e in os.scandir(INPUT_DIR)
             if e.is_file() and e.name.lower().endswith('.txt')]
    cands.sort(key=lambda x: -x[1])
    return cands[0][0] if cands else ''


INPUT = _find_input()


def run(threads, procs, limit):
    out = os.path.join(HERE, f'_sweep_{threads}.txt')
    open(out, 'w').close()
    env = dict(os.environ)
    env['PYTHONUTF8'] = '1'
    env['PYTHONIOENCODING'] = 'utf-8'
    cmd = [sys.executable, '-u', os.path.join(HERE, 'check_appleid_create.py'),
           INPUT, '--threads', str(threads), '--procs', str(procs),
           '--rate', '0', '--max-uses', '300', '--limit', str(limit),
           '--proxy', PROXY, '-o', out]
    subprocess.run(cmd, env=env, cwd=HERE,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rep = os.path.splitext(out)[0] + '_诊断报告' + os.path.splitext(out)[1]
    spd = lat = reuse = rl = '?'
    try:
        with open(rep, encoding='utf-8') as f:
            t = f.read()
        m = re.search(r'速度 ([\d.]+)/s \| 平均请求 ([\d.]+)s \| 会话复用 ([\d.]+)x', t)
        if m:
            spd, lat, reuse = m.group(1), m.group(2), m.group(3)
        m2 = re.search(r'限流重试 \d+\(([\d.]+)%/封\)', t)
        if m2:
            rl = m2.group(1)
        m3 = re.search(r'主导瓶颈: (.+?) \(', t)
        dom = m3.group(1) if m3 else '?'
    except Exception:
        dom = '?'
    return spd, lat, reuse, rl, dom


def main():
    import license_guard
    import keygen
    mc = license_guard.machine_code()
    if os.path.exists(LIC_DST):
        shutil.copy2(LIC_DST, LIC_BAK)
    with open(LIC_DST, 'w', encoding='utf-8') as f:
        f.write(keygen.make_license(mc))
    print(f'[授权] 临时自签 {mc} (跑完还原)')
    print(f'输入: {INPUT}')
    rows = []
    try:
        for th, pr, lim in GRID:
            print(f'\n>>> 跑并发档 {th} ({pr}进程×~{max(1,(th+pr-1)//pr)}线程), 样本 {lim} ...', flush=True)
            spd, lat, reuse, rl, dom = run(th, pr, lim)
            rows.append((th, spd, lat, reuse, rl, dom))
            print(f'    速度 {spd}/s | 平均延迟 {lat}s | 复用 {reuse}x | 限流 {rl}%/封 | 主导 {dom}')
    finally:
        if os.path.exists(LIC_BAK):
            shutil.copy2(LIC_BAK, LIC_DST)
            os.remove(LIC_BAK)
        print('[授权] license.key 已还原')

    print('\n' + '=' * 78)
    print('并发甜点扫描汇总 (今日实况, curl_cffi+sticky)')
    print('=' * 78)
    print(f'{"并发":>6} | {"速度/s":>7} | {"平均延迟s":>9} | {"复用x":>6} | {"限流%/封":>8} | 主导瓶颈')
    print('-' * 78)
    for th, spd, lat, reuse, rl, dom in rows:
        print(f'{th:>6} | {spd:>7} | {lat:>9} | {reuse:>6} | {rl:>8} | {dom}')


if __name__ == '__main__':
    main()
