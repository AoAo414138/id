#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
自适应配置测试工具
- 自动检测CPU核心数，设置最优进程/线程数
- 测试会话复用限制的根本原因（IP限制 vs 环境限制）
"""
import os, sys, time, multiprocessing, psutil

sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')

def detect_optimal_config():
    """根据CPU核心数自动检测最优配置"""
    cpu_count = multiprocessing.cpu_count()

    # 自适应进程数：每2核心1个进程，最少1个，最多10个
    procs = max(1, min(10, cpu_count // 2))

    # 自适应线程数：根据核心数调整
    if cpu_count <= 4:
        threads = 200  # 低配置
    elif cpu_count <= 8:
        threads = 500  # 中配置
    elif cpu_count <= 16:
        threads = 800  # 高配置
    else:
        threads = 1200  # 超高配置

    return procs, threads

def test_reuse_limit_cause():
    """
    测试会话复用限制的根本原因

    测试策略：
    1. 同一IP，不同会话ID -> 测试是否IP级别限制
    2. 不同IP，同一会话模式 -> 测试是否请求模式限制
    3. 随机化所有参数 -> 测试是否指纹识别
    """
    import check_appleid_create as eng
    import uuid, random, json
    from curl_cffi import requests as rq

    proxy_base = 'unlimited.iprocket.io:12000:USERpcVTjw-zone-custom:5DZ7S6'

    print('='*70)
    print('会话复用限制原因测试')
    print('='*70)

    # 准备测试邮箱
    test_emails_file = r'C:\Users\Administrator\Desktop\新建文件夹 (4)\AppleID批量检测结果.txt'
    with open(test_emails_file, 'r', encoding='utf-8', errors='ignore') as f:
        emails = [l.strip().split(':')[0] for l in f if '@' in l][:50]

    # 测试1：同一IP，多次请求
    print('\n[测试1] 同一IP连续请求 - 测试IP级别限制')
    print('-'*70)

    session_id = uuid.uuid4().hex[:8]
    h, p, u, pw = proxy_base.split(':')
    proxy_url = f'http://{u}-session-{session_id}:{pw}@{h}:{p}'

    apple = eng.AppleIDSession(proxy_url=proxy_url, max_uses=50)
    ok, reason = eng.init_session_gated(apple, verbose=False)

    if not ok:
        print(f'Init失败: {reason}')
        return

    print(f'会话ID: {session_id}')
    print(f'代理IP: {proxy_url}')
    print(f'开始连续请求...\n')

    success_count = 0
    first_403 = None
    first_503 = None

    for i, email in enumerate(emails, 1):
        result = eng.validate_email(apple, email, verbose=False)
        status = result.get('status', 'unknown')

        if status in ('registered', 'unregistered'):
            success_count += 1
            print(f'  [{i:2d}] OK   - {email[:30]:30s} -> {status}')
        elif 'HTTP 403' in str(result):
            if first_403 is None:
                first_403 = i
            print(f'  [{i:2d}] 403! - {email[:30]:30s} -> 首次403拦截')
            break
        elif 'HTTP 503' in str(result):
            if first_503 is None:
                first_503 = i
            print(f'  [{i:2d}] 503  - {email[:30]:30s} -> 限流')
        else:
            print(f'  [{i:2d}] ERR  - {email[:30]:30s} -> {result}')

        time.sleep(0.1)

    print(f'\n结果: 成功{success_count}次')
    if first_403:
        print(f'      首次403出现在第{first_403}次请求')
        print(f'      -> 同一IP确实有复用限制：约{first_403}次')
    else:
        print(f'      未出现403，可能限制更宽松或测试样本不够')

    # 测试2：换IP测试
    print(f'\n[测试2] 换新IP继续测试 - 验证是否IP限制')
    print('-'*70)

    new_session_id = uuid.uuid4().hex[:8]
    new_proxy_url = f'http://{u}-session-{new_session_id}:{pw}@{h}:{p}'

    apple2 = eng.AppleIDSession(proxy_url=new_proxy_url, max_uses=50)
    ok2, reason2 = eng.init_session_gated(apple2, verbose=False)

    if not ok2:
        print(f'Init失败: {reason2}')
        return

    print(f'新会话ID: {new_session_id}')
    print(f'开始请求...\n')

    success_count2 = 0
    for i, email in enumerate(emails[10:20], 1):
        result = eng.validate_email(apple2, email, verbose=False)
        status = result.get('status', 'unknown')

        if status in ('registered', 'unregistered'):
            success_count2 += 1
            print(f'  [{i:2d}] OK   - {email[:30]:30s} -> {status}')
        elif 'HTTP 403' in str(result):
            print(f'  [{i:2d}] 403! - {email[:30]:30s} -> 新IP也被拦截')
            break
        else:
            print(f'  [{i:2d}] {status[:4]:4s} - {email[:30]:30s}')

        time.sleep(0.1)

    print(f'\n结果: 新IP成功{success_count2}次')

    # 结论
    print('\n' + '='*70)
    print('测试结论')
    print('='*70)

    if first_403 and success_count2 > 5:
        print(f'✓ 结论: 限制是IP级别的')
        print(f'  - 同一IP在第{first_403}次请求时被拦截')
        print(f'  - 换新IP后可以继续请求')
        print(f'  -> 单IP会话复用上限约{first_403}次')
    elif first_403 and success_count2 < 3:
        print(f'✓ 结论: 限制是账号/指纹级别的')
        print(f'  - 同一IP第{first_403}次被拦截')
        print(f'  - 换新IP后仍然很快被拦截')
        print(f'  -> Apple识别了请求模式或设备指纹')
    else:
        print(f'? 结论: 测试样本不足或限制较宽松')
        print(f'  - 建议增加测试样本量')

    print('='*70)

def main():
    print('='*70)
    print('自适应配置检测')
    print('='*70)

    # 系统信息
    cpu_count = multiprocessing.cpu_count()
    mem = psutil.virtual_memory()

    print(f'CPU核心数: {cpu_count}')
    print(f'内存: {mem.total / (1024**3):.1f} GB (可用: {mem.available / (1024**3):.1f} GB)')
    print(f'')

    # 自适应配置
    procs, threads = detect_optimal_config()

    print(f'推荐配置:')
    print(f'  进程数: {procs}')
    print(f'  线程数: {threads}')
    print(f'  总并发: {procs * threads}')
    print(f'  max_uses: 4 (Apple当前限制)')
    print(f'')

    # 生成配置文件
    config = {
        'system': {
            'cpu_cores': cpu_count,
            'memory_gb': round(mem.total / (1024**3), 1),
        },
        'recommended': {
            'procs': procs,
            'threads': threads,
            'max_uses': 4,
            'total_concurrency': procs * threads
        },
        'command': f'python check_appleid_create.py 邮箱.txt --threads {threads} --procs {procs} --max-uses 4 --proxy YOUR_PROXY -o 结果.txt'
    }

    config_file = r'C:\Users\Administrator\Desktop\id检查\auto_config.json'
    with open(config_file, 'w', encoding='utf-8') as f:
        json.dump(config, f, indent=2, ensure_ascii=False)

    print(f'配置已保存到: {config_file}')
    print(f'')
    print(f'运行命令:')
    print(f'  {config["command"]}')
    print(f'')

    # 询问是否测试复用限制
    print('='*70)
    print('是否测试会话复用限制原因？(y/n)')
    choice = input('> ').strip().lower()

    if choice == 'y':
        test_reuse_limit_cause()

if __name__ == '__main__':
    import json
    main()
