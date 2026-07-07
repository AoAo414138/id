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
print('线程/进程配置测试')
print('='*70)
print(f'测试邮箱: {len(emails)} 个')
print(f'引擎脚本: {ENGINE_SCRIPT}')
print(f'')

# 测试配置列表
configs = [
    {'name': '单进程-200线程', 'threads': 200, 'procs': 1},
    {'name': '单进程-500线程', 'threads': 500, 'procs': 1},
    {'name': '单进程-800线程', 'threads': 800, 'procs': 1},
    {'name': '3进程-800线程', 'threads': 800, 'procs': 3},
    {'name': '5进程-800线程', 'threads': 800, 'procs': 5},
    {'name': '7进程-800线程', 'threads': 800, 'procs': 7},
]

results = []

for i, cfg in enumerate(configs, 1):
    print(f'\n[测试 {i}/{len(configs)}] {cfg["name"]}')
    print('-'*70)

    output_file = os.path.join(OUTPUT_DIR, f'result_{i}_{cfg["name"]}.txt')

    cmd = [
        'python', ENGINE_SCRIPT,
        test_file,
        '--threads', str(cfg['threads']),
        '--procs', str(cfg['procs']),
        '--max-uses', '4',
        '--proxy', PROXY,
        '-o', output_file
    ]

    print(f'命令: {" ".join(cmd)}')
    print(f'')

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
            if '完成' in line and '/' in line:
                # 提取完成数
                try:
                    parts = line.split('完成')[1].split('/')[0].strip()
                    completed = int(parts.replace('=', '').strip())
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

        print(f'✅ 完成: {completed}/{len(emails)} 邮箱')
        print(f'   耗时: {elapsed:.1f}s')
        print(f'   吞吐: {throughput:.1f}/s')

    except subprocess.TimeoutExpired:
        print(f'⚠️  超时（5分钟）')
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
        print(f'❌ 失败: {e}')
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
print('测试结果汇总')
print('='*70)
print(f'{"配置":<20s} {"线程":<8s} {"进程":<8s} {"吞吐(个/s)":<12s} {"状态"}')
print('-'*70)

for r in results:
    status = '✅' if r['success'] else '❌'
    print(f'{r["config"]:<20s} {r["threads"]:<8d} {r["procs"]:<8d} '
          f'{r["throughput"]:<12.1f} {status}')

print('='*70)

# 找出最佳配置
best = max(results, key=lambda x: x['throughput'])
print(f'\n🏆 最佳配置: {best["config"]}')
print(f'   吞吐: {best["throughput"]:.1f}/s')
print(f'   建议用于生产环境')

print(f'\n测试结果已保存到: {OUTPUT_DIR}')
