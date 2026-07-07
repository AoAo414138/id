#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
治本验证运行器: 用「每令牌配额=2」的实锤, 令 max_uses=2(每令牌只打2枪就换新令牌),
彻底不再撞 503, 吞吐瓶颈从"validate 503墙"转回"init 拿令牌吞吐"。
对照多组 max_uses (2 / 3 / 300 旧默认), 同时段背靠背, 看 503重试 与 速度 的变化。
用法: python _run_fix.py [limit] [threads] [procs]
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
LIC_BAK = os.path.join(HERE, 'license.key.bak_fix')
PROXY = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'
LIMIT = sys.argv[1] if len(sys.argv) > 1 else '6000'
THREADS = sys.argv[2] if len(sys.argv) > 2 else '600'
PROCS = sys.argv[3] if len(sys.argv) > 3 else '18'


def _find_input():
    cands = [(e.path, e.stat().st_size) for e in os.scandir(INPUT_DIR)
             if e.is_file() and e.name.lower().endswith('.txt')]
    cands.sort(key=lambda x: -x[1])
    return cands[0][0] if cands else ''


INPUT = _find_input()


def run(max_uses, init_cc, tag):
    out = os.path.join(HERE, f'_fix_{max_uses}.txt')
    open(out, 'w').close()
    env = dict(os.environ)
    env['PYTHONUTF8'] = '1'
    env['PYTHONIOENCODING'] = 'utf-8'
    if init_cc:
        env['APPLE_INIT_CONCURRENCY'] = str(init_cc)
    cmd = [sys.executable, '-u', os.path.join(HERE, 'check_appleid_create.py'),
           INPUT, '--threads', THREADS, '--procs', PROCS,
           '--rate', '0', '--max-uses', str(max_uses), '--limit', LIMIT,
           '--proxy', PROXY, '-o', out]
    print(f'\n>>> {tag}: max_uses={max_uses} init_cc={init_cc or "默认"} ...', flush=True)
    subprocess.run(cmd, env=env, cwd=HERE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    rep = os.path.splitext(out)[0] + '_诊断报告' + os.path.splitext(out)[1]
    log = os.path.splitext(out)[0] + '_运行日志' + os.path.splitext(out)[1]
    spd = lat = reuse = rl503 = initf = '?'
    try:
        with open(rep, encoding='utf-8') as f:
            t = f.read()
        m = re.search(r'速度 ([\d.]+)/s \| 平均请求 ([\d.]+)s \| 会话复用 ([\d.]+)x', t)
        if m:
            spd, lat, reuse = m.groups()
        m2 = re.search(r'限流重试 \d+\(([\d.]+)%/封\)', t)
        if m2:
            rl503 = m2.group(1)
    except Exception:
        pass
    try:
        with open(log, encoding='utf-8') as f:
            last = [l for l in f if '【完成】' in l]
        if last:
            m3 = re.search(r'会话建立(\d+)/init失败(\d+)', last[-1])
            if m3:
                initf = f'建{m3.group(1)}/失败{m3.group(2)}'
    except Exception:
        pass
    print(f'    速度 {spd}/s | 平均延迟 {lat}s | 复用 {reuse}x | 限流重试 {rl503}%/封 | init {initf}')
    return (tag, max_uses, spd, lat, reuse, rl503, initf)


def main():
    import license_guard
    import keygen
    mc = license_guard.machine_code()
    if os.path.exists(LIC_DST):
        shutil.copy2(LIC_DST, LIC_BAK)
    with open(LIC_DST, 'w', encoding='utf-8') as f:
        f.write(keygen.make_license(mc))
    print(f'[授权] 临时自签 {mc} | 每组 {LIMIT} 封 · {THREADS}线程×{PROCS}进程')
    rows = []
    try:
        rows.append(run(2, 96, '治本(每令牌2枪即换)'))
        rows.append(run(3, 96, '对照 max_uses=3'))
        rows.append(run(300, None, '旧默认 max_uses=300'))
    finally:
        if os.path.exists(LIC_BAK):
            shutil.copy2(LIC_BAK, LIC_DST)
            os.remove(LIC_BAK)
        print('[授权] license.key 已还原')
    print('\n' + '=' * 80)
    print('治本对照汇总 (每令牌配额=2 的验证)')
    print('=' * 80)
    print(f'{"组":26} | {"max_uses":8} | {"速度/s":7} | {"延迟s":6} | {"复用x":6} | {"限流%/封":8} | init')
    print('-' * 80)
    for tag, mu, spd, lat, reuse, rl, initf in rows:
        print(f'{tag:26} | {mu:>8} | {spd:>7} | {lat:>6} | {reuse:>6} | {rl:>8} | {initf}')


if __name__ == '__main__':
    main()
