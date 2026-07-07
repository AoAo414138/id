#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
作者一次性初始化工具: 生成密钥并把"公开值"注入客户端源码。
======================================================================
做三件事:
  1. 首次运行: 生成 Ed25519 私钥种子 SEED + 内容密钥 K, 写入 _authority.py (绝密)。
  2. 把【公钥】+ 完整性 canary 注入 license_guard.py (公开值, 随产物发布无风险)。
  3. 用 K 加密【引擎关键数据 _CONTENT】, 把密文注入 content_guard.py。

平时改了关键数据(如接口地址) → 直接重跑本工具(复用已有密钥, 只刷新密文, 老授权码仍有效)。
想换一套密钥(作废所有老授权码) → 加参数  --rotate。
"""

import os
import re
import sys
import json

import _lic_crypto as _c

_HERE = os.path.dirname(os.path.abspath(__file__))

# 引擎运行所必需、要被加密绑定的关键数据 (作者维护; 改这里后重跑本工具刷新密文)
# ★ 不仅是接口地址, 还把"核心判定标记"也加密绑定: 没有合法授权解不出这些标记,
#   即便把校验 patch 成永真、把接口地址写死, 引擎也"不认识"已注册的回包特征 →
#   所有邮箱被判为"未注册" → 破解版静默产出无用结果 (劣化与密码学绑死, 没有布尔可翻)。
_CONTENT = {
    "account_page_url": "https://account.apple.com/account",
    "validation_url": "https://account.apple.com/account/create/validation/appleid",
    "reg_code": "accountName.alreadyUsed",   # 已注册的精确错误码
    "reg_sub": "alreadyUsed",                # 已注册错误码子串(兜底)
    "txt_na": "not available",               # 文本兜底: 邮箱不可用
    "txt_already": "already",                # 文本兜底: 已占用
}


def _read(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _replace_assign(text, name, value):
    pat = re.compile(r'(%s\s*=\s*")[^"]*(")' % re.escape(name))
    new, n = pat.subn(lambda m: m.group(1) + value + m.group(2), text, count=1)
    if n != 1:
        raise RuntimeError("未找到可替换的赋值: %s" % name)
    return new


def main():
    rotate = "--rotate" in sys.argv
    auth_path = os.path.join(_HERE, "_authority.py")
    auth = _read(auth_path)

    has_seed = '@@' not in auth and re.search(r'SEED_HEX\s*=\s*"[0-9a-fA-F]{64}"', auth)
    if rotate or not has_seed:
        seed = os.urandom(32)
        K = os.urandom(32)
        auth = _replace_assign(auth, "SEED_HEX", seed.hex())
        auth = _replace_assign(auth, "K_HEX", K.hex())
        _write(auth_path, auth)
        print("[OK] 生成新密钥 → _authority.py" + ("  (--rotate: 老授权码已全部作废)" if rotate else ""))
    else:
        m1 = re.search(r'SEED_HEX\s*=\s*"([0-9a-fA-F]{64})"', auth)
        m2 = re.search(r'K_HEX\s*=\s*"([0-9a-fA-F]{64})"', auth)
        seed = bytes.fromhex(m1.group(1))
        K = bytes.fromhex(m2.group(1))
        print("[OK] 复用已有密钥 (老授权码继续有效)")

    pub = _c.ed25519_publickey(seed)
    import hashlib
    canary = hashlib.sha256(pub + b"::aol-idcheck-bind::2026").hexdigest().upper()[:16]

    lg_path = os.path.join(_HERE, "license_guard.py")
    lg = _read(lg_path)
    lg = _replace_assign(lg, "_PUBKEY_HEX", pub.hex())
    lg = _replace_assign(lg, "_CANARY", canary)
    _write(lg_path, lg)
    print("[OK] 注入公钥 + canary → license_guard.py")

    # ② 内容密钥绑定公钥: 封装用 Kc=KDF(K + pub), 与 content_guard.unlock 解封侧一致。
    #    这样客户端换/篡改内嵌公钥 → 解不出内容 (密码学死绑, 非可 patch 的布尔)。
    Kc = _c.kdf(K, b"aol-content::" + pub)
    blob = _c.seal(Kc, json.dumps(_CONTENT, separators=(",", ":")).encode("utf-8"))
    cg_path = os.path.join(_HERE, "content_guard.py")
    cg = _read(cg_path)
    cg = _replace_assign(cg, "_BLOB_B64", _c.b64e(blob))
    _write(cg_path, cg)
    print("[OK] 加密关键数据 → content_guard.py (%d 字段)" % len(_CONTENT))
    print("\n完成。现在可:  python _selftest_e2e.py  自测;  python keygen.py  发证。")


if __name__ == "__main__":
    main()
