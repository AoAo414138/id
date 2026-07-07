# -*- coding: utf-8 -*-
"""
init 并发阶梯校准 (专测代理网关能扛多少「同时新建 TLS 隧道」)。

背景: check_appleid_create 的 503 / curl:(35) TLS connect error 绝大多数发生在 init 阶段
——每次 init 都是一条【全新 TLS 隧道 + 拉账号页令牌】, 而住宅代理网关「每秒能新建多少条隧道」
是硬瓶颈。本脚本【只压 init】(不打 validate, 不需要邮箱表), 把并发从低到高逐级抬升, 实测每个
并发档位的 init 成功率 / 延迟 / 失败成分, 从而定位:
  - 你这条代理能稳住的最大同时握手数  → 用作 APPLE_INIT_CONCURRENCY 上限
  - 成功率开始塌方的「拥塞拐点」        → 别越过这条线

用法:
  python _init_calibrate.py --proxy host:port:user:pass
  python _init_calibrate.py --proxy ... --levels 4,8,16,24,32,48,64 --rounds 2

输出: 每档一行汇总 + 最终推荐 APPLE_INIT_CONCURRENCY; 可 --out result.json 存档。
"""
import argparse
import json
import time
import statistics
from concurrent.futures import ThreadPoolExecutor, as_completed

import check_appleid_create as eng


def _classify(reason: str) -> str:
    """复用引擎的失败归类, 保证与线上 [STATS] 口径一致。"""
    try:
        bucket = eng._init_fail_bucket(reason or '')
    except Exception:
        bucket = 'init_fail_other'
    return {
        'init_fail_503': '503限流',
        'init_fail_token': '令牌缺失',
        'init_fail_net': '网络/TLS/代理',
        'init_fail_other': '其它',
    }.get(bucket, '其它')


def _one_init(base_proxy: str, max_uses: int, verbose: bool):
    """单次全新 init: 新 sticky 出口IP + 新 TLS 隧道 + 拉令牌。返回 (ok, latency_s, reason)。"""
    apple = eng.AppleIDSession(base_proxy, max_uses=max_uses)
    t0 = time.time()
    try:
        ok, reason = eng.init_session(apple, verbose=verbose)
    except Exception as e:
        ok, reason = False, f'{type(e).__name__}: {str(e)[:80]}'
    dt = time.time() - t0
    try:
        apple.reset()
    except Exception:
        pass
    return ok, dt, reason


def run_level(base_proxy: str, concurrency: int, rounds: int,
              max_uses: int, verbose: bool):
    """在给定并发档位跑 concurrency*rounds 次全新 init, 汇总本档结果。"""
    total = concurrency * rounds
    oks, fails = 0, 0
    lat_ok = []
    fail_kinds = {}

    for _r in range(rounds):
        with ThreadPoolExecutor(max_workers=concurrency) as ex:
            futs = [ex.submit(_one_init, base_proxy, max_uses, verbose)
                    for _ in range(concurrency)]
            for f in as_completed(futs):
                ok, dt, reason = f.result()
                if ok:
                    oks += 1
                    lat_ok.append(dt)
                else:
                    fails += 1
                    k = _classify(reason)
                    fail_kinds[k] = fail_kinds.get(k, 0) + 1

    succ = oks / total if total else 0.0
    net_fail = fail_kinds.get('网络/TLS/代理', 0)
    net_rate = net_fail / total if total else 0.0
    r503 = fail_kinds.get('503限流', 0)
    r503_rate = r503 / total if total else 0.0

    def _pct(vals, q):
        if not vals:
            return 0.0
        s = sorted(vals)
        idx = min(len(s) - 1, int(q * len(s)))
        return s[idx]

    return {
        'concurrency': concurrency,
        'samples': total,
        'ok': oks,
        'fail': fails,
        'success_rate': round(succ, 4),
        'net_fail_rate': round(net_rate, 4),
        'rate503_rate': round(r503_rate, 4),
        'lat_avg': round(statistics.mean(lat_ok), 3) if lat_ok else 0.0,
        'lat_p50': round(_pct(lat_ok, 0.50), 3),
        'lat_p90': round(_pct(lat_ok, 0.90), 3),
        'fail_kinds': fail_kinds,
    }


def recommend(rows, succ_floor=0.95, net_ceiling=0.05):
    """推荐: 满足 成功率>=floor 且 网络/TLS失败率<=ceiling 的最大并发档位。"""
    good = [r for r in rows
            if r['success_rate'] >= succ_floor and r['net_fail_rate'] <= net_ceiling]
    if good:
        best = max(good, key=lambda r: r['concurrency'])
        safe = max(4, int(best['concurrency'] * 0.8))  # 留 20% 余量, 避开拐点
        return best['concurrency'], safe
    # 全都不达标 → 取成功率最高的那档
    best = max(rows, key=lambda r: r['success_rate'])
    return best['concurrency'], max(4, int(best['concurrency'] * 0.8))


def main():
    ap = argparse.ArgumentParser(description='init 并发阶梯校准')
    ap.add_argument('--proxy', default='unlimited.iprocket.io:12000:USERpcVTjw-zone-custom:5DZ7S6',
                    help='代理 host:port:user:pass (默认=之前压测用的 iprocket)')
    ap.add_argument('--levels', default='4,8,12,16,24,32,48,64',
                    help='并发档位, 逗号分隔 (默认 4..64)')
    ap.add_argument('--rounds', type=int, default=2, help='每档重复轮数 (样本=并发×轮数, 默认2)')
    ap.add_argument('--cooldown', type=float, default=3.0, help='档位间冷却秒数, 让网关喘息 (默认3)')
    ap.add_argument('--max-uses', type=int, default=50, dest='max_uses',
                    help='仅影响 sticky 抖动阈值, 对 init 校准无实质作用 (默认50)')
    ap.add_argument('--verbose', action='store_true')
    ap.add_argument('--out', default='', help='把结果写入 json 文件')
    args = ap.parse_args()

    base_proxy = eng.parse_proxy(args.proxy)
    levels = [int(x) for x in args.levels.split(',') if x.strip()]

    print(f'HTTP 后端: {"curl_cffi(chrome)" if eng._USE_CURL else "requests(裸)"}  '
          f'| sticky: {"on" if eng._STICKY_ENABLED else "off"}')
    print(f'代理: {args.proxy.split(":")[0]}:{args.proxy.split(":")[1]}  '
          f'| 档位: {levels}  | 每档轮数: {args.rounds}')
    print('=' * 88)
    hdr = (f'{"并发":>4} | {"样本":>4} | {"成功率":>7} | {"网络失败":>8} | {"503率":>6} | '
           f'{"延迟avg":>7} | {"p90":>6} | 失败成分')
    print(hdr)
    print('-' * 88)

    rows = []
    for c in levels:
        row = run_level(base_proxy, c, args.rounds, args.max_uses, args.verbose)
        rows.append(row)
        kinds = ' '.join(f'{k}×{v}' for k, v in row['fail_kinds'].items()) or '-'
        print(f'{row["concurrency"]:>4} | {row["samples"]:>4} | '
              f'{row["success_rate"]*100:>6.1f}% | {row["net_fail_rate"]*100:>7.1f}% | '
              f'{row["rate503_rate"]*100:>5.1f}% | {row["lat_avg"]:>6.2f}s | '
              f'{row["lat_p90"]:>5.2f}s | {kinds}')
        time.sleep(args.cooldown)

    print('=' * 88)
    knee, safe = recommend(rows)
    # 拐点: 成功率首次 <90% 或 网络失败率首次 >8% 的档位
    knee_at = None
    for r in rows:
        if r['success_rate'] < 0.90 or r['net_fail_rate'] > 0.08:
            knee_at = r['concurrency']
            break

    print('📊 校准结论:')
    print(f'  · 稳定可用最大并发: {knee}  (成功率>=95% 且 网络失败<=5%)')
    if knee_at:
        print(f'  · 拥塞拐点(勿越过): ~{knee_at} 并发起成功率塌方')
    print(f'  · 建议 APPLE_INIT_CONCURRENCY = {safe}   (留 20% 余量)')
    print()
    print('  立即套用 (PowerShell):')
    print(f'    $env:APPLE_INIT_CONCURRENCY = "{safe}"')
    print('    $env:APPLE_INIT_FAIL_TARGET = "0.06"')

    if args.out:
        try:
            with open(args.out, 'w', encoding='utf-8') as f:
                json.dump({'levels': rows, 'recommend_max': knee,
                           'recommend_safe': safe, 'knee_at': knee_at},
                          f, ensure_ascii=False, indent=2)
            print(f'\n结果已写入: {args.out}')
        except Exception as e:
            print(f'\n写入失败: {e}')


if __name__ == '__main__':
    main()
