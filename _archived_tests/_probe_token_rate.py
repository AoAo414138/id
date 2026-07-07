#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""纯令牌获取探针：只做init(拿令牌)，不验证。
测"每秒能从N个不同IP拿到多少有效令牌" —— IP数是唯一变量。
回答：令牌获取速率是否随IP数线性增长？"""
import os, sys, time, threading, uuid
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')
import check_appleid_create as eng

PROXY_RAW = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'

stats = {'ok': 0, 'fail_503': 0, 'fail_other': 0}
lock = threading.Lock()
stop = threading.Event()

def worker(ip_idx):
    """锁定一个独立sticky IP，循环只拿令牌(init)。"""
    tag = f'TOK{ip_idx:04d}_{uuid.uuid4().hex[:4]}'
    proxy_base = eng.parse_proxy(PROXY_RAW)
    while not stop.is_set():
        # 每次用同一个tag的sticky IP拿令牌
        apple = eng.AppleIDSession(
            eng._apply_sticky_proxy(proxy_base, tag),
            max_uses=300
        )
        try:
            ok, reason = eng.init_session(apple, verbose=False)
            with lock:
                if ok:
                    stats['ok'] += 1
                elif '503' in str(reason):
                    stats['fail_503'] += 1
                else:
                    stats['fail_other'] += 1
        except Exception:
            with lock:
                stats['fail_other'] += 1
        finally:
            try: apple.reset()
            except: pass

def run(num_ips, duration=20):
    for k in stats: stats[k] = 0
    stop.clear()
    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(num_ips)]
    t0 = time.time()
    for t in threads: t.start()
    time.sleep(duration)
    stop.set()
    elapsed = time.time() - t0
    tok_rate = stats['ok'] / elapsed
    total = stats['ok'] + stats['fail_503'] + stats['fail_other']
    print(f'  IP数={num_ips:4d} | 令牌速率={tok_rate:6.1f}/s | '
          f'成功{stats["ok"]:4d} 503封{stats["fail_503"]:4d} 其他{stats["fail_other"]:3d} | '
          f'503率={100*stats["fail_503"]/total if total else 0:.0f}%')
    time.sleep(3)  # 冷却
    return tok_rate

def main():
    import license_guard, keygen
    lic = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'license.key')
    with open(lic, 'w', encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    eng._ensure_secrets(os.path.dirname(os.path.abspath(__file__)))

    print('=' * 70)
    print('纯令牌获取速率 vs 并发IP数 (只init不验证)')
    print('问题: 500个IP同时拿令牌 = 500令牌/s ?')
    print('=' * 70)
    for n in [20, 50, 100, 200, 400]:
        run(n, duration=18)

if __name__ == '__main__':
    main()
