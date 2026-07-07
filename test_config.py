#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试最佳线程/进程配置
基于修复后的引擎，测试不同配置下的吞吐性能
"""
import os, sys, time, subprocess

# 测试配置
TEST_EMAIL_FILE = r'C:\Users\Administrator\Desktop\新建文件夹 (4)\AppleID批量检测结果.txt'
ENGINE_SCRIPT = r'C:\Users\Administrator\Desktop\id检查\check_appleid_create.py'
PROXY = 'unlimited.iprocket.io:12000:USERpcVTjw-zone-custom:5DZ7S6'
OUTPUT_DIR = r'C:\Users\Administrator\Desktop\id检查\测试结果'

os.makedirs(OUTPUT_DIR, exist_ok=True)

# 准备1000个测试邮箱
test_file = os.path.join(OUTPUT_DIR, 'test_1000.txt')
with open(TEST_EMAIL_FILE, 'r', encoding='utf-8', errors='ignore') as f:
    emails = [l.strip().split(':')[0] for l in f if '@' in l][:1000]

with open(test_file, 'w', encoding='utf-8') as f:
    for e in emails:
        f.write(e + '\n')

print('='*70)
print('Thread/Process Configuration Test')
print('='*70)
print('Test emails:', len(emails))
print('Engine script:', ENGINE_SCRIPT)
print('')

# 测试配置列表
configs = [
    {'name': '1proc-200threads', 'threads': 200, 'procs': 1},
    {'name': '1proc-500threads', 'threads': 500, 'procs': 1},
    {'name': '1proc-800threads', 'threads': 800, 'procs': 1},
    {'name': '3proc-800threads', 'threads': 800, 'procs': 3},
    {'name': '5proc-800threads', 'threads': 800, 'procs': 5},
    {'name': '7proc-800threads', 'threads': 800, 'procs': 7},
]

results = []

for i, cfg in enumerate(configs, 1):
    print('\n[Test %d/%d] %s' % (i, len(configs), cfg['name']))
    print('-'*70)

    output_file = os.path.join(OUTPUT_DIR, 'result_%d_%s.txt' % (i, cfg['name']))

    cmd = [
        'python', ENGINE_SCRIPT,
        test_file,
        '--threads', str(cfg['threads']),
        '--procs', str(cfg['procs']),
        '--max-uses', '4',
        '--proxy', PROXY,
        '-o', output_file
    ]

    print('Command:', ' '.join(cmd))
    print('')

    t0 = time.time()
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=300,
                              encoding='utf-8', errors='ignore')
        elapsed = time.time() - t0

        # 解析输出获取统计
        output = result.stdout + result.stderr

        # 提取关键指标
        throughput = 0
        completed = 0

        for line in output.split('\n'):
            if 'complete' in line.lower() or 'done' in line.lower():
                # 提取完成数
                try:
                    import re
                    match = re.search(r'(\d+)/(\d+)', line)
                    if match:
                        completed = int(match.group(1))
                except:
                    pass

        if elapsed > 0 and completed > 0:
            throughput = completed / elapsed

        results.append({
            'config': cfg['name'],
            'threads': cfg['threads'],
            'procs': cfg['procs'],
            'completed': completed,
            'elapsed': elapsed,
            'throughput': throughput,
            'success': result.returncode == 0
        })

        print('OK - Completed: %d/%d emails' % (completed, len(emails)))
        print('    Elapsed: %.1fs' % elapsed)
        print('    Throughput: %.1f/s' % throughput)

    except subprocess.TimeoutExpired:
        print('TIMEOUT (5 minutes)')
        results.append({
            'config': cfg['name'],
            'threads': cfg['threads'],
            'procs': cfg['procs'],
            'completed': 0,
            'elapsed': 300,
            'throughput': 0,
            'success': False
        })
    except Exception as e:
        print('FAILED:', str(e))
        results.append({
            'config': cfg['name'],
            'threads': cfg['threads'],
            'procs': cfg['procs'],
            'completed': 0,
            'elapsed': 0,
            'throughput': 0,
            'success': False
        })

# 输出汇总
print('\n\n' + '='*70)
print('Test Results Summary')
print('='*70)
print('%-20s %-8s %-8s %-12s %s' % ('Config', 'Threads', 'Procs', 'Throughput', 'Status'))
print('-'*70)

for r in results:
    status = 'OK' if r['success'] else 'FAIL'
    print('%-20s %-8d %-8d %-12.1f %s' % (
        r['config'], r['threads'], r['procs'], r['throughput'], status))

print('='*70)

# 找出最佳配置
if results:
    best = max(results, key=lambda x: x['throughput'])
    print('\nBest Configuration: %s' % best['config'])
    print('    Throughput: %.1f/s' % best['throughput'])
    print('    Recommended for production')

print('\nResults saved to:', OUTPUT_DIR)
