#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Apple ID 存在检测 — 独立 GUI 工具
===================================
脱离主项目单独运行。核心引擎 check_appleid_create.py 采用「每线程会话复用 +
分类重试 + 运行分析日志」优化，子进程模式跑，界面不卡。

用法：双击「启动检测.bat」，或命令行 `python app.py`。
"""

import os
import re
import sys
import json
import time
import threading
import subprocess
import collections

# PyInstaller --windowed(无控制台)打包时 sys.stdout/stderr 为 None, 启动时任何 print / 写 stdout
# 都会抛 AttributeError 直接崩溃(无黑窗看不到报错)。兜底重定向到空设备, 保证无控制台 GUI 也能正常启动。
if sys.stdout is None:
    try:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    except Exception:
        pass
if sys.stderr is None:
    try:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    except Exception:
        pass

import tkinter as tk
from tkinter import filedialog, messagebox

try:
    import customtkinter as ctk
except ImportError:
    print("缺少依赖 customtkinter，请先运行: pip install -r requirements.txt")
    raise

import license_guard

# 打包后用 exe 所在目录, 开发时用脚本目录。
# Nuitka --onefile 会解包到临时目录, sys.executable 指向临时目录, 不能用来定位同目录 engine.exe;
# __compiled__.containing_dir 才是「原始 exe 所在目录」。PyInstaller 才设 sys.frozen。
_compiled = globals().get("__compiled__")
if _compiled is not None:
    FROZEN = True
    BASE_DIR = _compiled.containing_dir
elif getattr(sys, "frozen", False):
    FROZEN = True
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    FROZEN = False
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.join(BASE_DIR, "check_appleid_create.py")
ENGINE_EXE = os.path.join(BASE_DIR, "engine.exe")
RESULT_ROOT = os.path.join(BASE_DIR, "结果")  # 结果存软件目录(按日期分目录, 连续跑多趟不覆盖)
PROXY_FILE = os.path.join(BASE_DIR, "proxy_settings.json")
LOG_FILE = os.path.join(RESULT_ROOT, "_引擎日志.log")  # 引擎 stdout(单文件, 每趟覆盖, 不累积, 防撑爆磁盘)

ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")

_PROGRESS_RE = re.compile(r'\[(\d+)/(\d+)\]\s+(\S+)')
_RETRY_RE = re.compile(r'\[Retry\]\s+(\S+):\s+(.*)')
# STATS 行里的累计重试 (多进程模式下子进程 [Retry] 行被静默到 devnull, 只能从 STATS 取权威值)
_STATS_RETRY_RE = re.compile(r'重试\s*限流(\d+)/网络(\d+)/会话(\d+)')
# STATS 行里的权威计数: 进度行被节流后, 逐行 ✅/⚪ 计数会严重漏数, 必须以 [STATS] 为准覆盖。
_STATS_COUNT_RE = re.compile(r'进度\s+(\d+)/(\d+).*?已注册(\d+)\s+未注册(\d+)\s+待复检/未知(\d+)')


class AppleExistApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Apple ID 存在检测 · 独立版")
        self.geometry("1000x640")
        self.minsize(820, 520)

        self.input_path = None   # 当前导入的邮箱文件路径(流式: 不读进内存)
        self.input_count = 0     # 文件约略行数(进度显示用, 引擎启动后以权威值校正)
        self.output_file = None  # 本趟结果文件(按日期分目录/按时间命名, _start 时设置)
        self.run_tag = None      # 本趟任务串号(HHMMSS); 跨天滚动时各日期目录共用此串号
        self.proc = None
        self._job = None        # Windows Job(KILL_ON_JOB_CLOSE): GUI 退出即连带杀光引擎树
        self._k32 = None
        self._poll_after_id = None
        self._log_pos = 0
        self._total = 0
        self._counters = {"done": 0, "registered": 0, "unregistered": 0,
                          "unknown": 0, "error": 0, "retry": 0}
        self._start_time = 0.0
        self.prefilter_var = tk.BooleanVar(value=True)  # 「本地预筛」开关 (默认开, 剔一次性/死域名)
        self._spd_samples = collections.deque(maxlen=60)  # (t, done) 滚动测速样本
        self._log_buffer = []   # 日志缓冲(仅内部记录, 界面不展示)

        os.makedirs(RESULT_ROOT, exist_ok=True)

        # 机器码绑定授权: 未授权先弹激活框, 不激活则退出 (engine 同样校验, 防绕过)
        if not license_guard.is_licensed(BASE_DIR):
            self.withdraw()
            if not self._activate_dialog():
                self.destroy()
                sys.exit(0)
            self.deiconify()

        self.proxy_default = self._load_proxy()

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        # 兜底: 任何优雅退出都尽力杀掉检测子进程 (与 _on_close 幂等)
        import atexit
        atexit.register(lambda: self._kill_tree(self.proc))
        # 启动时清理上次崩溃/强关遗留的检测子进程僵尸
        threading.Thread(target=self._cleanup_leftover, daemon=True).start()

    # ---------- 授权激活 ----------
    def _activate_dialog(self):
        """机器码绑定激活框: 显示机器码 → 用户拿授权码填入 → 校验通过写 license.key。
        返回 True=已激活, False=用户退出。"""
        mc = license_guard.machine_code()
        win = ctk.CTkToplevel(self)
        win.title("软件激活 · 机器码绑定")
        win.geometry("540x320")
        win.resizable(False, False)
        try:
            win.after(150, win.lift)
            win.attributes("-topmost", True)
        except Exception:
            pass
        result = {"ok": False}

        ctk.CTkLabel(win, text="本软件已绑定本机授权，请激活后使用",
                     font=("Microsoft YaHei UI", 15, "bold"), text_color="#5dade2").pack(pady=(18, 12))
        ctk.CTkLabel(win, text="①  把下面的【机器码】发给作者获取授权码：", anchor="w",
                     font=("Microsoft YaHei UI", 12), text_color="#8a8a9e").pack(fill=tk.X, padx=22)
        row = ctk.CTkFrame(win, fg_color="transparent")
        row.pack(fill=tk.X, padx=22, pady=(4, 12))
        mc_entry = ctk.CTkEntry(row, width=330, font=("Consolas", 14),
                                fg_color="#0c0c14", border_color="#2e2f3d")
        mc_entry.insert(0, mc)
        mc_entry.configure(state="readonly")
        mc_entry.pack(side=tk.LEFT)
        copy_btn = ctk.CTkButton(row, text="复制", width=70, fg_color="#2c2c3e", hover_color="#1d1d2b")

        def _copy():
            try:
                self.clipboard_clear()
                self.clipboard_append(mc)
                copy_btn.configure(text="已复制")
                win.after(1200, lambda: copy_btn.configure(text="复制"))
            except Exception:
                pass
        copy_btn.configure(command=_copy)
        copy_btn.pack(side=tk.LEFT, padx=8)

        ctk.CTkLabel(win, text="②  收到【授权码】后填入并点激活：", anchor="w",
                     font=("Microsoft YaHei UI", 12), text_color="#8a8a9e").pack(fill=tk.X, padx=22)
        code_var = tk.StringVar()
        ctk.CTkEntry(win, textvariable=code_var, width=480, font=("Consolas", 12),
                     fg_color="#0c0c14", border_color="#2e2f3d",
                     placeholder_text="粘贴作者发回的授权码(较长，整段粘贴)").pack(padx=22, pady=(4, 8))
        tip = ctk.CTkLabel(win, text="", font=("Microsoft YaHei UI", 11), text_color="#ff6b6b")
        tip.pack()

        def _do_activate():
            if license_guard.save_license(BASE_DIR, code_var.get()):
                result["ok"] = True
                try:
                    win.destroy()
                except Exception:
                    pass
            else:
                tip.configure(text="授权码无效。请确认机器码没变、授权码完整无误后重试。")

        btns = ctk.CTkFrame(win, fg_color="transparent")
        btns.pack(pady=10)
        ctk.CTkButton(btns, text="激活", width=130, command=_do_activate,
                      fg_color="#2196f3", hover_color="#0b7dda").pack(side=tk.LEFT, padx=10)
        ctk.CTkButton(btns, text="退出", width=130, command=win.destroy,
                      fg_color="#e74c3c", hover_color="#c0392b").pack(side=tk.LEFT, padx=10)

        win.protocol("WM_DELETE_WINDOW", win.destroy)
        try:
            win.grab_set()
        except Exception:
            pass
        self.wait_window(win)
        return result["ok"]

    # ---------- 配置 ----------
    def _load_proxy(self):
        try:
            if os.path.exists(PROXY_FILE):
                with open(PROXY_FILE, encoding="utf-8") as f:
                    return (json.load(f) or {}).get("apple_proxy", "")
        except Exception:
            pass
        return ""

    def _save_proxy(self):
        try:
            with open(PROXY_FILE, "w", encoding="utf-8") as f:
                json.dump({"apple_proxy": self.proxy_var.get().strip()}, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # ---------- UI ----------
    def _build_ui(self):
        # 顶部工具栏
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill=tk.X, padx=12, pady=(12, 6))

        ctk.CTkButton(bar, text="📂 导入邮箱", width=120, height=38, corner_radius=8, command=self._import,
                      font=("Microsoft YaHei UI", 13), fg_color="#2c2c3e", hover_color="#3a3a4e").pack(side=tk.LEFT)
        self.start_btn = ctk.CTkButton(bar, text="▶ 开始检测", width=132, height=38, corner_radius=8, command=self._start,
                                       font=("Microsoft YaHei UI", 13, "bold"), fg_color="#2196f3", hover_color="#0b7dda")
        self.start_btn.pack(side=tk.LEFT, padx=8)
        self.stop_btn = ctk.CTkButton(bar, text="■ 停止", width=96, height=38, corner_radius=8, command=self._stop,
                                      font=("Microsoft YaHei UI", 13), fg_color="#e74c3c", hover_color="#c0392b", state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT)

        # 配置栏
        cfg = ctk.CTkFrame(self, fg_color="#191925", corner_radius=6)
        cfg.pack(fill=tk.X, padx=12, pady=6, ipady=6)

        ctk.CTkLabel(cfg, text="并发线程:", font=("Microsoft YaHei UI", 12, "bold"),
                     text_color="#8a8a9e").pack(side=tk.LEFT, padx=(12, 4))
        self.threads_var = tk.StringVar(value="600")
        self.threads_entry = ctk.CTkEntry(cfg, textvariable=self.threads_var, width=64, justify="center",
                     fg_color="#0c0c14", border_color="#2e2f3d")
        self.threads_entry.pack(side=tk.LEFT, padx=(0, 16))

        ctk.CTkLabel(cfg, text="进程:", font=("Microsoft YaHei UI", 12, "bold"),
                     text_color="#8a8a9e").pack(side=tk.LEFT, padx=(0, 4))
        self.procs_var = tk.StringVar(value="30")
        self.procs_entry = ctk.CTkEntry(cfg, textvariable=self.procs_var, width=48, justify="center",
                     fg_color="#0c0c14", border_color="#2e2f3d")
        self.procs_entry.pack(side=tk.LEFT, padx=(0, 14))

        ctk.CTkSwitch(cfg, text="本地预筛", variable=self.prefilter_var,
                      font=("Microsoft YaHei UI", 11), progress_color="#2196f3").pack(side=tk.LEFT, padx=(0, 14))

        ctk.CTkLabel(cfg, text="代理:", font=("Microsoft YaHei UI", 12, "bold"),
                     text_color="#8a8a9e").pack(side=tk.LEFT, padx=(0, 4))
        self.proxy_var = tk.StringVar(value=self.proxy_default)
        ctk.CTkEntry(cfg, textvariable=self.proxy_var, width=360,
                     fg_color="#0c0c14", border_color="#2e2f3d").pack(side=tk.LEFT)

        # 状态行 (一行文字)
        self.status_lbl = ctk.CTkLabel(
            self, text="就绪 — 请先导入邮箱列表 (txt, 每行一个)",
            font=("Microsoft YaHei UI", 13, "bold"), text_color="#2ecc71", anchor="w")
        self.status_lbl.pack(fill=tk.X, padx=14, pady=(8, 2))

        # ===== 数据面板 (核心: 已注册大数字 + 进度条 + 待复检/速度小卡) =====
        panel = ctk.CTkFrame(self, fg_color="transparent")
        panel.pack(fill=tk.BOTH, expand=True, padx=12, pady=(6, 12))

        # 主卡: 已注册(核心结果) + 进度条
        hero = ctk.CTkFrame(panel, fg_color="#12121c", corner_radius=14)
        hero.pack(fill=tk.BOTH, expand=True)
        hero.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(hero, text="✅ 已注册", font=("Microsoft YaHei UI", 15),
                     text_color="#6f8a78").grid(row=0, column=0, pady=(28, 0))
        self.cnt_reg = ctk.CTkLabel(hero, text="0", font=("Microsoft YaHei UI", 64, "bold"),
                                    text_color="#2ecc71")
        self.cnt_reg.grid(row=1, column=0, pady=(2, 10))
        self.progress = ctk.CTkProgressBar(hero, height=10, corner_radius=6,
                                           progress_color="#2196f3", fg_color="#1d1d2b")
        self.progress.set(0)
        self.progress.grid(row=2, column=0, sticky="ew", padx=56, pady=(4, 6))
        self.cnt_done = ctk.CTkLabel(hero, text="进度 0 / 0", font=("Microsoft YaHei UI", 13),
                                     text_color="#5dade2")
        self.cnt_done.grid(row=3, column=0, pady=(0, 28))

        # 底部两个小卡: 待复检 / 速度
        chips = ctk.CTkFrame(panel, fg_color="transparent")
        chips.pack(fill=tk.X, pady=(10, 0))
        chips.grid_columnconfigure(0, weight=1, uniform="chip")
        chips.grid_columnconfigure(1, weight=1, uniform="chip")

        chip1 = ctk.CTkFrame(chips, fg_color="#12121c", corner_radius=12)
        chip1.grid(row=0, column=0, sticky="ew", padx=(0, 6), ipady=4)
        ctk.CTkLabel(chip1, text="⏳ 待复检", font=("Microsoft YaHei UI", 12),
                     text_color="#8a8466").pack(pady=(12, 0))
        self.cnt_unknown = ctk.CTkLabel(chip1, text="0", font=("Microsoft YaHei UI", 26, "bold"),
                                        text_color="#f1c40f")
        self.cnt_unknown.pack(pady=(0, 12))

        chip2 = ctk.CTkFrame(chips, fg_color="#12121c", corner_radius=12)
        chip2.grid(row=0, column=1, sticky="ew", padx=(6, 0), ipady=4)
        ctk.CTkLabel(chip2, text="⚡ 速度", font=("Microsoft YaHei UI", 12),
                     text_color="#8a7666").pack(pady=(12, 0))
        self.cnt_speed = ctk.CTkLabel(chip2, text="0/s", font=("Microsoft YaHei UI", 26, "bold"),
                                      text_color="#e67e22")
        self.cnt_speed.pack(pady=(0, 12))

        # 启动提示 (仅内部缓冲)
        self._log("Apple ID 存在检测 · 独立版已就绪。", "info")
        self._log("界面只显示数量; 结果实时自动保存到 结果\\ 目录。", "info")

    def _log(self, text, tag="info"):
        # 界面不展示日志, 仅留内部缓冲(有上限)
        self._log_buffer.append((text, tag))
        if len(self._log_buffer) > 3000:
            del self._log_buffer[:1000]

    # ---------- 操作 ----------
    def _import(self):
        path = filedialog.askopenfilename(title="选择邮箱列表",
                                          filetypes=[("文本文件", "*.txt"), ("所有文件", "*.*")])
        if not path:
            return
        try:
            # 流式: 不把邮箱读进内存, 只记文件路径 + 按字节快速数行数(内存恒定, 几个亿也不崩)
            n, last = 0, b"\n"
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(1024 * 1024), b""):
                    n += chunk.count(b"\n")
                    last = chunk[-1:]
            if last not in (b"\n", b""):
                n += 1   # 末行无换行也算一行
            if n == 0:
                messagebox.showwarning("导入为空", "文件是空的")
                return
            self.input_path = path
            self.input_count = n
            self._log(f"导入 {os.path.basename(path)}：约 {n} 行 (流式, 不占内存)", "ok")
            self.status_lbl.configure(text=f"待检测约 {n} 行，点「开始检测」", text_color="#2ecc71")
        except Exception as e:
            messagebox.showerror("导入失败", str(e))

    def _start(self):
        if self.proc and self.proc.poll() is None:
            messagebox.showinfo("提示", "检测已在运行中")
            return
        if not self.input_path or not os.path.isfile(self.input_path):
            messagebox.showwarning("提示", "请先导入邮箱列表")
            return
        try:
            threads = max(1, min(int(self.threads_var.get().strip()), 8000))
        except Exception:
            threads = 600
            self.threads_var.set("600")
        try:
            procs = max(1, min(int(self.procs_var.get().strip()), 128))
        except Exception:
            procs = 30
            self.procs_var.set("30")
        proxy = self.proxy_var.get().strip()
        self._save_proxy()

        # 流式: 直接把用户文件交给引擎(不读进内存/不拼大字符串, 几个亿也不占内存)
        input_path = self.input_path
        # 结果按「日期」分目录、按「时间」命名 → 连续跑多趟互不覆盖, 也好按天清理
        self.run_tag = time.strftime("%H%M%S")  # 本次任务串号; 跨天滚动时各日期目录用同一串号关联
        run_dir = os.path.join(RESULT_ROOT, time.strftime("%Y-%m-%d"))
        try:
            os.makedirs(run_dir, exist_ok=True)
        except Exception:
            pass
        self.output_file = os.path.join(run_dir, f"已注册_{self.run_tag}.txt")
        try:
            open(self.output_file, "w").close()
        except Exception:
            pass

        # 引擎命令: 打包后用同目录 engine.exe, 开发时用 python + .py
        if FROZEN or os.path.exists(ENGINE_EXE):
            cmd = [ENGINE_EXE, input_path, "--threads", str(threads), "-o", self.output_file]
        else:
            python_bin = sys.executable.replace("pythonw.exe", "python.exe")
            cmd = [python_bin, "-u", ENGINE, input_path, "--threads", str(threads), "-o", self.output_file]
        if procs > 1:
            cmd += ["--procs", str(procs)]
        # 最优配置(实测寻优结论): rate0 + 高复用 max300。不开 --adaptive(实测反而 -22%)。
        cmd += ["--rate", "0", "--max-uses", "300"]
        cmd += ["--out-root", RESULT_ROOT, "--run-tag", self.run_tag]  # 跨天滚动: 长任务跨午夜自动建新日期文件夹续写
        if self.prefilter_var.get():
            cmd += ["--prefilter", "--prefilter-mode", "blocklist"]  # 本地预筛(纯黑名单, 秒过, 剔一次性邮箱)
        cmd += (["--proxy", proxy] if proxy else ["--no-proxy"])

        env = os.environ.copy()
        # 子进程 engine.exe 也是 onefile, 必须清掉父进程自身的 NUITKA_ONEFILE_* 引导变量,
        # 否则 engine.exe 的 onefile 引导会读到父进程的临时目录/随机串而解包错乱。
        for _k in list(env):
            if _k.startswith("NUITKA_ONEFILE_") or _k == "NUITKA_ORIGINAL_ARGV0":
                env.pop(_k, None)
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        # 引擎可靠性最优开关(需引擎含对应代码; 旧 engine.exe 忽略, 重建后生效):
        # 失败预算 pacing 躲开拥塞拐点 + validate/init 撞 503 就地重试不丢会话(降 churn)。
        env.setdefault("APPLE_INIT_FAIL_TARGET", "0.12")
        env.setdefault("APPLE_VALIDATE_INPLACE_RETRY", "3")
        env.setdefault("APPLE_INIT_503_RETRY", "2")
        # 日志简约(防长跑撑爆磁盘): 逐条进度行每 10 秒最多 1 条(默认 0.2s 会写出几百 MB)。
        # 计数以引擎每 ~6 秒的 [STATS] + 结果文件实时行数为准, 不受此影响。
        env.setdefault("APPLE_PRINT_INTERVAL", "10")
        try:
            self._log_fh = open(LOG_FILE, "w", encoding="utf-8")
            self.proc = subprocess.Popen(
                cmd, stdout=self._log_fh, stderr=subprocess.STDOUT, env=env,
                cwd=BASE_DIR,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        except Exception as e:
            messagebox.showerror("启动失败", f"无法启动检测引擎:\n{e}")
            return
        # 关键: 把引擎纳入 KILL_ON_JOB_CLOSE Job, GUI 退出(含崩溃/强杀)即连带杀光引擎树。
        self._assign_to_job(self.proc)

        self._total = self.input_count
        self._counters = {"done": 0, "registered": 0, "unregistered": 0,
                          "unknown": 0, "error": 0, "retry": 0}
        self._log_pos = 0
        self._reg_offsets = {}            # 增量计数: 各结果文件已读字节偏移(每趟清零)
        self._reg_file_cache = (0.0, 0)   # 已注册计数 1.5s 节流缓存(每趟清零)
        self._start_time = time.time()
        self._spd_samples.clear()
        self.start_btn.configure(state=tk.DISABLED)
        self.stop_btn.configure(state=tk.NORMAL)
        _pdesc = f"{procs} 进程 × ~{max(1, (threads + procs - 1) // procs)} 线程" if procs > 1 else f"{threads} 线程"
        self._log(f"\n开始检测：{self._total} 个邮箱 · {_pdesc} · {'代理' if proxy else '直连'}", "ok")
        self.status_lbl.configure(text=f"检测中… 共 {self._total} 个 / {_pdesc} (开局1~2分钟爬到最快)",
                                  text_color="#f1c40f")
        self._poll()

    def _stop(self):
        self._kill_tree(self.proc)
        self.status_lbl.configure(text="已手动停止", text_color="#e74c3c")
        self._log("⏹ 已手动停止检测。", "warn")
        self.start_btn.configure(state=tk.NORMAL)
        self.stop_btn.configure(state=tk.DISABLED)

    # ---------- 进度轮询 ----------
    def _registered_from_file(self):
        """已注册数 = 结果文件实时行数(最权威)。增量计数: 每个文件只读上次之后【新增的字节】数换行,
        不重复全量重读 → 百万级命中/几百 MB 结果文件也不卡。节流到每 ~1.5s 一次, 跨天文件自动汇总。"""
        now = time.time()
        ts, val = getattr(self, "_reg_file_cache", (0.0, 0))
        if now - ts < 1.5:
            return val
        offsets = getattr(self, "_reg_offsets", None)
        if offsets is None:
            offsets = {}
            self._reg_offsets = offsets
        try:
            import glob as _glob
            total = 0
            for _fp in _glob.glob(os.path.join(RESULT_ROOT, "*", f"已注册_{self.run_tag}.txt")):
                off, cnt = offsets.get(_fp, (0, 0))
                try:
                    with open(_fp, "rb") as f:
                        f.seek(off)
                        for chunk in iter(lambda: f.read(1 << 20), b""):
                            cnt += chunk.count(b"\n")
                        off = f.tell()
                    offsets[_fp] = (off, cnt)
                except Exception:
                    pass
                total += cnt
            val = total
        except Exception:
            val = self._counters.get("registered", 0)
        self._reg_file_cache = (now, val)
        return val

    def _poll(self):
        try:
            if os.path.exists(LOG_FILE):
                with open(LOG_FILE, "rb") as f:
                    f.seek(self._log_pos)
                    for raw in f:
                        line = raw.decode("utf-8", errors="ignore")
                        self._parse_line(line)
                    self._log_pos = f.tell()
        except Exception:
            pass

        now = time.time()
        c = self._counters
        self._spd_samples.append((now, c["done"]))
        # 滚动速度: 最近 ~20s 窗口的真实瞬时速度(不被开局慢永久拉低)
        win = [s for s in self._spd_samples if now - s[0] <= 20.0]
        if len(win) >= 2 and (win[-1][0] - win[0][0]) > 0.5:
            speed = (win[-1][1] - win[0][1]) / (win[-1][0] - win[0][0])
        else:
            speed = c["done"] / max(now - self._start_time, 0.1)
        eta = (self._total - c["done"]) / speed if speed > 0 else 0
        # 已注册以结果文件实时行数为准(永远准确), 替代被节流的逐条计数
        c["registered"] = self._registered_from_file()
        frac = (c['done'] / self._total) if self._total else 0
        self.progress.set(min(max(frac, 0.0), 1.0))
        self.cnt_done.configure(text=f"进度 {c['done']} / {self._total}  ·  ETA {eta:.0f}s")
        self.cnt_reg.configure(text=f"{c['registered']}")
        self.cnt_unknown.configure(text=f"{c['unknown']}")
        self.cnt_speed.configure(text=f"{speed:.0f}/s")
        self.status_lbl.configure(
            text=f"检测中… {c['done']} / {self._total}  ({frac * 100:.1f}%)",
            text_color="#f1c40f")

        if self.proc and self.proc.poll() is None:
            self._poll_after_id = self.after(500, self._poll)
        else:
            self._finish()

    def _parse_line(self, line):
        m = _PROGRESS_RE.search(line)
        if m:
            self._counters["done"] = int(m.group(1))
            self._total = int(m.group(2)) or self._total
            tag = m.group(3)
            if tag.startswith("✅"):
                self._counters["registered"] += 1
            elif tag.startswith("⚪"):
                self._counters["unregistered"] += 1
            elif tag.startswith("⚠") or "待复检" in line or "unknown" in line:
                self._counters["unknown"] += 1
            else:
                self._counters["error"] += 1
        if _RETRY_RE.search(line):
            self._counters["retry"] += 1
        s = line.strip()
        if s.startswith("[STATS]"):
            self._log(s, "info")
            # STATS 携带累计重试权威值 → 覆盖计数 (多进程下这是唯一来源, 单进程下纠正漏算)
            rm = _STATS_RETRY_RE.search(s)
            if rm:
                self._counters["retry"] = int(rm.group(1)) + int(rm.group(2)) + int(rm.group(3))
            # 进度行被节流后逐行计数会漏数, 以 [STATS] 的权威值覆盖 已注册/未注册/未知/进度
            cm = _STATS_COUNT_RE.search(s)
            if cm:
                self._counters["done"] = int(cm.group(1))
                self._total = int(cm.group(2)) or self._total
                self._counters["registered"] = int(cm.group(3))
                self._counters["unregistered"] = int(cm.group(4))
                self._counters["unknown"] = int(cm.group(5))
        elif s.startswith("[ADAPT]"):
            self._log(s, "warn")          # 自适应调速行
        elif s.startswith("[DIAG]"):
            self._log(s, "ok")            # 瓶颈诊断行(醒目): 当前卡在哪 + 怎么办
        elif s.startswith("[PREFILTER]") or s.startswith("[2.5]") or "预筛剔除" in s or "不可用清单" in s:
            self._log(s, "warn")
        elif "检测完成" in s or s.startswith("✅ 检测完成"):
            self._log(s, "ok")

    def _finish(self):
        try:
            if getattr(self, "_log_fh", None):
                self._log_fh.close()
        except Exception:
            pass
        c = self._counters
        rc = self.proc.returncode if self.proc else 0
        # 以输出文件为准统计最终已注册数
        reg = c["registered"]
        try:
            import glob as _glob
            _tot = 0
            for _fp in _glob.glob(os.path.join(RESULT_ROOT, "*", f"已注册_{self.run_tag}.txt")):
                try:
                    with open(_fp, encoding="utf-8") as f:
                        _tot += sum(1 for x in f if x.strip())
                except Exception:
                    pass
            reg = _tot
        except Exception:
            pass
        # 收尾刷新分项计数
        self.progress.set(min(1.0, (c['done'] / self._total) if self._total else 0))
        self.cnt_done.configure(text=f"进度 {c['done']} / {self._total}")
        self.cnt_reg.configure(text=f"{reg}")
        self.cnt_unknown.configure(text=f"{c['unknown']}")
        self.start_btn.configure(state=tk.NORMAL)
        self.stop_btn.configure(state=tk.DISABLED)
        if rc not in (0, None) and c["done"] == 0:
            self.status_lbl.configure(text=f"检测引擎异常退出 (code={rc})，详见 {LOG_FILE}", text_color="#ff6b6b")
            self._log(f"❌ 引擎异常退出 (code={rc})", "err")
        else:
            self.status_lbl.configure(
                text=f"✅ 完成 | 已注册 {reg} | 待复检 {c['unknown']} | 共 {c['done']}/{self._total}",
                text_color="#2ecc71")
            self._log(f"\n🏁 检测完成：已注册 {reg} | 未注册 {c['unregistered']} | 待复检 {c['unknown']}", "ok")
            self._log(f"结果已按日期保存到：{RESULT_ROOT}（跨天任务会分散在多个日期文件夹, 文件名串号 {self.run_tag}）", "info")

    # ---------- 进程清理 ----------
    def _ensure_kill_job(self):
        """创建一个 Windows Job 对象并设 KILL_ON_JOB_CLOSE。
        把引擎进程丢进这个 Job 后, 只要 GUI 进程退出(正常关闭 / 崩溃 / 任务管理器强杀),
        Job 的最后一个句柄随之关闭 → 系统自动终止 Job 内全部进程(含 onefile worker 子进程)。
        纯 ctypes 实现, 不依赖 psutil; 失败一律返回 None(降级到 _kill_tree 即时清理)。"""
        if os.name != "nt":
            return None
        if self._job:
            return self._job
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateJobObjectW.restype = wintypes.HANDLE
            k32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
            k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int,
                                                    wintypes.LPVOID, wintypes.DWORD]
            k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

            class IO_COUNTERS(ctypes.Structure):
                _fields_ = [("ReadOperationCount", ctypes.c_ulonglong),
                            ("WriteOperationCount", ctypes.c_ulonglong),
                            ("OtherOperationCount", ctypes.c_ulonglong),
                            ("ReadTransferCount", ctypes.c_ulonglong),
                            ("WriteTransferCount", ctypes.c_ulonglong),
                            ("OtherTransferCount", ctypes.c_ulonglong)]

            class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", wintypes.LARGE_INTEGER),
                            ("PerJobUserTimeLimit", wintypes.LARGE_INTEGER),
                            ("LimitFlags", wintypes.DWORD),
                            ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t),
                            ("ActiveProcessLimit", wintypes.DWORD),
                            ("Affinity", ctypes.POINTER(ctypes.c_ulong)),
                            ("PriorityClass", wintypes.DWORD),
                            ("SchedulingClass", wintypes.DWORD)]

            class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
                _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                            ("IoInfo", IO_COUNTERS),
                            ("ProcessMemoryLimit", ctypes.c_size_t),
                            ("JobMemoryLimit", ctypes.c_size_t),
                            ("PeakProcessMemoryUsed", ctypes.c_size_t),
                            ("PeakJobMemoryUsed", ctypes.c_size_t)]

            JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
            JobObjectExtendedLimitInformation = 9

            job = k32.CreateJobObjectW(None, None)
            if not job:
                return None
            info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not k32.SetInformationJobObject(job, JobObjectExtendedLimitInformation,
                                               ctypes.byref(info), ctypes.sizeof(info)):
                k32.CloseHandle(job)
                return None
            self._job = job
            self._k32 = k32
            return job
        except Exception:
            return None

    def _assign_to_job(self, p):
        """把引擎进程(及其后续派生的 worker)纳入 KILL_ON_JOB_CLOSE Job。失败静默降级。"""
        if os.name != "nt" or p is None:
            return
        try:
            job = self._ensure_kill_job()
            if not job:
                return
            handle = getattr(p, "_handle", None)
            if handle:
                self._k32.AssignProcessToJobObject(job, int(handle))
        except Exception:
            pass

    def _kill_tree(self, p):
        if p is None:
            return
        pid = None
        try:
            pid = p.pid
        except Exception:
            pid = None
        # 1) psutil 递归杀整棵子树: 先一次性抓全子孙再杀, 避免杀父后子进程被重挂(re-parent)漏网。
        if pid is not None:
            try:
                import psutil
                try:
                    root = psutil.Process(pid)
                    victims = root.children(recursive=True)
                    victims.append(root)
                except Exception:
                    victims = []
                for pr in victims:
                    try:
                        pr.kill()
                    except Exception:
                        pass
                if victims:
                    try:
                        psutil.wait_procs(victims, timeout=3)
                    except Exception:
                        pass
            except Exception:
                pass
        # 2) taskkill 兜底(psutil 缺失/漏网时), /T 连带子树。
        try:
            if os.name == "nt" and pid is not None:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                p.terminate()
        except Exception:
            try:
                p.terminate()
            except Exception:
                pass

    def _kill_pid_tree(self, pid):
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                os.kill(int(pid), 9)
        except Exception:
            pass

    def _cleanup_leftover(self):
        """启动时清理上次崩溃/强关遗留的本工具检测子进程僵尸 (按脚本名精确匹配, 排除自身)。"""
        me = os.getpid()
        safe = {me}
        killed = 0
        try:
            import psutil
            try:
                safe.add(psutil.Process(me).ppid())
            except Exception:
                pass
            for proc in psutil.process_iter(["pid", "name", "cmdline"]):
                try:
                    if proc.pid in safe:
                        continue
                    name = (proc.info["name"] or "").lower()
                    cl = " ".join(proc.info["cmdline"] or [])
                    # 开发态: python ... check_appleid_create.py;  打包态: engine.exe(进程名即可)
                    is_dev = ("python" in name and "check_appleid_create.py" in cl)
                    is_exe = (name == "engine.exe")
                    if is_dev or is_exe:
                        self._kill_pid_tree(proc.pid)
                        killed += 1
                except Exception:
                    pass
        except Exception:
            pass
        if killed:
            self.after(0, lambda: self._log(f"[启动清理] 已清除 {killed} 个上次遗留的检测进程", "warn"))

    def _on_close(self):
        try:
            self._save_proxy()
        except Exception:
            pass
        if self._poll_after_id:
            try:
                self.after_cancel(self._poll_after_id)
            except Exception:
                pass
        self._kill_tree(self.proc)
        try:
            if getattr(self, "_log_fh", None):
                self._log_fh.close()
        except Exception:
            pass
        self.destroy()
        # 硬退出: 界面库后台非守护线程会拖住进程不随关窗退出; 清理已完成、引擎有 Job 兜底, 此处直接终止最干净
        os._exit(0)


if __name__ == "__main__":
    AppleExistApp().mainloop()
