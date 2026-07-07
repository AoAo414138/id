#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
使用引擎核心函数测试真实吞吐
绕过license，直接注入配置
配置：800线程，max_uses=300（引擎默认高复用配置）
"""
import os, sys, time, threading, queue
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')
try: sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except: pass

import check_appleid_create as eng

# 注入解密配置（绕过license）
eng.ACCOUNT_PAGE_URL = 'https://account.apple.com/account'
eng.VALIDATION_URL = 'https://account.apple.com/account/create/validation/appleid'
eng.REG_CODE = 'accountName.alreadyUsed'
eng.REG_SUB = 'alreadyUsed'
eng.TXT_NA = 'not available'
eng.TXT_ALREADY = 'already'

PROXY_RAW = 'unlimited.iprocket.io:12000:USERpcVTjw-zone-custom:5DZ7S6'

class Stats:
    def __init__(self):
        self.total = 0; self.reg = 0; self.unreg = 0
        self.lock = threading.Lock()

def worker(email_queue, stats, stop):
    """使用引擎的核心函数"""
    proxy = eng.parse_proxy(PROXY_RAW)
    apple = eng.AppleIDSession(
        proxy_url=eng._apply_sticky_proxy(proxy, f'T{threading.get_ident()}'),
        max_uses=300  # 引擎默认高复用
    )

    while not stop.is_set():
        try:
            email = email_queue.get_nowait()
        except:
            break

        # 使用引擎的init_session_gated（带自适应闸门）
        if not apple.ready or apple.expired:
            ok, reason = eng.init_session_gated(apple, verbose=False)
            if not ok:
                apple.reset()
                # init失败，重试（不丢弃邮箱）
                email_queue.put(email)
                time.sleep(0.1)
                continue

        # 使用引擎的validate_email
        result = eng.validate_email(apple, email, verbose=False)
        status = result.get('status', 'unknown')

        with stats.lock:
            stats.total += 1
            if status == 'registered':
                stats.reg += 1
            elif status == 'unregistered':
                stats.unreg += 1

def main():
    # 加载测试邮箱
    src = r'C:\Users\Administrator\Desktop\新建文件夹 (4)\AppleID批量检测结果.txt'
    with open(src, encoding='utf-8', errors='ignore') as f:
        emails = [l.strip().split(':')[0] for l in f if '@' in l]

    test_emails = emails[:2000]

    q = queue.Queue()
    for e in test_emails: q.put(e)

    print(f'测试邮箱: {len(test_emails)} 个')
    print(f'使用引擎核心函数')
    print(f'配置: 800线程, max_uses=300（引擎默认）')
    print(f'')

    stats = Stats()
    stop = threading.Event()

    concurrency = 800
    workers = [threading.Thread(target=worker, args=(q, stats, stop), daemon=True)
               for _ in range(concurrency)]

    print(f'启动 {concurrency} 线程...')
    t0 = time.time()
    for w in workers: w.start()

    # 实时进度
    last = 0
    while not q.empty():
        time.sleep(5)
        with stats.lock:
            done = stats.total
            reg = stats.reg
        delta = done - last
        last = done
        el = time.time() - t0
        inst = delta / 5
        avg = done / el

        print(f'  [{int(el):3d}s] 瞬时={inst:6.1f}/s 均速={avg:6.1f}/s | '
              f'完成={done:5d}/{len(test_emails)} REG={reg:5d}', flush=True)

    for w in workers: w.join(timeout=30)
    stop.set()
    el = time.time() - t0

    print('\n' + '='*70)
    print('引擎核心函数测试结果')
    print('='*70)
    print(f'配置: {concurrency}线程, max_uses=300')
    print(f'总耗时: {el:.1f}s')
    print(f'')
    print(f'总检测: {stats.total}')
    print(f'平均吞吐: {stats.total/el:.1f}/s')
    print(f'')
    print(f'已注册: {stats.reg} ({100*stats.reg/stats.total if stats.total else 0:.1f}%)')
    print(f'未注册: {stats.unreg} ({100*stats.unreg/stats.total if stats.total else 0:.1f}%)')
    print('='*70)

    print(f'\n单账号(引擎核心) 800线程 max_uses=300: {stats.total/el:.1f}/s')

if __name__ == '__main__':
    main()
