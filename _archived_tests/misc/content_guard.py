#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
功能与授权绑定 (防 patch)。
======================================================================
引擎运行所必需的关键数据(如 Apple 校验接口地址)不再以明文写在产物里, 而是用
【内容密钥 K】加密后封在本文件的 _BLOB 内。K 只能由"本机合法授权码"经签名派生密钥
解封得到 (见 license_guard.recover_content_key)。

效果: 把授权校验 patch 成"永真"也没用 —— 没有合法授权码就解不出 K, 关键数据仍是密文,
引擎拿不到正确接口地址 → 跑不起来。校验与功能被密码学绑死, 而非一个可被翻转的布尔。

占位符 _BLOB_B64 由 _gen_keys.py 用真实内容密钥封装后注入。
"""

import sys
import json

import _lic_crypto as _c
import license_guard
from license_guard import _dx

# ── 关键数据密文 (base64); 由 _gen_keys.py 注入 ──
_BLOB_B64 = "2MJtOuUwOqQ6nUMGWqrsWwBZzW_1RTkYytm2oPQ5okc682w8_oaZTml40bCkKvX-ekRifVoIERj66YQoQbCX_i2fc6snKTSFH-wQVUJQPE8CTTXFP1tfE07wEyD5RaqDLuqACdJpu63DqqxYHgRwwTTpGhTdweX8uvjIvw5hjaYcB4F1SrYlknK2UF_uZnxDl1oKwFEVP9kiabz-2IAI88R45fX7xmsVNReR8mf9uEzUTO-7YiDXL0pe38HzV_uLWNXaRcg2FvafRId200_54EqxI5oCFWgv_qWYJ5Or_tUdOHxUl3-vBX9YR4CN66-KIH2sT6TV7thLST1NAR2lYHSQ63nDfAXJFVG1ag9aaetxF_Re9lZi14W7qM_Ve3rMlfLv89c"

# 失败提示去明文 (防 strings 搜"授权失败"定位校验点); 由 license_guard._dx 解码。
_M1 = "bNG5v9GqtNKTht+DkmoX0aud0bm/0aq00b+h0bm/0aq00Je20aCX0aK/GxfRoJfRhKLSvZffiorfiKfflrvRoofRupnUt7U9"
_M2 = "bNG5v9GqtNKTht+DkmoX34in35a70aKH0bqZ35CU0pix0pOG34OSH9G5v9GqtNGgl9Giv9G/odONkNC+nt+VnNCYltGjjh7Ut7U9"

_cache = None


def unlock(base_dir: str) -> dict:
    """用本机授权恢复内容密钥并解密关键数据; 未授权/被篡改直接退出。返回数据 dict。"""
    global _cache
    if _cache is not None:
        return _cache
    K = license_guard.recover_content_key_file(base_dir)
    if not K:
        try:
            sys.stderr.write(_dx(_M1))
            sys.stderr.flush()
        except Exception:
            pass
        sys.exit(87)
    try:
        # ② 自校验融进密钥: 内容密钥再绑定【内嵌公钥】→ Kc=KDF(K + pub)。
        #    换公钥(整套替换/注入自配密钥) 或 篡改公钥 → Kc 变 → 解密直接失败,
        #    不是一个可被 NOP 的 compare_digest, 而是密码学上跑不动 (canary 之外再加一道死绑)。
        Kc = _c.kdf(K, b"aol-content::" + license_guard._pubkey())
        data = json.loads(_c.open_box(Kc, _c.b64d(_BLOB_B64)).decode("utf-8"))
        # ⑩ 用完即擦: 缩小"内存 dump 挖 K"的时间窗 (Python 不保证彻底, 尽力而为)。
        try:
            del K, Kc
        except Exception:
            pass
    except Exception:
        try:
            sys.stderr.write(_dx(_M2))
            sys.stderr.flush()
        except Exception:
            pass
        sys.exit(87)
    _cache = data
    return data
