#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Web CREATE 极致优化 A/B 对照 — 5min × 2 模式。"""
import os
import sys
import time
import json
import shutil
import subprocess
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DURATION = int(os.environ.get('OPT_DURATION', '300'))
EMAILS = int(os.environ.get('OPT_EMAILS', '80000'))


def _emails(path, n):
    if os.path.exists(path):
        with open(path, encoding='utf-8', errors='ignore') as f:
            if sum(1 for _ in f) >= n:
                return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        for i in range(n):
            f.write(f'opt{i:07d}@testmail.local\n')


def _run(mode, env_extra, out_tag):
    import license_guard
    import keygen
    lic = os.path.join(HERE, 'license.key')
    bak = lic + '.bak_opt'
    if os.path.exists(lic):
        shutil.copy2(lic, bak)
    with open(lic, 'w', encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))

    em = os.path.join(r'C:\r2tmp', f'opt_emails_{out_tag}.txt')
    _emails(em, EMAILS)
    out = os.path.join(HERE, '_opt_ab', out_tag, 'out.txt')
    os.makedirs(os.path.dirname(out), exist_ok=True)

    proxy = json.load(open(os.path.join(HERE, 'proxy_settings.json'), encoding='utf-8'))['apple_proxy']

    if mode == 'mp_turbo':
        cmd = [
            sys.executable, '-u', os.path.join(HERE, 'check_appleid_create.py'),
            em, '--proxy', proxy,
            '--procs', '18', '--threads', '990', '--max-uses', '300', '--rate', '0',
            '-o', out,
        ]
    else:
        cmd = [
            sys.executable, '-u', os.path.join(HERE, 'check_appleid_create.py'),
            em, '--proxy', proxy,
            '--token-pool', '--token-pool-prod',
            '--threads', '990', '--max-uses', '300',
            '--init-rate', '30', '--token-producers', '16', '--token-queue-size', '400',
            '-o', out,
        ]

    env = os.environ.copy()
    env['PYTHONIOENCODING'] = 'utf-8'
    env['APPLE_TURBO'] = '1'
    env['APPLE_INIT_CONCURRENCY'] = '12'
    env.update(env_extra)

    print('\n' + '=' * 60)
    print('MODE:', mode, '|', out_tag)
    print('=' * 60)

    t0 = time.time()
    proc = subprocess.Popen(cmd, cwd=HERE, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding='utf-8', errors='replace')
    log_path = os.path.join(HERE, '_opt_ab', out_tag, 'run.log')
    stats = []
    try:
        while proc.poll() is None and time.time() - t0 < DURATION:
            line = proc.stdout.readline()
            if not line:
                time.sleep(0.1)
                continue
            with open(log_path, 'a', encoding='utf-8') as lf:
                lf.write(line)
            if '进度' in line and '/s' in line:
                print(line.strip()[:120])
                try:
                    spd = float(line.split('/s')[0].split()[-1])
                    stats.append({'t': time.time() - t0, 'qps': spd})
                except Exception:
                    pass
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=20)
    except Exception:
        proc.kill()

    wall = time.time() - t0
    steady = [s['qps'] for s in stats if s['t'] >= 120]
    med = sorted(steady)[len(steady) // 2] if steady else 0
    rep = {'mode': mode, 'wall': wall, 'steady_median_qps': med, 'samples': len(steady)}
    with open(os.path.join(HERE, '_opt_ab', out_tag, 'report.json'), 'w', encoding='utf-8') as f:
        json.dump(rep, f, indent=2)
    if os.path.exists(bak):
        shutil.copy2(bak, lic)
        os.remove(bak)
    return rep


def main():
    os.makedirs(os.path.join(HERE, '_opt_ab'), exist_ok=True)
    r1 = _run('mp_turbo', {}, datetime.now().strftime('%H%M_mp'))
    r2 = _run('token_prod', {}, datetime.now().strftime('%H%M_tp'))
    print('\n' + '#' * 60)
    print('A mp_turbo 18×990:', r1)
    print('B token-pool-prod:', r2)
    winner = 'mp_turbo' if r1.get('steady_median_qps', 0) >= r2.get('steady_median_qps', 0) else 'token_prod'
    print('WINNER:', winner)


if __name__ == '__main__':
    main()
