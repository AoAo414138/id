#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""决定性测试:HashCash重解是不是复用塌成4的原因。
对比 APPLE_HC_RESOLVE=0(默认,不重解) vs =1(每次重解),看复用率和吞吐。"""
import os, sys, time, threading, uuid, subprocess

def run_config(hc_resolve, label):
    env = dict(os.environ)
    env['APPLE_HC_RESOLVE'] = hc_resolve
    env['APPLE_KEEPALIVE'] = '0'
    env['PYTHONIOENCODING'] = 'utf-8'
    # 跑主引擎40秒,抓复用率和吞吐
    proc = subprocess.Popen(
        [sys.executable, 'check_appleid_create.py', 'test_wall.txt',
         '--threads', '600', '--procs', '3', '--max-uses', '300',
         '--proxy', 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630',
         '-o', f'_hc_{hc_resolve}.txt'],
        stdout=open(f'_hc_{hc_resolve}_log.txt','w',encoding='utf-8'),
        stderr=subprocess.STDOUT, env=env, cwd=r'C:\Users\Administrator\Desktop\id检查'
    )
    time.sleep(55)
    proc.terminate()
    try: proc.wait(timeout=8)
    except: proc.kill()

    # 解析最后的复用率和吞吐
    import re
    rate = reuse = None
    try:
        with open(f'_hc_{hc_resolve}_log.txt','r',encoding='utf-8',errors='ignore') as f:
            txt = f.read()
        rates = re.findall(r'(\d+\.\d+)/s', txt)
        reuses = re.findall(r'复用\s*(\d+\.\d+)x', txt)
        rate = rates[-1] if rates else '?'
        reuse = reuses[-1] if reuses else '?'
    except Exception as e:
        rate = f'解析失败{e}'
    print(f'[{label}] 吞吐={rate}/s | 复用={reuse}x')
    return rate, reuse

def main():
    # 确保授权
    import license_guard, keygen
    lic=os.path.join(r'C:\Users\Administrator\Desktop\id检查','license.key')
    with open(lic,'w',encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    print('='*66)
    print('HashCash重解 对复用率/吞吐 的影响')
    print('='*66)
    run_config('0', '默认: 不重解HashCash')
    time.sleep(5)
    run_config('1', '强制: 每次重解HashCash')

if __name__=='__main__':
    sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')
    main()
