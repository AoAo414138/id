#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Web CREATE 10 分钟稳态长跑 — 18×55 / max_uses=300 / bestgo
前 60s 预热不计；3–10min 每 30s 快照；3min 熔断检测。
"""
import os
import sys
import time
import json
import shutil
import subprocess
import threading
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DURATION_SEC = int(os.environ.get('BENCH_DURATION', '600'))
WARMUP_SEC = 60
SNAPSHOT_FROM = 180
SNAPSHOT_INTERVAL = 30
PROCS = int(os.environ.get('BENCH_PROCS', '18'))
THREADS = int(os.environ.get('BENCH_THREADS', '990'))
MAX_USES = int(os.environ.get('BENCH_MAX_USES', '300'))
EMAIL_COUNT = int(os.environ.get('BENCH_EMAILS', '250000'))
ABORT_QPS_FLOOR = 5.0
ABORT_LATENCY_SEC = 5.0


def _load_proxy():
    import json as _j
    p = os.path.join(HERE, 'proxy_settings.json')
    if os.path.exists(p):
        with open(p, encoding='utf-8') as f:
            return _j.load(f).get('apple_proxy', '')
    return 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'


def _ensure_license():
    import license_guard
    import keygen
    lic = os.path.join(HERE, 'license.key')
    bak = lic + '.bak_steady'
    if os.path.exists(lic):
        shutil.copy2(lic, bak)
    with open(lic, 'w', encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    return lic, bak


def _gen_emails(path: str, n: int):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        with open(path, encoding='utf-8', errors='ignore') as f:
            lines = sum(1 for _ in f)
        if lines >= n:
            print(f'[emails] 复用已有 {path} ({lines} 行)')
            return lines
    print(f'[emails] 生成 {n} 行 → {path}')
    with open(path, 'w', encoding='utf-8') as f:
        for i in range(n):
            f.write(f'steady{i:07d}@testmail.local\n')
            if i and i % 50000 == 0:
                print(f'  ... {i}/{n}')
    return n


def _parse_stats_line(line: str) -> dict:
    """解析 [STATS] 进度行。"""
    out = {}
    if '进度' not in line or '/s' not in line:
        return out
    try:
        part = line.split('进度', 1)[1]
        done_part, rest = part.split('|', 1)
        done_s, spd_s = done_part.strip().split()
        done_cur, done_tot = done_s.split('/')
        spd = float(spd_s.replace('/s', ''))
        out['done'] = int(done_cur)
        out['total'] = int(done_tot)
        out['qps'] = spd
        if '复用' in rest:
            seg = rest.split('复用', 1)[1]
            out['reuse'] = float(seg.split('x', 1)[0].strip())
        if '平均请求' in rest:
            seg = rest.split('平均请求', 1)[1]
            out['avg_lat'] = float(seg.split('s', 1)[0].strip())
        if 'init成功' in rest:
            seg = rest.split('init成功', 1)[1].split('复用', 1)[0]
            ok, fail = seg.split('/失败')
            out['init_ok'] = int(ok.strip())
            out['init_fail'] = int(fail.strip())
        if '限流' in rest:
            seg = rest.split('限流', 1)[1].split('/网络', 1)[0]
            out['retry_rl'] = int(seg.strip())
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
    out_dir = os.path.join(HERE, '_steady_10m', run_tag)
    os.makedirs(out_dir, exist_ok=True)
    email_path = os.path.join(r'C:\r2tmp', f'steady_10m_{run_tag}.txt')
    out_file = os.path.join(out_dir, 'steady_out.txt')
    snap_file = os.path.join(out_dir, 'snapshots.jsonl')
    report_file = os.path.join(out_dir, 'steady_report.json')
    log_guess = out_file.replace('.txt', '_运行日志.txt')

    lic, lic_bak = _ensure_license()
    proxy = _load_proxy()
    n_emails = _gen_emails(email_path, EMAIL_COUNT)

    os.environ['PYTHONIOENCODING'] = 'utf-8'
    os.environ['APPLE_TURBO'] = os.environ.get('APPLE_TURBO', '1')
    os.environ['APPLE_KEEPALIVE'] = os.environ.get('APPLE_KEEPALIVE', '0')
    os.environ['APPLE_INIT_CONCURRENCY'] = os.environ.get('APPLE_INIT_CONCURRENCY', '12')
    os.environ['APPLE_VALIDATE_INPLACE_RETRY'] = os.environ.get('APPLE_VALIDATE_INPLACE_RETRY', '6')
    os.environ['APPLE_PRINT_INTERVAL'] = '0.2'

    cmd = [
        sys.executable, '-u',
        os.path.join(HERE, 'check_appleid_create.py'),
        email_path,
        '--proxy', proxy,
        '--procs', str(PROCS),
        '--threads', str(THREADS),
        '--max-uses', str(MAX_USES),
        '--rate', '0',
        '--retries', '0',
        '-o', out_file,
    ]

    meta = {
        'run_tag': run_tag,
        'procs': PROCS,
        'threads': THREADS,
        'max_uses': MAX_USES,
        'proxy': proxy.split('@')[-1] if '@' in proxy else proxy[:40],
        'emails': n_emails,
        'duration_target': DURATION_SEC,
        'keepalive': os.environ.get('APPLE_KEEPALIVE', '0') == '1',
        'turbo': os.environ.get('APPLE_TURBO', '0') == '1',
        'started_at': datetime.now().isoformat(),
    }
    print('=' * 72)
    print('Web CREATE 10min 稳态长跑')
    print(json.dumps(meta, ensure_ascii=False, indent=2))
    print('=' * 72)

    proc = subprocess.Popen(
        cmd, cwd=HERE,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding='utf-8', errors='replace',
    )

    t0 = time.time()
    snapshots = []
    abort_reason = None
    last_stats = {}
    log_lines = []
    lock = threading.Lock()

    def _reader():
        for line in proc.stdout:
            line = line.rstrip('\n')
            with lock:
                log_lines.append(line)
            try:
                print(line, flush=True)
            except UnicodeEncodeError:
                print(line.encode('utf-8', errors='replace').decode('utf-8', errors='replace'),
                      flush=True)

    threading.Thread(target=_reader, daemon=True).start()

    next_snap = SNAPSHOT_FROM
    while proc.poll() is None:
        elapsed = time.time() - t0
        if elapsed >= DURATION_SEC:
            print(f'\n[monitor] 已达 {DURATION_SEC}s，终止子进程')
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
            break

        # 读 stats 日志
        stats_path = log_guess if os.path.exists(log_guess) else None
        if stats_path:
            try:
                with open(stats_path, encoding='utf-8', errors='replace') as f:
                    for ln in f:
                        if '[STATS]' in ln or ln.startswith('[') and '进度' in ln:
                            p = _parse_stats_line(ln.replace('[STATS]', ''))
                            if p:
                                last_stats = p
            except Exception:
                pass

        # 3min 熔断
        if elapsed >= SNAPSHOT_FROM and last_stats:
            qps = last_stats.get('qps', 0)
            lat = last_stats.get('avg_lat', 0)
            if qps < ABORT_QPS_FLOOR and lat > ABORT_LATENCY_SEC:
                abort_reason = f'3min熔断: QPS={qps:.1f}<{ABORT_QPS_FLOOR}, lat={lat:.1f}s>{ABORT_LATENCY_SEC}s'
                print(f'\n[monitor] {abort_reason}')
                proc.terminate()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                break

        # 30s 快照（3–10min）
        if elapsed >= next_snap and last_stats:
            snap = {'t': round(elapsed, 1), **last_stats, 'phase': 'steady' if elapsed >= WARMUP_SEC else 'warmup'}
            snapshots.append(snap)
            with open(snap_file, 'a', encoding='utf-8') as f:
                f.write(json.dumps(snap, ensure_ascii=False) + '\n')
            print(f'\n[SNAPSHOT t={elapsed:.0f}s] QPS={snap.get("qps")} reuse={snap.get("reuse")}x '
                  f'lat={snap.get("avg_lat")}s init_fail={snap.get("init_fail")}', flush=True)
            next_snap += SNAPSHOT_INTERVAL

        time.sleep(5)

    wall = time.time() - t0
    steady_snaps = [s for s in snapshots if s['t'] >= SNAPSHOT_FROM]
    steady_qps = [s['qps'] for s in steady_snaps if 'qps' in s]
    steady_reuse = [s['reuse'] for s in steady_snaps if 'reuse' in s]

    import statistics
    report = {
        **meta,
        'wall_sec': round(wall, 1),
        'aborted': abort_reason,
        'final_stats': last_stats,
        'steady_snapshots': len(steady_snaps),
        'steady_qps_median': statistics.median(steady_qps) if steady_qps else None,
        'steady_qps_mean': statistics.mean(steady_qps) if steady_qps else None,
        'steady_reuse_median': statistics.median(steady_reuse) if steady_reuse else None,
        'steady_reuse_mean': statistics.mean(steady_reuse) if steady_reuse else None,
        'verdict': None,
    }

    sq = report['steady_qps_median'] or 0
    sr = report['steady_reuse_median'] or 0
    if abort_reason:
        report['verdict'] = 'ABORT 代理长跑频控'
    elif sq >= 400 and sr >= 50:
        report['verdict'] = 'PASS 500/s 产能兑现'
    elif sq >= 200 and sr >= 20:
        report['verdict'] = 'PARTIAL 200-400/s 可调优'
    elif sq >= 50:
        report['verdict'] = 'WARN 50-200/s 代理/503 受限'
    else:
        report['verdict'] = 'FAIL 稳态低于 50/s'

    with open(report_file, 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    log_out = os.path.join(out_dir, 'stdout.log')
    with open(log_out, 'w', encoding='utf-8') as f:
        with lock:
            f.write('\n'.join(log_lines))

    print('\n' + '#' * 72)
    print(f'墙钟 {wall:.1f}s | 稳态 QPS median={report["steady_qps_median"]} | reuse median={report["steady_reuse_median"]}x')
    print(f'裁决: {report["verdict"]}')
    print(f'报告: {report_file}')

    if os.path.exists(lic_bak):
        shutil.copy2(lic_bak, lic)
        os.remove(lic_bak)


if __name__ == '__main__':
    main()
