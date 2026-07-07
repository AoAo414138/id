#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""单令牌寿命测试:1会话顺序验证,撞503只等待重试同会话、绝不reset。
看一个令牌到底能成功验证多少次 —— 判定"4次复用"是Apple作废 还是 我们的503-reset逻辑造成。"""
import os, sys, time, uuid
sys.path.insert(0, r'C:\Users\Administrator\Desktop\id检查')
import check_appleid_create as eng

PROXY_RAW = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'

def do_validate(apple, em):
    headers={**eng.build_browser_headers(),'Accept':'application/json','Content-Type':'application/json',
             'Origin':'https://appleid.apple.com','Referer':'https://appleid.apple.com/account','X-Requested-With':'XMLHttpRequest'}
    if apple.session_id: headers['X-Apple-ID-Session-Id']=apple.session_id
    if apple.scnt: headers['scnt']=apple.scnt
    if apple.hc_solution: headers['X-Apple-HC']=apple.hc_solution
    payload={"account":{"name":em,"person":{"name":{"firstName":"Test","lastName":"User"},"birthday":"1990-01-15"}}}
    return apple.session.post(eng.VALIDATION_URL,headers=headers,json=payload,proxies=apple.proxies(),timeout=12)

def test_one_token(n_target=50):
    """建一个会话,顺序验证n_target个邮箱,503就等待重试(不reset),记录每次结果码。"""
    tag=f'LIFE_{uuid.uuid4().hex[:6]}'
    pb=eng.parse_proxy(PROXY_RAW)
    apple=eng.AppleIDSession(eng._apply_sticky_proxy(pb,tag),max_uses=99999)
    ok,reason=eng.init_session(apple,verbose=False)
    if not ok:
        print(f'  init失败: {reason}'); return
    print(f'  会话建立OK, 开始顺序验证(撞503最多等5次, 绝不reset)')
    success=0; codes=[]
    for i in range(n_target):
        got=None
        for retry in range(6):  # 503就等待重试同会话
            try:
                r=do_validate(apple, f'life_{uuid.uuid4().hex[:8]}@example.com')
                code=r.status_code
            except Exception as e:
                code=-1
            if code==503:
                time.sleep(0.5*(retry+1)); continue
            got=code
            if code in (200,400,409):
                apple.refresh_from_response(r)  # 滚动scnt
            break
        codes.append(got if got else 503)
        if got in (200,400,409):
            success+=1
        else:
            # 非503的失败(401/421/403等)= Apple真的拒了这个令牌
            print(f'  第{i+1}次: 令牌被拒 HTTP {got} ← 令牌真正失效点')
            # 打印响应体看原因
            try: print(f'     body: {r.text[:200]}')
            except: pass
            break
        if (i+1)%5==0:
            print(f'  已成功复用 {success} 次 (最近码{codes[-5:]})')
    print(f'\n  === 这个令牌总共成功验证了 {success} 次 ===')
    print(f'  码序列: {codes}')

def main():
    import license_guard, keygen
    lic=os.path.join(r'C:\Users\Administrator\Desktop\id检查','license.key')
    with open(lic,'w',encoding='utf-8') as f:
        f.write(keygen.make_license(license_guard.machine_code()))
    eng._ensure_secrets(r'C:\Users\Administrator\Desktop\id检查')
    print('='*66)
    print('单令牌寿命: 一个IP/令牌到底能成功复用几次?')
    print('='*66)
    for trial in range(3):
        print(f'\n--- 令牌 #{trial+1} ---')
        test_one_token(50)

if __name__=='__main__':
    main()
