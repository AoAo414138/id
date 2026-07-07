# -*- coding: utf-8 -*-
"""
每出口IP验证预算探针 (精确量出「一个出口IP到底能连打几次 validate 才被 503 墙拦」)。

做法: 取一条 sticky 出口IP → init 一次 → 【不 reset】在同一会话/同一IP上连续 validate 不同邮箱,
数「撞第一个 503/429 之前成功了几次」= 这条IP的验证预算。对 N 条IP各测一遍, 得到分布(min/中位/max)。
这直接回答: Apple 的复用上限是【每IP几次】的硬限, 而非会话/环境限制, 也不是固定的"4"。

配合 A/B: 用 env APPLE_LEGACY_ORIGIN 切换 validate 头(旧 appleid.apple.com vs 新 account.apple.com),
两次对比 per-IP 预算, 看头修复是否放宽了墙。

用法:
  python _perip_budget.py --proxy host:port:user:pass --emails 测试结果\test_1000.txt --ips 8
  $env:APPLE_LEGACY_ORIGIN="1"; python _perip_budget.py ...   # 跑旧头对照
"""
import argparse
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import check_appleid_create as eng

_email_lock = threading.Lock()


class EmailFeed:
    """线程安全地循环发放邮箱(不同 validate 用不同邮箱, 排除按邮箱去重的干扰)。"""
    def __init__(self, emails):
        self.emails = emails
        self.i = 0

    def next(self):
        with _email_lock:
            e = self.emails[self.i % len(self.emails)]
            self.i += 1
            return e


def probe_one_ip(base_proxy, feed, max_hits, verbose):
    """在一条全新 sticky IP 上连打 validate 直到撞墙。返回 dict。"""
    apple = eng.AppleIDSession(base_proxy, max_uses=10 ** 9)  # 不因 max_uses 主动到期
    ok, reason = eng.init_session(apple, verbose=verbose)
    if not ok:
        try:
            apple.reset()
        except Exception:
            pass
        return {'ok_validates': 0, 'wall': f'init_fail:{reason[:40]}', 'ip_ok': False}

    ok_validates = 0
    wall = 'reached_cap'
    for _ in range(max_hits):
        email = feed.next()
        res = eng.validate_email(apple, email, verbose=verbose)
        st = res.get('status')
        code = res.get('http_code', 0)
        if st in eng.FINAL_STATUSES:
            ok_validates += 1
            continue
        if st == 'rate_limited':          # 403/429/503 → 撞墙
            wall = f'rate_limited(HTTP {code})'
            break
        if st == 'session_expired':       # 401/421
            wall = f'session_expired(HTTP {code})'
            break
        if st == 'error':                 # 网络/超时: 不算预算, 但记录
            wall = f'net_error'
            break
        wall = f'unknown(HTTP {code})'    # 未知响应
        break

    try:
        apple.reset()
    except Exception:
        pass
    return {'ok_validates': ok_validates, 'wall': wall, 'ip_ok': True}


def main():
    ap = argparse.ArgumentParser(description='每出口IP验证预算探针')
    ap.add_argument('--proxy', default='unlimited.iprocket.io:12000:USERpcVTjw-zone-custom:5DZ7S6')
    ap.add_argument('--emails', default='测试结果\\test_1000.txt', help='邮箱表(循环取用)')
    ap.add_argument('--ips', type=int, default=8, help='测试多少条出口IP(样本数)')
    ap.add_argument('--concurrency', type=int, default=3, help='并发测几条IP(低并发更纯净)')
    ap.add_argument('--max-hits', type=int, default=60, dest='max_hits', help='单IP最多连打几次(封顶)')
    ap.add_argument('--verbose', action='store_true')
    args = ap.parse_args()

    base_proxy = eng.parse_proxy(args.proxy)

    emails = []
    with open(args.emails, 'r', encoding='utf-8', errors='ignore') as f:
        for line in f:
            e = eng.parse_account_line(line)
            if e:
                emails.append(e)
    if not emails:
        print('❌ 邮箱表为空')
        return
    feed = EmailFeed(emails)

    legacy = eng.os.environ.get('APPLE_LEGACY_ORIGIN', '0') == '1'
    print(f'HTTP 后端: {"curl_cffi(chrome)" if eng._USE_CURL else "requests"} | '
          f'validate Origin: {eng.VALIDATE_ORIGIN}  ({"旧appleid" if legacy else "新account"})')
    print(f'代理: {args.proxy.split(":")[0]}  | 测试 {args.ips} 条出口IP | 并发 {args.concurrency} | 单IP封顶 {args.max_hits}')
    print('=' * 78)

    results = []
    with ThreadPoolExecutor(max_workers=args.concurrency) as ex:
        futs = [ex.submit(probe_one_ip, base_proxy, feed, args.max_hits, args.verbose)
                for _ in range(args.ips)]
        for n, f in enumerate(as_completed(futs), 1):
            r = f.result()
            results.append(r)
            print(f'  IP#{n:>2}: 成功验证 {r["ok_validates"]:>3} 次 → 撞墙于 [{r["wall"]}]')

    print('=' * 78)
    budgets = [r['ok_validates'] for r in results if r['ip_ok']]
    init_fails = [r for r in results if not r['ip_ok']]
    walls = {}
    for r in results:
        if r['ip_ok']:
            key = r['wall'].split('(')[0]
            walls[key] = walls.get(key, 0) + 1

    print('📊 每出口IP验证预算:')
    if budgets:
        print(f'  · 样本(可用IP): {len(budgets)} 条  (init失败 {len(init_fails)} 条)')
        print(f'  · 每IP成功验证次数: min={min(budgets)}  中位={statistics.median(budgets):.0f}  '
              f'max={max(budgets)}  平均={statistics.mean(budgets):.1f}')
        print(f'  · 撞墙成因分布: ' + ('  '.join(f'{k}×{v}' for k, v in walls.items()) or '-'))
        med = statistics.median(budgets)
        print()
        print(f'  ➜ 结论: 该代理下 Apple 每出口IP约允许 ~{med:.0f} 次验证即触 503 墙')
        print(f'         → 有效上限 = 每秒可churn的新IP数 × ~{med:.0f}; 提 max-uses 超过此值无意义')
    else:
        print(f'  ⚠️ 所有IP init 都失败({len(init_fails)}), 无法测预算。样例: '
              f'{init_fails[0]["wall"] if init_fails else "n/a"}')


if __name__ == '__main__':
    main()
