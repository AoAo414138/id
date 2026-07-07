#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
授权码生成器 (作者/发证方专用 · 请勿外传)
============================================
输入对方程序「软件激活」窗里显示的【机器码】→ 用【私钥】签发对应【授权码】发回。
非对称体系: 私钥只在本机(见 _authority.py), 产物里只有公钥 → 别人逆向也造不出注册机。

⚠️ 本工具 + _authority.py 谁拿到谁就能发证 → 务必只留作者本机, 别打包、别上传、别外发。

用法:
  GUI:  python keygen.py
  命令行: python keygen.py <机器码>
"""

import sys

import _lic_crypto as _c
import license_guard
import _authority


def make_license(mc: str) -> str:
    """为机器码 mc 签发授权码 = base64( Ed25519签名(64B) || wrapped_K )。"""
    seed = bytes.fromhex(_authority.SEED_HEX)
    K = bytes.fromhex(_authority.K_HEX)
    msg = license_guard._mc_message(mc)
    sig = _c.ed25519_sign(seed, msg)
    kek = _c.kdf(sig, b"aol-idcheck-kek")
    wrapped = _c.seal(kek, K)
    return _c.b64e(sig + wrapped)


def _gui():
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.title("授权码生成器 · 作者专用(请勿外传)")
    root.geometry("620x340")
    root.configure(bg="#12121c")
    root.resizable(False, False)

    def lbl(t, fg="#8a8a9e", size=12, bold=False):
        return tk.Label(root, text=t, bg="#12121c", fg=fg,
                        font=("Microsoft YaHei UI", size, "bold" if bold else "normal"))

    lbl("授权码生成器 (Ed25519 非对称签发)", "#5dade2", 16, True).pack(pady=(16, 2))
    lbl("把对方「软件激活」窗里的机器码粘进来 → 生成授权码发回", "#8a8a9e", 11).pack(pady=(0, 12))

    lbl("机器码：", "#cfd2e6", 12, True).pack(anchor="w", padx=26)
    mc_var = tk.StringVar()
    tk.Entry(root, textvariable=mc_var, width=52, font=("Consolas", 14),
             bg="#0c0c14", fg="#cfd2e6", insertbackground="#cfd2e6",
             relief="flat").pack(padx=26, pady=(2, 10), ipady=4)

    lbl("授权码 (较长, 整段复制发回)：", "#cfd2e6", 12, True).pack(anchor="w", padx=26)
    out = tk.Text(root, width=60, height=4, font=("Consolas", 11),
                  bg="#0c0c14", fg="#2ecc71", insertbackground="#2ecc71",
                  relief="flat", wrap="char")
    out.pack(padx=26, pady=(2, 12))
    out.configure(state="disabled")

    def gen():
        mc = mc_var.get().strip()
        if not mc:
            messagebox.showwarning("提示", "请先粘贴机器码")
            return
        try:
            code = make_license(mc)
            out.configure(state="normal")
            out.delete("1.0", "end")
            out.insert("1.0", code)
            out.configure(state="disabled")
        except Exception as e:
            messagebox.showerror("出错", str(e))

    def copy():
        c = out.get("1.0", "end").strip()
        if not c:
            return
        root.clipboard_clear()
        root.clipboard_append(c)
        messagebox.showinfo("已复制", "授权码已复制，发给对方激活即可。")

    bar = tk.Frame(root, bg="#12121c")
    bar.pack(pady=4)
    tk.Button(bar, text="生成授权码", command=gen, width=14, height=1,
              bg="#2196f3", fg="white", relief="flat",
              font=("Microsoft YaHei UI", 12, "bold")).pack(side=tk.LEFT, padx=8)
    tk.Button(bar, text="复制", command=copy, width=10, height=1,
              bg="#2c2c3e", fg="white", relief="flat",
              font=("Microsoft YaHei UI", 12)).pack(side=tk.LEFT, padx=8)

    root.mainloop()


def main():
    if "@@" in _authority.SEED_HEX:
        print("[未初始化] 请先运行  python _gen_keys.py  生成密钥与内容密文。")
        sys.exit(1)
    if len(sys.argv) >= 2:
        print(make_license(sys.argv[1]))
    else:
        _gui()


if __name__ == "__main__":
    main()
