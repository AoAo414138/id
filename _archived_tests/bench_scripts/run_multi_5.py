#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""5 路并行分片 — 每路独立 18×990，同代理或 proxies.json 多账号。"""
import os
import sys
import time
import json
import shutil
import subprocess
import threading
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
SHARDS = int(os.environ.get('MULTI_SHARDS', '5'))
PROCS = int(os.environ.get('BENCH_PROCS', '18'))
THREADS = int(os.environ.get('BENCH_THREADS', '990'))
MAX_USES = int(os.environ.get('BENCH_MAX_USES', '300'))
DURATION = int(os.environ.get('BENCH_DURATION', '300'))
EMAIL_COUNT = int(os.environ.get('BENCH_EMAILS', '250000'))


def _ensure_license():
    import license_guard
    import keygen
    lic = os.path.join(HERE, 'license.key')
    if os.path.exists(lic):
        shutil.copy2(lic, lic + '.bak_multi5')
    with open(lic, 'w', encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))


def _load_proxies():
    """proxies.json: [{\"id\":0,\"proxy\":\"host:port:user:pass\"}, ...] 缺省则全用 apple_proxy。"""
    pj = os.path.join(HERE, 'proxies.json')
    base = ''
    ps = os.path.join(HERE, 'proxy_settings.json')
    if os.path.exists(ps):
        with open(ps, encoding='utf-8') as f:
            base = json.load(f).get('apple_proxy', '')
    if os.path.exists(pj):
        with open(pj, encoding='utf-8') as f:
            items = json.load(f)
        return [x.get('proxy', base) for x in items[:SHARDS]]
    return [base] * SHARDS


def _gen_emails(path: str, n: int):
    if os.path.exists(path):
        with open(path, encoding='utf-8', errors='ignore') as f:
            if sum(1 for _ in f) >= n:
                return path
    print(f'[emails] 生成 {n} 行 → {path}')
    with open(path, 'w', encoding='utf-8') as f:
        for i in range(n):
            f.write(f'multi5_{i:07d}@testmail.local\n')
    return path


def _split_shards(src: str, shard_dir: str, n: int):
    os.makedirs(shard_dir, exist_ok=True)
    paths = [os.path.join(shard_dir, f'shard_{i}.txt') for i in range(n)]
    buckets = [open(p, 'w', encoding='utf-8') for p in paths]
    gi = 0
    with open(src, encoding='utf-8', errors='ignore') as f:
        for line in f:
            e = line.strip()
            if not e or '@' not in e:
                continue
            buckets[gi % n].write(e + '\n')
            gi += 1
    for b in buckets:
        b.close()
    counts = []
    for p in paths:
        with open(p, encoding='utf-8') as f:
            counts.append(sum(1 for _ in f))
    return paths, counts, gi


def _parse_stats_line(line: str) -> dict:
    out = {}
    if '进度' not in line or '/s' not in line:
        return out
    try:
        part = line.split('进度', 1)[1]
        done_part, rest = part.split('|', 1)
        done_s, spd_s = done_part.strip().split()
        done_cur, done_tot = done_s.split('/')
        out['done'] = int(done_cur)
        out['total'] = int(done_tot)
        out['qps'] = float(spd_s.replace('/s', ''))
        if '复用' in rest:
            out['reuse'] = float(rest.split('复用', 1)[1].split('x', 1)[0].strip())
        if '平均请求' in rest:
            out['avg_lat'] = float(rest.split('平均请求', 1)[1].split('s', 1)[0].strip())
    except Exception:
        pass
    return out


def main():
    if hasattr(sys.stdout, 'reconfigure'):
        try:
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass

    run_tag = datetime.now().strftime('%Y%m%d_%H%M%S')
    out_root = os.path.join(HERE, '_multi_5', run_tag)
    os.makedirs(out_root, exist_ok=True)

    _ensure_license()
    proxies = _load_proxies()
    src = _gen_emails(os.path.join(r'C:\r2tmp', f'multi5_src_{run_tag}.txt'), EMAIL_COUNT)
    shard_dir = os.path.join(out_root, 'shards')
    shard_paths, shard_counts, total = _split_shards(src, shard_dir, SHARDS)

    os.environ['PYTHONIOENCODING'] = 'utf-8'
    os.environ['APPLE_TURBO'] = os.environ.get('APPLE_TURBO', '1')
    os.environ['APPLE_INIT_CONCURRENCY'] = os.environ.get('APPLE_INIT_CONCURRENCY', '12')

    meta = {
        'run_tag': run_tag,
        'shards': SHARDS,
        'procs_per_shard': PROCS,
        'threads_per_shard': THREADS,
        'max_uses': MAX_USES,
        'total_emails': total,
        'shard_counts': shard_counts,
        'proxies': [p.split(':')[2][:20] + '...' if p else '' for p in proxies],
        'duration': DURATION,
    }
    with open(os.path.join(out_root, 'meta.json'), 'w', encoding='utf-8') as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    print('=' * 72)
    print(f'5 路并行分片压测 | 每路 {PROCS}×{THREADS // PROCS} ≈ {THREADS} 并发')
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    print('=' * 72)

    procs = []
    log_paths = []
    for i in range(SHARDS):
        out_file = os.path.join(out_root, f'out_shard{i}.txt')
        log_guess = out_file.replace('.txt', '_运行日志.txt')
        log_paths.append(log_guess)
        proxy = proxies[i] if i < len(proxies) else proxies[0]
        cmd = [
            sys.executable, '-u',
            os.path.join(HERE, 'check_appleid_create.py'),
            shard_paths[i],
            '--proxy', proxy,
            '--procs', str(PROCS),
            '--threads', str(THREADS),
            '--max-uses', str(MAX_USES),
            '--rate', '0',
            '--retries', '0',
            '-o', out_file,
        ]
        print(f'[launch] shard {i}: {shard_counts[i]} 邮箱 | proxy {proxy[:50]}...')
        p = subprocess.Popen(
            cmd, cwd=HERE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        procs.append((i, p))

    t0 = time.time()
    snapshots = []
    last_agg = {}

    while time.time() - t0 < DURATION:
        time.sleep(15)
        elapsed = time.time() - t0
        agg = {'done': 0, 'qps_sum': 0.0, 'reuse_sum': 0.0, 'n': 0, 'avg_lat_sum': 0.0}
        for i, lp in enumerate(log_paths):
            if not os.path.exists(lp):
                continue
            try:
                last_line = ''
                with open(lp, encoding='utf-8', errors='replace') as f:
                    for ln in f:
                        if '进度' in ln and '/s' in ln:
                            last_line = ln
                p = _parse_stats_line(last_line.replace('[STATS]', ''))
                if p:
                    agg['done'] += p.get('done', 0)
                    agg['qps_sum'] += p.get('qps', 0)
                    agg['reuse_sum'] += p.get('reuse', 0)
                    agg['avg_lat_sum'] += p.get('avg_lat', 0)
                    agg['n'] += 1
            except Exception:
                pass
        alive = sum(1 for _, p in procs if p.poll() is None)
        snap = {
            't': round(elapsed, 1),
            'alive_shards': alive,
            'done_total': agg['done'],
            'qps_sum': round(agg['qps_sum'], 1),
            'qps_avg_per_shard': round(agg['qps_sum'] / max(agg['n'], 1), 1),
            'reuse_avg': round(agg['reuse_sum'] / max(agg['n'], 1), 2),
            'avg_lat': round(agg['avg_lat_sum'] / max(agg['n'], 1), 2),
        }
        snapshots.append(snap)
        last_agg = snap
        print(f"[agg] t={snap['t']}s alive={alive}/{SHARDS} "
              f"done={snap['done_total']} QPS合计={snap['qps_sum']}/s "
              f"均/shard={snap['qps_avg_per_shard']}/s 复用={snap['reuse_avg']}x")

    print(f'\n[monitor] {DURATION}s 到，终止 {SHARDS} 路子进程...')
    for i, p in procs:
        if p.poll() is None:
            p.terminate()
    time.sleep(3)
    for i, p in procs:
        if p.poll() is None:
            p.kill()

    report = {
        'meta': meta,
        'snapshots': snapshots,
        'final': last_agg,
        'ended_at': datetime.now().isoformat(),
    }
    rp = os.path.join(out_root, 'multi5_report.json')
    with open(rp, 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f'\n报告 → {rp}')
    print(f"最终合计 QPS ≈ {last_agg.get('qps_sum', 0)}/s (5 路加总)")


if __name__ == '__main__':
    main()
