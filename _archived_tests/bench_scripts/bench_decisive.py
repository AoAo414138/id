#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""判决实验:用"保持一个变量、翻转另一个"的单变量对照,定死吞吐根因。

背景:历史上"把 slot 从 500 降到 200,成功率翻倍"的实验同时改了 4 个变量
(Session 数 / 客户端线程 / 账号并发压力 / 需要的 IP 深度),无法隔离任何单因,
却被当成"Session 池是主因"的确证。本脚本把它拆成三个各自只动一个变量的对照:

  EXP1  IP 独立性     —— bestgo vs iprocket 出口池是否真独立(不碰 Apple,近乎免费)
  EXP2  线程隔离       —— 只动 --threads,其余全锁死;测"客户端线程是不是墙"
  EXP3  账号叠加       —— 只动"账号个数",总并发锁死;测"独立容量能不能叠加"

三者合起来给出一张决策矩阵(见文末 verdict),直接回答:
  能否到 500/s?墙在客户端还是 Apple 账号级?加账号有没有用?

伦理/成本:EXP2/EXP3 打 Apple 用的是随机 @example.com 假邮箱,只测限流速率,
不枚举任何真实账号;每格窗口很短(默认 90~135s),总时长约 12 分钟。

用法:
  python bench_decisive.py                # 跑全部三个实验
  python bench_decisive.py --only ip      # 只跑 EXP1(免费,先验证代理是否活)
  python bench_decisive.py --only threads # 只跑 EXP2
  python bench_decisive.py --only stack   # 只跑 EXP3
环境变量可调:DEC_WARMUP(默认75) DEC_STEADY(默认60) DEC_IP_N(默认40)
"""
import os
import re
import sys
import json
import time
import uuid
import shutil
import argparse
import threading
import subprocess
import multiprocessing as mp
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# ── 两个待测账号(与 _probe_ip_overlap.py / _probe_stack_accounts.py 一致)──
IPROCKET = 'unlimited.iprocket.io:12000:USERpcVTjw-zone-custom:5DZ7S6'
BESTGO = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'

WARMUP = int(os.environ.get('DEC_WARMUP', '75'))   # 稳态判读前的预热秒数(引擎约 75s 进稳态)
STEADY = int(os.environ.get('DEC_STEADY', '60'))   # 预热后再采样多少秒取中位数
IP_N = int(os.environ.get('DEC_IP_N', '40'))       # EXP1 每账号拉多少个出口 IP
OUTDIR = os.path.join(HERE, '_decisive')


def _ensure_license():
    """写一张本机 license,保证子进程/引擎能过授权闸门(与各 probe 同法)。"""
    import license_guard
    import keygen
    lic = os.path.join(HERE, 'license.key')
    with open(lic, 'w', encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))


def _log(msg):
    print(f'[{datetime.now().strftime("%H:%M:%S")}] {msg}', flush=True)


# ══════════════════════════════════════════════════════════════════════
# EXP1 —— IP 独立性:两账号出口池是否真独立(不碰 Apple)
# ══════════════════════════════════════════════════════════════════════
def _pull_ips(proxy_raw, n, label):
    import check_appleid_create as eng
    from curl_cffi import requests as rq
    base = eng.parse_proxy(proxy_raw)
    ips, lock = set(), threading.Lock()

    def one(i):
        tag = f'{label}{i}_{uuid.uuid4().hex[:5]}'
        pxy = eng._apply_sticky_proxy(base, tag)
        try:
            r = rq.get('https://api.ipify.org?format=json',
                       proxies={'http': pxy, 'https': pxy}, timeout=15, impersonate='chrome')
            if r.status_code == 200:
                ip = r.json().get('ip', '')
                if ip:
                    with lock:
                        ips.add(ip)
        except Exception:
            pass

    ths = [threading.Thread(target=one, args=(i,)) for i in range(n)]
    for t in ths:
        t.start()
    for t in ths:
        t.join()
    return ips


def exp1_ip_independence():
    _log('EXP1 IP 独立性:各拉 %d 个出口 IP(打 ipify,不碰 Apple)…' % IP_N)
    ip_bg = _pull_ips(BESTGO, IP_N, 'BG')
    _log('  bestgo   拉到 %d 个不同 IP' % len(ip_bg))
    ip_ip = _pull_ips(IPROCKET, IP_N, 'IP')
    _log('  iprocket 拉到 %d 个不同 IP' % len(ip_ip))

    sub = lambda ip: '.'.join(ip.split('.')[:2])
    inter_ip = ip_bg & ip_ip
    sub_bg, sub_ip = {sub(x) for x in ip_bg}, {sub(x) for x in ip_ip}
    inter_sub = sub_bg & sub_ip

    denom_ip = max(1, min(len(ip_bg), len(ip_ip)))
    denom_sub = max(1, min(len(sub_bg), len(sub_ip)))
    ov_ip = len(inter_ip) / denom_ip
    ov_sub = len(inter_sub) / denom_sub
    independent = not (ov_ip > 0.1 or ov_sub > 0.3)

    res = {
        'bestgo_ips': len(ip_bg), 'iprocket_ips': len(ip_ip),
        'ip_overlap_count': len(inter_ip), 'ip_overlap_ratio': round(ov_ip, 3),
        'subnet16_bestgo': len(sub_bg), 'subnet16_iprocket': len(sub_ip),
        'subnet16_overlap_count': len(inter_sub), 'subnet16_overlap_ratio': round(ov_sub, 3),
        'independent': independent,
    }
    _log('  IP 交集 %d(%.0f%%) | /16 子网交集 %d(%.0f%%) → %s'
         % (len(inter_ip), ov_ip * 100, len(inter_sub), ov_sub * 100,
            '两池独立' if independent else '共享上游池'))
    if len(ip_bg) == 0 or len(ip_ip) == 0:
        res['warning'] = '有账号一个 IP 都没拉到,代理可能失效——EXP2/EXP3 结果不可信'
        _log('  ⚠ ' + res['warning'])
    return res


# ══════════════════════════════════════════════════════════════════════
# EXP2 —— 线程隔离:只动 --threads,其余全锁死
# ══════════════════════════════════════════════════════════════════════
_PROG = re.compile(r'进度\s+\d+/\d+\s+([\d.]+)/s')


def _gen_emails(path, n):
    if os.path.exists(path):
        with open(path, encoding='utf-8', errors='ignore') as f:
            if sum(1 for _ in f) >= n:
                return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        for _ in range(n):
            f.write('dec_%s@example.com\n' % uuid.uuid4().hex[:12])


def _run_engine_cell(threads, tag):
    """单格:固定 token 配置,只把 --threads 设成给定值,跑一段时间抓稳态 QPS。
    每格独立子进程 → 引擎的模块级全局状态(闸门/统计)天然干净。"""
    em = os.path.join(OUTDIR, 'emails_%s.txt' % tag)
    _gen_emails(em, 60000)
    out = os.path.join(OUTDIR, tag, 'out.txt')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    cmd = [
        sys.executable, '-u', os.path.join(HERE, 'check_appleid_create.py'),
        em, '--proxy', IPROCKET,
        '--procs', '1',                       # 锁死:单进程(排除多进程闸门叠加这个变量)
        '--token-pool', '--token-pool-prod',  # 锁死:生产者/消费者解耦架构
        '--threads', str(threads),            # ★ 唯一浮动变量:消费者线程数
        '--init-rate', '40', '--token-producers', '10', '--token-queue-size', '300',  # 锁死
        '--max-uses', '300', '--rate', '0',   # 锁死
        '-o', out,
    ]
    env = os.environ.copy()
    env['PYTHONIOENCODING'] = 'utf-8'
    env['APPLE_STICKY'] = '1'

    t0 = time.time()
    dur = WARMUP + STEADY
    samples = []
    proc = subprocess.Popen(cmd, cwd=HERE, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace')
    logf = os.path.join(OUTDIR, tag, 'run.log')
    try:
        while proc.poll() is None and time.time() - t0 < dur:
            line = proc.stdout.readline()
            if not line:
                time.sleep(0.1)
                continue
            with open(logf, 'a', encoding='utf-8') as lf:
                lf.write(line)
            m = _PROG.search(line)
            if m:
                samples.append({'t': time.time() - t0, 'qps': float(m.group(1))})
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except Exception:
                proc.kill()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass

    steady = sorted(s['qps'] for s in samples if s['t'] >= WARMUP)
    med = steady[len(steady) // 2] if steady else 0.0
    peak = max((s['qps'] for s in samples), default=0.0)
    return {'threads': threads, 'steady_median_qps': round(med, 1),
            'peak_qps': round(peak, 1), 'samples': len(samples),
            'steady_samples': len(steady)}


def exp2_threads_isolation(thread_grid):
    _log('EXP2 线程隔离:单进程 + 固定 token 配置,只扫 threads=%s' % thread_grid)
    cells = []
    for th in thread_grid:
        _log('  → threads=%d 跑 %ds(预热%d+稳态%d)…' % (th, WARMUP + STEADY, WARMUP, STEADY))
        c = _run_engine_cell(th, datetime.now().strftime('%H%M%S_t%d' % th))
        _log('    threads=%d → 稳态中位 %.1f/s(峰值 %.1f/s,%d 采样)'
             % (th, c['steady_median_qps'], c['peak_qps'], c['steady_samples']))
        cells.append(c)

    qs = [c['steady_median_qps'] for c in cells if c['steady_median_qps'] > 0]
    verdict = 'inconclusive'
    if len(qs) >= 2 and max(qs) > 0:
        spread = (max(qs) - min(qs)) / max(qs)
        # 线程翻 5 倍若吞吐波动 <25% → 客户端线程不是墙(墙在服务端/账号级)
        verdict = 'ceiling_is_server_side' if spread < 0.25 else 'threads_matter'
    return {'cells': cells, 'verdict': verdict}


# ══════════════════════════════════════════════════════════════════════
# EXP3 —— 账号叠加:总并发锁死,只动"账号个数"
# ══════════════════════════════════════════════════════════════════════
def _stack_worker(proxy_raw, concurrency, duration, q, pid):
    """一个账号一进程:固定并发跑快速失败验证(随机假邮箱),回报聚合速率。"""
    import check_appleid_create as eng
    eng._ensure_secrets(HERE)
    st = {'ok': 0, 'att': 0, 'f503': 0}
    lk = threading.Lock()
    stop = threading.Event()
    pb = eng.parse_proxy(proxy_raw)

    def w(idx):
        tag = f'S{pid}_{idx}_{uuid.uuid4().hex[:4]}'
        apple = eng.AppleIDSession(eng._apply_sticky_proxy(pb, tag), max_uses=300)
        while not stop.is_set():
            if not apple.ready or apple.expired:
                ok, _ = eng.init_session(apple, verbose=False)
                if not ok:
                    apple.reset()
                    continue
            em = 'dec_%s@example.com' % uuid.uuid4().hex[:10]
            with lk:
                st['att'] += 1
            try:
                r = eng.validate_email(apple, em, verbose=False)
                code = r.get('http_code', 0)
            except Exception:
                code = -1
            if code in (200, 400, 409):
                with lk:
                    st['ok'] += 1
            elif code == 503:
                with lk:
                    st['f503'] += 1

    ths = [threading.Thread(target=w, args=(i,)) for i in range(concurrency)]
    t0 = time.time()
    for t in ths:
        t.start()
    time.sleep(duration)
    stop.set()
    for t in ths:
        t.join(timeout=10)
    el = max(0.1, time.time() - t0)
    q.put({'pid': pid, 'proxy': proxy_raw.split(':')[0], 'ok': st['ok'],
           'att': st['att'], 'f503': st['f503'], 'elapsed': round(el, 1),
           'qps': round(st['ok'] / el, 1)})


def _run_stack(accounts, total_conc, duration):
    per = max(1, total_conc // len(accounts))
    q = mp.Queue()
    procs = []
    for i, acc in enumerate(accounts):
        p = mp.Process(target=_stack_worker, args=(acc, per, duration, q, i))
        p.start()
        procs.append(p)
    for p in procs:
        p.join(timeout=duration + 60)
    parts = []
    while not q.empty():
        parts.append(q.get())
    agg = round(sum(p['qps'] for p in parts), 1)
    return {'total_concurrency': total_conc, 'per_account': per,
            'accounts': [a.split(':')[0] for a in accounts],
            'parts': parts, 'aggregate_qps': agg}


def exp3_account_stacking(total_conc, duration):
    _log('EXP3 账号叠加:总并发锁死 %d,只动账号个数(单账号 vs 双账号)…' % total_conc)
    _log('  A) 单账号(iprocket)并发 %d,%ds…' % (total_conc, duration))
    a = _run_stack([IPROCKET], total_conc, duration)
    _log('    单账号聚合 %.1f/s' % a['aggregate_qps'])
    _log('  B) 双账号(iprocket+bestgo)各并发 %d,%ds…' % (total_conc // 2, duration))
    b = _run_stack([IPROCKET, BESTGO], total_conc, duration)
    _log('    双账号聚合 %.1f/s' % b['aggregate_qps'])

    verdict = 'inconclusive'
    if a['aggregate_qps'] > 0:
        ratio = b['aggregate_qps'] / a['aggregate_qps']
        if ratio >= 1.6:
            verdict = 'stacks'            # 加账号≈线性叠加 → 500/s 可靠加账号达成
        elif ratio <= 1.2:
            verdict = 'does_not_stack'    # 加账号无用 → 存在账号之上的共享墙
        else:
            verdict = 'partial'
    return {'single': a, 'dual': b,
            'ratio_dual_over_single': round(b['aggregate_qps'] / a['aggregate_qps'], 2)
            if a['aggregate_qps'] else None, 'verdict': verdict}


# ══════════════════════════════════════════════════════════════════════
def synthesize(report):
    """把三个实验合成一段人话结论 + 决策矩阵。"""
    ip = report.get('exp1_ip_independence', {})
    th = report.get('exp2_threads_isolation', {})
    stk = report.get('exp3_account_stacking', {})
    lines = ['', '=' * 74, '判决矩阵', '=' * 74]

    if th.get('verdict') == 'ceiling_is_server_side':
        lines.append('• 线程隔离:threads 翻 5 倍吞吐几乎不动 → 客户端线程/OS 开销不是墙。'
                     '这条直接反驳了"降 slot=降线程 => 提速"的因果解读。')
    elif th.get('verdict') == 'threads_matter':
        lines.append('• 线程隔离:吞吐随 threads 明显变化 → 客户端并发确实是一个真实杠杆。')
    else:
        lines.append('• 线程隔离:数据不足以定论(可能代理/授权中途失效)。')

    indep = ip.get('independent')
    sv = stk.get('verdict')
    if sv == 'stacks':
        lines.append('• 账号叠加:双账号≈单账号×2 → 容量可叠加 → 500/s 可靠"加独立账号"达成。')
    elif sv == 'does_not_stack':
        if indep is True:
            lines.append('• 账号叠加:两池已证独立,但加账号仍不叠加 → 这是 Apple 账号/端点之上的'
                         '真共享墙(不是代理池问题)→ 500/s 必须靠"多个独立 Apple 端点",加同类账号无用。')
        elif indep is False:
            lines.append('• 账号叠加:加账号不叠加,但 EXP1 显示两池共享上游 → "不叠加"被共享池解释,'
                         '账号级墙仍未证;要判定需找上游真独立的代理商再测一次。')
        else:
            lines.append('• 账号叠加:加账号不叠加;两池独立性未知,无法区分是 Apple 墙还是共享池。')
    elif sv == 'partial':
        lines.append('• 账号叠加:部分叠加(1.2~1.6×)→ 存在部分共享、部分独立,单一根因模型不成立。')
    else:
        lines.append('• 账号叠加:数据不足以定论。')

    lines.append('=' * 74)
    return '\n'.join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--only', choices=['ip', 'threads', 'stack'], help='只跑其中一个实验')
    ap.add_argument('--threads-grid', default='150,400,800', help='EXP2 线程档,逗号分隔')
    ap.add_argument('--stack-conc', type=int, default=400, help='EXP3 总并发')
    ap.add_argument('--stack-dur', type=int, default=90, help='EXP3 每格秒数')
    args = ap.parse_args()

    os.makedirs(OUTDIR, exist_ok=True)
    _ensure_license()
    report = {'started': datetime.now().isoformat(timespec='seconds'),
              'params': {'warmup': WARMUP, 'steady': STEADY, 'ip_n': IP_N}}

    run_all = args.only is None
    if run_all or args.only == 'ip':
        report['exp1_ip_independence'] = exp1_ip_independence()
    if run_all or args.only == 'threads':
        grid = [int(x) for x in args.threads_grid.split(',') if x.strip()]
        report['exp2_threads_isolation'] = exp2_threads_isolation(grid)
    if run_all or args.only == 'stack':
        report['exp3_account_stacking'] = exp3_account_stacking(args.stack_conc, args.stack_dur)

    report['finished'] = datetime.now().isoformat(timespec='seconds')
    report['synthesis'] = synthesize(report)

    outp = os.path.join(OUTDIR, 'decisive_report.json')
    with open(outp, 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(report['synthesis'])
    _log('完整结果 JSON: %s' % outp)


if __name__ == '__main__':
    mp.freeze_support()
    main()
