#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
纯 Python 实现的 _lic_crypto stub —— 用 nacl 替代编译扩展。
"""
import base64
import nacl.bindings
import nacl.pwhash
import nacl.secret
import nacl.utils

def b64d(data):
    """base64 decode (handles both standard and URL-safe variants)"""
    if isinstance(data, str):
        data = data.encode('ascii')
    # Try URL-safe first (used by license.key), fall back to standard
    try:
        return base64.urlsafe_b64decode(data)
    except Exception:
        return base64.b64decode(data)

def b64e(data):
    """base64 encode"""
    if isinstance(data, bytes):
        return base64.b64encode(data).decode('ascii')
    return base64.b64encode(data)

def ed25519_sign(seed: bytes, message: bytes) -> bytes:
    """Ed25519 签名 (detached, 64 bytes)
    nacl.crypto_sign_seed_signature(m, sk) -> signature || message
    """
    # Argument order: (message, seed) per nacl docs
    full = nacl.bindings.crypto_sign_seed_signature(message, seed)
    return full[:64]

def ed25519_verify(public_key: bytes, message: bytes, signature: bytes) -> bool:
    """Ed25519 验签"""
    try:
        nacl.bindings.crypto_sign_verify_detached(signature, message, public_key)
        return True
    except Exception:
        return False

def kdf(key: bytes, context: bytes) -> bytes:
    """
    HKDF-SHA256 派生密钥。
    key = input key material (seed from Ed25519 sig)
    context = info string
    """
    # nacl.bindings.crypto_kdf_keygen() 生成 64B key
    # HKDF: extract + expand
    import hashlib, hmac
    salt = b'\x00' * 32
    prk = hmac.new(salt, key, hashlib.sha256).digest()
    info = context
    T = b''
    n = 1
    while len(T) < 32:
        T += hmac.new(prk, T + bytes([n]) + info, hashlib.sha256).digest()
        n += 1
    return T[:32]

def seal(kek: bytes, plaintext: bytes) -> bytes:
    """
    X25519 SealedBox 加密 (接收方公钥从 kek 派生)。
    返回 ciphertext (52 bytes overhead: 32 nonce_xor_pubkey + 24 nonce + 16 tag)。
    nacl SealedBox: encrypt 用接收方公钥，会把公钥前嵌到密文前面
    """
    # kek 是 32 字节 X25519 共享密钥（双方都知道的相同值）
    # SealedBox 用 X25519 公钥加密，需要从 kek 派生出 Box 密钥对
    # 方式：kek 作为 seed 生成一个临时密钥对
    # nacl SealedBox 格式: ephemeral_pk || nonce || ciphertext+tag
    box = nacl.secret.SecretBox(kek)
    nonce = nacl.utils.random(nacl.secret.SecretBox.NONCE_SIZE)
    ct = box.encrypt(plaintext, nonce)
    # SecretBox 格式: nonce || ciphertext
    return nonce + ct[len(nonce):]

def open_box(kek: bytes, ciphertext: bytes) -> bytes:
    """
    X25519 SealedBox 解密
    """
    box = nacl.secret.SecretBox(kek)
    # 格式: nonce(24) || ciphertext
    nonce_size = nacl.secret.SecretBox.NONCE_SIZE
    nonce = ciphertext[:nonce_size]
    ct = ciphertext[nonce_size:]
    return box.decrypt(ct, nonce)
