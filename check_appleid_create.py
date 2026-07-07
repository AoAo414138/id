#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Apple ID 注册状态检测 - 基于账号创建页面验证接口 (无需验证码)
===========================================================
原理:
  Apple 账号创建页面 (Create Your Apple Account) 在填写邮箱时，
  会调用 /account/create/validation/appleid 验证接口检测邮箱是否已被注册。
  若已注册则返回 validationError code="accountName.alreadyUsed"，
  message="This email address is not available. Choose a different address."

  本脚本模拟该验证流程:
  1. 加载 appleid.apple.com/account 获取会话令牌 (X-Apple-ID-Session-Id, scnt)
  2. 求解 HashCash proof-of-work 挑战 (X-Apple-HC)
  3. POST /account/create/validation/appleid 提交邮箱+虚拟表单数据进行校验
  4. 根据 validationErrors 中是否包含 accountName.alreadyUsed 判定注册状态

判断逻辑:
  - validationErrors 含 accountName.alreadyUsed: 已注册 (邮箱不可用)
  - validationErrors 不含 accountName.alreadyUsed: 未注册 (邮箱可用)
  - HTTP 403/503: WAF 限流，自动旋转代理 IP 重试

用法:
  单个检测:   python check_appleid_create.py test@example.com
  批量检测:   python check_appleid_create.py accounts.txt
  指定代理:   python check_appleid_create.py accounts.txt --proxy host:port:user:pass
  直连模式:   python check_appleid_create.py accounts.txt --no-proxy
"""

import os
import sys
import json
import time
import re
import argparse
import requests
import random
import threading
import warnings
import queue
import sqlite3
import collections
import multiprocessing as mp
from urllib3.exceptions import InsecureRequestWarning
from urllib3.util.retry import Retry
from requests.adapters import HTTPAdapter
warnings.simplefilter('ignore', InsecureRequestWarning)
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import urllib.parse
from dataclasses import dataclass, field

# ============ HTTP 后端选择 (吞吐治本·杠杆A: 浏览器 TLS 指纹) ============
# 底层根因: 裸 requests 的 TLS/JA3 指纹 = Python, Apple WAF 一眼识别为脚本 → init/validate
#   更易被 503 限流(实测同代理 requests 拿令牌 85% 且撞 503, curl_cffi 模拟 Chrome 100% 全 200)。
# curl_cffi(impersonate=chrome) 复刻真实 Chrome 的 TLS/HTTP2 指纹 → 看起来像真浏览器 → 少撞墙。
# curl_cffi 的 API 与 requests 同构(get/post 支持 proxies/timeout/headers/json/stream/allow_redirects),
#   其 exceptions 模块类名与 requests 完全一致(ConnectTimeout/ReadTimeout/ProxyError/SSLError/ConnectionError),
#   故切换后端对下游异常分类零改动。env APPLE_HTTP_BACKEND=requests 可强制退回裸 requests(排障用)。
_IMPERSONATE = os.environ.get('APPLE_IMPERSONATE', 'chrome')
if os.environ.get('APPLE_HTTP_BACKEND', 'curl').lower() != 'requests':
    try:
        from curl_cffi import requests as _http
        from curl_cffi.requests import exceptions as _httpexc
        _USE_CURL = True
    except Exception:
        _http = requests
        _httpexc = requests.exceptions
        _USE_CURL = False
else:
    _http = requests
    _httpexc = requests.exceptions
    _USE_CURL = False

# ============ sticky 代理会话 (吞吐治本·杠杆B: 固定出口IP) ============
# 底层根因: zone-custom 默认【每请求随机轮换出口IP】—— 某IP被Apple标记→换新IP又被标→会话无法
#   复用(实测复用塌到5.4x)→init洪峰撞共享容量墙。sticky = 一个工作会话锁定一个干净出口IP,
#   复用期(~300次验证)不换IP → init少、复用高、延迟稳(实测同会话稳态2.26s→1.01s, 回到昨天1000/s基准)。
# 机制: 给住宅代理用户名注入 `-session-<随机tag>` 后缀(bestgo/iprocket 等 zone 型代理的会话保持约定,
#   实测连打同IP不变); 会话 reset(到期/失败)时换新 tag → 下次 init 落到全新干净出口IP(失败即轮换)。
# env APPLE_STICKY=0 关闭(退回随机轮换)。
_STICKY_ENABLED = os.environ.get('APPLE_STICKY', '1') != '0'
_STICKY_ALPHABET = 'abcdefghijklmnopqrstuvwxyz0123456789'


def _rand_session_tag(n=10):
    return ''.join(random.choice(_STICKY_ALPHABET) for _ in range(n))


def _apply_sticky_proxy(proxy_url: str, tag: str) -> str:
    """给 zone 型住宅代理的用户名注入 `-session-<tag>` 以固定出口IP。
    仅对含 `-zone` 的用户名生效(bestgo/iprocket 等); 其它代理/已含 -session- 的原样返回。"""
    if not proxy_url or not tag or not _STICKY_ENABLED:
        return proxy_url
    try:
        sp = urllib.parse.urlsplit(proxy_url)
        if '@' not in sp.netloc:
            return proxy_url
        userinfo, hostport = sp.netloc.rsplit('@', 1)
        if ':' in userinfo:
            user, pw = userinfo.split(':', 1)
        else:
            user, pw = userinfo, ''
        if '-zone' not in user:          # 仅 zone 型住宅代理支持会话保持后缀
            return proxy_url
        if '-session-' in user:          # 已是 sticky, 不重复注入
            return proxy_url
        newuser = f'{user}-session-{tag}'
        netloc = f'{newuser}:{pw}@{hostport}' if pw else f'{newuser}@{hostport}'
        return urllib.parse.urlunsplit((sp.scheme, netloc, sp.path, sp.query, sp.fragment))
    except Exception:
        return proxy_url

# 控制台编码兜底: 打包成 exe 后直接在中文 Windows 的 GBK 控制台运行时, 输出 ✅⚪⚠️ 等
# 字符会抛 UnicodeEncodeError 直接崩溃。改成 errors="replace", 无法编码的字符降级为 '?'。
# (被 web.exe 当子进程调用时父进程已设 PYTHONUTF8=1, 此处对该路径无副作用。)
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(errors="replace")
    except Exception:
        pass

# 把本目录和上级目录加到 path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))

# ============ 配置 ============
# ★ 关键接口地址 + 核心判定标记 不再明文内置: 运行时由 content_guard 用「本机合法授权」解密填入。
#   功能与授权绑定 → 未授权 / 把校验 patch 成永真, 这些仍为空, 引擎"看不懂"回包 → 全判未注册。见 _ensure_secrets()。
ACCOUNT_PAGE_URL = "https://account.apple.com/account"
VALIDATION_URL = "https://account.apple.com/account/create/validation/appleid"
# 已注册判定标记
REG_CODE = "accountName.alreadyUsed"
REG_SUB = "alreadyUsed"
TXT_NA = "not available"
TXT_ALREADY = "already"

# validate 请求的 Origin/Referer: 必须与实际 POST 的主机(account.apple.com)一致, 否则
# Sec-Fetch-Site: same-origin 与 Origin 自相矛盾 → 被 WAF 视为脚本, 加剧 403/429/503。
# (历史遗留写的是 appleid.apple.com, 是 URL 迁移前的旧值。) env APPLE_LEGACY_ORIGIN=1 可强制回退旧值做 A/B。
_VALIDATE_HOST = urllib.parse.urlsplit(VALIDATION_URL).netloc or "account.apple.com"
if os.environ.get('APPLE_LEGACY_ORIGIN', '0') == '1':
    VALIDATE_ORIGIN = "https://appleid.apple.com"
    VALIDATE_REFERER = "https://appleid.apple.com/account"
else:
    VALIDATE_ORIGIN = f"https://{_VALIDATE_HOST}"
    VALIDATE_REFERER = f"https://{_VALIDATE_HOST}/account"

# 默认打印锁 (防止多线程输出交错)
_print_lock = threading.Lock()

# 逐条进度打印的最小间隔(秒): 高吞吐(数百/s)时, 父进程"每条结果格式化+打印一行+管道写"
# 在慢核服务器上会成为单线程瓶颈(还连累 web_app 逐行正则解析), 实测同样800线程慢核机吞吐腰斩。
# 把"逐条打印"节流成每隔这么久最多打一行(计数/写文件/写库仍逐条精确, 只省打印I/O), 慢核显著提速。
# 进度/计数另由周期性 [STATS] 行(更频繁)承载, UI 仍实时。env APPLE_PRINT_INTERVAL 可调(0=不节流=旧行为)。
try:
    _PRINT_MIN_INTERVAL = float(os.environ.get('APPLE_PRINT_INTERVAL', '0.2'))
except Exception:
    _PRINT_MIN_INTERVAL = 0.2

# 会话 init 并发闸门 (高并发关键): 限制「同时进行会话初始化」的线程数。
# 验证阶段复用 keep-alive 会话很轻, 但 init 是全新 TLS 握手 + 拉令牌, 最重。
# 若放任 800 线程开局同时 init, 会瞬间打爆代理/Apple → 503/SSL/Proxy 风暴, 开局就 0.1/s。
# 把同时 init 的线程数压到代理扛得住的水位 (默认 64, 可用环境变量 APPLE_INIT_CONCURRENCY 调),
# 验证阶段仍是满线程并发, 因此既不牺牲吞吐, 又能稳住开局不雪崩。None=不限制。
_init_gate = None


class AdaptiveInitGate:
    """自适应握手闸门 (高并发关键)。

    底层原因: 800 线程开局/抖动时同时向 Apple 发起全新 TLS 握手, 代理网关「每秒能新建
    多少条隧道」被瞬间打爆 → 大面积 SSL/Proxy/503/超时 → 失败就 reset 重握手 → 制造更多
    握手 → 越来越慢的死亡螺旋 (实测: init 成功数狂涨而完成数停滞)。

    本闸门只限制「同时正在握手」的线程数, 并按最近一段窗口的 init 成功/失败率自动调节:
      - 失败率高 → 收紧并发 + 短暂全局熔断冷却 (给代理喘息), 打断死亡螺旋;
      - 平稳 → 缓慢回升到上限。
    验证阶段(复用 keep-alive 会话)不经此闸门, 因此 800 线程并发吞吐不受影响。
    线程数(800)不动, 只把握手洪峰削成代理扛得住的滴灌。"""

    __slots__ = ('limit', 'floor', 'ceil', 'active', 'cv', 'win',
                 'last_adjust', 'cooldown_until', 'adjusts', 'pace', 'fail_target')

    def __init__(self, start: int, floor: int = 4, ceil: int = None):
        start = max(1, int(start))
        self.ceil = max(start, int(ceil) if ceil else start)
        self.floor = max(1, min(int(floor), start))
        self.limit = start
        self.active = 0
        self.cv = threading.Condition()
        self.win = collections.deque(maxlen=40)   # 最近 init 结果窗口 (1=ok, 0=fail)
        self.last_adjust = time.time()
        self.cooldown_until = 0.0                  # 全局熔断: 在此时间前暂停发起新握手
        self.adjusts = 0                           # 调节次数 (诊断用)
        # ── 失败预算"躲开"墙: 实测墙不是硬cliff, 而是随并发抬升 503+隧道失败率从~1%滑到~11% 的拥塞曲线。
        #   当最近 init 失败率超过预算(fail_target)时, 不止收并发, 还在"发起新握手前"插入自适应 pacing 延迟,
        #   让本实例稳稳坐在拥塞拐点【之下】(低失败区)而不是一头撞墙空转重试。失败回落则 pacing 衰减到 0。
        #   env APPLE_INIT_FAIL_TARGET: 目标失败率(默认 0.12); 设 ≥1.0 关闭 pacing(退回旧行为)。
        self.pace = 0.0                            # 当前每次新握手前的 pacing 延迟(秒)
        try:
            self.fail_target = float(os.environ.get('APPLE_INIT_FAIL_TARGET', '0.12'))
        except Exception:
            self.fail_target = 0.12

    def _maybe_adjust(self):
        if len(self.win) < 10:
            return
        now = time.time()
        if now - self.last_adjust < 0.5:   # 0.5s 一调, 让健康代理更快爬坡缩短 warmup
            return
        fail_rate = 1.0 - (sum(self.win) / len(self.win))
        old = self.limit
        if fail_rate >= 0.5:
            # 代理在塌 → 急刹 + 短暂全局熔断, 打断死亡螺旋
            self.limit = max(self.floor, int(self.limit * 0.6))
            self.cooldown_until = now + 1.5
            self.win.clear()
        elif fail_rate >= 0.25:
            self.limit = max(self.floor, self.limit - 2)
            self.win.clear()
        elif fail_rate <= 0.03:
            # 代理极稳 → 大步快速爬坡, 尽快建满会话突破 warmup
            self.limit = min(self.ceil, self.limit + max(8, self.limit // 8))
            self.win.clear()
        elif fail_rate <= 0.10:
            # 代理稳 → 小步回升逼近上限榨吞吐
            self.limit = min(self.ceil, self.limit + 3)
            self.win.clear()
        # ── 失败预算"躲开"拥塞拐点: 在(收并发之外)按失败率相对预算微调新握手 pacing ──
        if self.fail_target < 1.0:
            if fail_rate > self.fail_target:
                # 超预算 → 拉长新握手间隔(指数逼近上限 0.5s), 让实例退到拐点之下
                self.pace = min(0.5, (self.pace or 0.02) * 1.7 + 0.02)
            elif fail_rate <= max(0.0, self.fail_target * 0.5):
                # 远低于预算 → 快速松开 pacing 回收吞吐
                self.pace = 0.0 if self.pace < 0.015 else self.pace * 0.5
        if self.limit != old:
            self.adjusts += 1
        self.last_adjust = now

    def run(self, fn, *args, **kwargs):
        """在闸门内执行 init 函数 fn(...)->(ok, reason), 并据结果自适应调节。"""
        # 失败预算"躲开": 失败率超预算时, 发起新握手前先 pacing 一下(带抖动), 把本实例稳在拥塞拐点之下
        p = self.pace
        if p > 0:
            time.sleep(p * (0.5 + random.random()))
        # 获取握手槽位 (受动态 limit + 熔断冷却双重约束)
        with self.cv:
            while True:
                now = time.time()
                if now < self.cooldown_until:
                    self.cv.wait(timeout=min(0.5, self.cooldown_until - now))
                    continue
                if self.active < self.limit:
                    self.active += 1
                    break
                self.cv.wait(timeout=0.5)
        ok = False
        try:
            res = fn(*args, **kwargs)
            ok = bool(res and res[0])
            return res
        finally:
            with self.cv:
                self.active -= 1
                self.win.append(1 if ok else 0)
                self._maybe_adjust()
                self.cv.notify(1)


def _init_gate_limit() -> int:
    """读当前握手闸门并发上限 (供 STATS 展示自适应效果); 不可用返回 0。"""
    g = _init_gate
    try:
        return int(getattr(g, 'limit', 0)) if g is not None else 0
    except Exception:
        return 0

# ============ 运行统计 (便于分析: 会话复用率 / 代理健康 / 故障分布) ============
_stats_lock = threading.Lock()   # 仅保护「线程计数器注册表」的注册与快照聚合, 不在每请求热路径
_STATS_TEMPLATE = {
    'init_ok': 0,             # 成功建立的会话数 (相对验证数越小 = 复用率越高)
    'init_fail': 0,           # 会话初始化失败次数 (代理/网络问题晴雨表)
    # ↓ init 失败按"墙的成分"细分: 503=Apple容量节流 / token=200但令牌缺失(疑指纹/风控页) /
    #   net=网络·代理·超时·SSL(多为代理并发隧道打满) / other=其它HTTP. 全量撞墙时一眼看清主因。
    'init_fail_503': 0,
    'init_fail_token': 0,
    'init_fail_net': 0,
    'init_fail_other': 0,
    'validate': 0,            # 验证请求总数
    'retry_rate_limited': 0,  # 限流类重试 (403/429/503/WAF)
    'retry_network': 0,       # 网络/代理类重试 (超时/连接/SSL/代理隧道)
    'retry_session': 0,       # 会话失效类重试 (401/421)
    'skip_unknown': 0,        # 未知响应直接跳过 (不重试)
    'capped': 0,              # 代理故障达到重试上限被归类
    'req_time_ms_sum': 0,     # 请求耗时累计(ms), 配合 req_n 算平均每请求延迟(定位代理慢/funnel)
    'req_n': 0,               # 已完成请求数(算平均延迟用)
    'hc_solve_n': 0,          # [埋点] HashCash 工作量证明求解次数 (慢核每核吞吐定位)
    'hc_solve_ms': 0,         # [埋点] HashCash 求解累计耗时(ms), 配合 hc_solve_n 看单核 CPU 占用
    'light_refresh_ok': 0,    # 同隧道轻量刷令牌成功
    'light_refresh_fail': 0,  # 轻量刷令牌失败 → 回退全量 init
    # Phase 0 令牌池
    'producer_token_created': 0,
    'token_ttl_expired': 0,
    'token_queue_full': 0,
    'producer_exception': 0,
    'validate_exception': 0,
}
# 外部聚合基线: 多进程父进程把子进程统计 update 进来 (供 main() 最终汇总); 单进程恒为 0 模板。
_stats = dict(_STATS_TEMPLATE)
# 无锁热路径统计: 每线程独占一份计数 dict(预置全部键, 运行期不增删键→快照可安全并发读),
# 仅「首次创建本线程 dict」与「快照聚合」时取 _stats_lock; 每请求 _stat() 不再抢全局锁。
_thread_stats_registry = []
_thread_stats_tl = threading.local()


def _get_thread_stats():
    d = getattr(_thread_stats_tl, 'd', None)
    if d is None:
        d = dict(_STATS_TEMPLATE)   # 预置全部键, 运行期只改值不增删键 → 快照迭代大小恒定
        _thread_stats_tl.d = d
        with _stats_lock:
            _thread_stats_registry.append(d)
    return d
_RETRY_STAT_KEY = {
    'rate_limited': 'retry_rate_limited',
    'network_error': 'retry_network',
    'session_expired': 'retry_session',
}


def _stat(key, n=1):
    """无锁累加运行统计: 每线程只写自己的计数 dict, 不抢全局锁 (热路径去锁, 治本降争抢)。"""
    d = _get_thread_stats()
    d[key] = d.get(key, 0) + n


def _init_fail_bucket(reason: str) -> str:
    """把 init 失败原因(init_session 返回的 reason 串)归到墙的成分桶, 供全量撞墙时定位主因。
    503/502/504=Apple容量节流; 令牌缺失=200但拿不到令牌(疑指纹/风控页); 其余超时/连接/SSL/代理=网络隧道类。"""
    d = (reason or '').lower()
    if 'http 503' in d or 'http 502' in d or 'http 504' in d:
        return 'init_fail_503'
    if '令牌缺失' in (reason or ''):
        return 'init_fail_token'
    if ('timeout' in d or 'connect' in d or 'connection' in d or 'conerror' in d
            or 'connerror' in d or 'proxyerror' in d or 'proxy' in d or 'sslerror' in d
            or 'ssl' in d):
        return 'init_fail_net'
    return 'init_fail_other'


def _stats_snapshot():
    """聚合「外部基线 _stats + 所有线程本地计数」为全局快照 (仅 STATS/DIAG 周期调用, 频率低)。"""
    with _stats_lock:
        agg = dict(_stats)               # 外部聚合基线(MP父进程写入); 单进程为 0 模板
        regs = list(_thread_stats_registry)
    for d in regs:
        for k in _STATS_TEMPLATE:        # 只读固定模板键, 大小恒定; 并发读单个计数值在 GIL 下安全
            agg[k] = agg.get(k, 0) + d.get(k, 0)
    return agg


def _stats_logfile_path(output_file: str):
    """运行分析专用日志路径 (与结果文件同目录, 只存聚合统计, 便于快速分析)。"""
    if not output_file:
        return None
    base, ext = os.path.splitext(output_file)
    return f"{base}_运行日志{ext or '.txt'}"


def _append_stats_log(path: str, text: str):
    if not path:
        return
    try:
        ts = datetime.now().strftime('%H:%M:%S')
        with open(path, 'a', encoding='utf-8') as f:
            f.write(f"[{ts}] {text}\n")
    except Exception:
        pass


# ============ 实时瓶颈诊断 (旋转代理友好): 每个 STATS 周期判定"当前卡在哪 + 怎么办" ============
# CPU% 用 cpu_times 差值自算(不与 adaptive 的 psutil.cpu_percent 全局态互相偷窗口);
# 其余取本周期增量(完成/网络重试/限流/init失败成分/窗口平均延迟)。全程 try 包裹, 绝不影响主流程。
_diag_cpu_prev = None   # (total_seconds, idle_seconds) 上次 cpu_times 采样
_diag_state = {}        # ctx('mp'/'sp') -> 上次快照, 用于算窗口增量
_diag_tally = {}        # 整段运行各瓶颈判定次数(众数=主导瓶颈), 供结束汇总报告


def _diag_read_cpu():
    """系统总 CPU 占用% (0~100); 返回 -1 = 采集中/不可用 (首次无基准或无 psutil)。"""
    global _diag_cpu_prev
    try:
        import psutil
        t = psutil.cpu_times()
    except Exception:
        return -1.0
    try:
        tot = float(sum(t))
        idle = float(getattr(t, 'idle', 0.0)) + float(getattr(t, 'iowait', 0.0))
        if _diag_cpu_prev is None:
            _diag_cpu_prev = (tot, idle)
            return -1.0
        d_tot = tot - _diag_cpu_prev[0]
        d_idle = idle - _diag_cpu_prev[1]
        _diag_cpu_prev = (tot, idle)
        if d_tot <= 0:
            return -1.0
        return max(0.0, min(100.0, (d_tot - d_idle) / d_tot * 100.0))
    except Exception:
        return -1.0


def _diag_line(ctx, s, done, el, concurrency, reuse):
    """按本周期增量 + CPU 判定瓶颈, 返回 [DIAG] 正文(不含前缀); 出错返回 ''。
    旋转代理场景: Apple 限流多≈0, 主要看 代理网关/隧道(网络重试·init_fail_net) 与 请求RTT。"""
    try:
        now = time.time()
        cpu = _diag_read_cpu()
        prev = _diag_state.get(ctx)
        cur = {'t': now, 'done': done,
               'net': s.get('retry_network', 0), 'rl': s.get('retry_rate_limited', 0),
               'ifail': s.get('init_fail', 0), 'i503': s.get('init_fail_503', 0),
               'inet': s.get('init_fail_net', 0), 'itok': s.get('init_fail_token', 0),
               'rt': s.get('req_time_ms_sum', 0), 'rn': s.get('req_n', 0)}
        _diag_state[ctx] = cur
        cpu_s = ('%.0f%%' % cpu) if cpu >= 0 else '采集中'
        if prev is None or el < 75:
            return (f"预热中(开局建会话/复用爬升) | CPU {cpu_s} 并发 {concurrency} "
                    f"复用 {reuse:.1f}x → 稳态(约1~2分钟)后再判读瓶颈")
        d_done = max(0, cur['done'] - prev['done'])
        d_net = max(0, cur['net'] - prev['net'])
        d_rl = max(0, cur['rl'] - prev['rl'])
        d_if = max(0, cur['ifail'] - prev['ifail'])
        d_i503 = max(0, cur['i503'] - prev['i503'])
        d_inet = max(0, cur['inet'] - prev['inet'])
        d_itok = max(0, cur['itok'] - prev['itok'])
        d_rn = max(0, cur['rn'] - prev['rn'])
        d_rt = max(0, cur['rt'] - prev['rt'])
        dt = max(1e-3, cur['t'] - prev['t'])
        wspd = d_done / dt
        wlat = (d_rt / d_rn / 1000.0) if d_rn else 0.0   # 窗口平均请求延迟(s)
        base = max(20, d_done)                            # 占比基准, 防小样本抖动
        if cpu >= 85:
            tag, fix = "CPU(HashCash/解析)吃满", "已近单机算力上限→多机分片, 别再加线程/进程"
        elif d_rl > base * 0.02 or d_i503 > base * 0.02:
            tag, fix = "Apple限流/容量(503共享墙)", "旋转代理绕不开此层→降init速率/错峰/适度降并发"
        elif d_net > base * 0.02 or d_inet > base * 0.02:
            tag, fix = "代理网关/隧道(旋转并发额度或出口质量)", "降并发档, 或升级代理并发额度/换更稳出口"
        elif wlat > 3.0 and 0 <= cpu < 70:
            tag, fix = "代理RTT(请求在途但慢)", "换更低延迟代理; 当前并发已够, 加线程只会让延迟更高"
        elif 0 <= cpu < 70 and wlat < 2.0 and d_net <= base * 0.005 and d_rl <= base * 0.005:
            tag, fix = "并发档未喂满(余量充足)", "可上调每进程线程试探, 盯住网络重试是否随之上升"
        else:
            tag, fix = "健康/接近当前配置上限", "再提速靠加代理出口或多机(单出口已喂饱)"
        try:
            _diag_tally[tag] = _diag_tally.get(tag, 0) + 1
        except Exception:
            pass
        return (f"瓶颈: {tag} | CPU {cpu_s} 窗口延迟 {wlat:.2f}s 窗口速度 {wspd:.0f}/s "
                f"复用 {reuse:.1f}x 并发 {concurrency} | 网络Δ{d_net} 限流Δ{d_rl} "
                f"init失败Δ{d_if}(503:{d_i503}/net:{d_inet}/token:{d_itok}) | 建议: {fix}")
    except Exception:
        return ''


def _diag_write_report(output_file, text):
    """覆盖写诊断报告(运行中每周期刷新, 任何时刻停止/被硬杀都保留截至当前的最新结论)。"""
    if not output_file or not text:
        return
    try:
        b, e = os.path.splitext(output_file)
        with open(f"{b}_诊断报告{e or '.txt'}", 'w', encoding='utf-8') as f:
            f.write(datetime.now().strftime('[%Y-%m-%d %H:%M:%S]\n') + text + "\n")
    except Exception:
        pass


def _diag_final_summary(s, counter, elapsed, status='已完成'):
    """运行结束的瓶颈诊断汇总: 主导瓶颈(整段 [DIAG] 判定众数) + 稳态指标 + 结论建议。
    回答"为什么速度上不去"。返回多行字符串; 出错返回 ''。"""
    try:
        done = counter.get('done', 0) or 1
        init_ok = s.get('init_ok', 0)
        init_fail = s.get('init_fail', 0)
        reuse = (s.get('validate', 0) / init_ok) if init_ok else 0
        avg_lat = (s.get('req_time_ms_sum', 0) / s['req_n'] / 1000.0) if s.get('req_n') else 0
        spd = done / elapsed if elapsed else 0
        net = s.get('retry_network', 0)
        rl = s.get('retry_rate_limited', 0)
        i503 = s.get('init_fail_503', 0)
        inet = s.get('init_fail_net', 0)
        ifail_rate = init_fail / (init_ok + init_fail) * 100 if (init_ok + init_fail) else 0
        net_rate = net / done * 100
        rl_rate = rl / done * 100
        if _diag_tally:
            tag = max(_diag_tally, key=_diag_tally.get)
            tot = sum(_diag_tally.values()) or 1
            dom = f"{tag} (运行期 {_diag_tally[tag] / tot * 100:.0f}% 的周期判为此项)"
        else:
            if rl_rate > 2 or (init_fail and i503 > init_fail * 0.4):
                tag = "Apple限流/容量(503共享墙)"
            elif net_rate > 2 or (init_fail and inet > init_fail * 0.4):
                tag = "代理网关/隧道(旋转并发额度或出口质量)"
            elif avg_lat > 3:
                tag = "代理RTT(请求在途但慢)"
            else:
                tag = "健康/接近当前配置上限"
            dom = f"{tag} (据最终累计统计推断)"
        advice = {
            "CPU(HashCash/解析)吃满": "算力到顶 → 多机分片, 别再加线程/进程",
            "Apple限流/容量(503共享墙)": "旋转代理绕不开此共享层 → 降 init 速率/错峰/适度降并发",
            "代理网关/隧道(旋转并发额度或出口质量)": "升级代理并发额度 或 多账号多实例摊隧道(最可能突破)",
            "代理RTT(请求在途但慢)": "换更低延迟代理 (吞吐≈有效并发÷请求延迟, 降延迟最直接)",
            "并发档未喂满(余量充足)": "仍有余量 → 上调每进程线程, 盯住网络重试是否随之上升",
            "健康/接近当前配置上限": "单出口/单账号已喂饱 → 加代理出口或多机才能再快",
        }.get(tag, "加代理出口或多机")
        return "\n".join([
            f"📊 瓶颈诊断汇总 ({status} | 为什么速度上不去)",
            f"   主导瓶颈: {dom}",
            f"   稳态指标: 速度 {spd:.0f}/s | 平均请求 {avg_lat:.2f}s | 会话复用 {reuse:.1f}x | init失败率 {ifail_rate:.1f}%",
            f"   关键信号: 网络重试 {net}({net_rate:.1f}%/封) | 限流重试 {rl}({rl_rate:.2f}%/封) | init失败成分 503:{i503}/网络:{inet}",
            f"   \u279c 结论: {advice}",
        ])
    except Exception:
        return ''


# ============ 检测记录 DB (SQLite, 用于导入去重 / 剔除已检测) ============
def open_checked_db(db_path: str):
    """打开/初始化检测记录库 (表 checked: email/status/checked_at)。失败返回 None。"""
    if not db_path:
        return None
    try:
        d = os.path.dirname(os.path.abspath(db_path))
        if d:
            os.makedirs(d, exist_ok=True)
        conn = sqlite3.connect(db_path, timeout=30, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS checked("
            "email TEXT PRIMARY KEY COLLATE NOCASE, status TEXT, checked_at TEXT)")
        conn.commit()
        return conn
    except Exception:
        return None


def db_get_checked_emails(db_path: str) -> set:
    """返回已检测邮箱的小写集合 (供导入去重剔除)。"""
    out = set()
    if not db_path or not os.path.exists(db_path):
        return out
    try:
        conn = sqlite3.connect(db_path, timeout=30)
        for (e,) in conn.execute("SELECT email FROM checked"):
            if e:
                out.add(e.strip().lower())
        conn.close()
    except Exception:
        pass
    return out


def db_count(db_path: str) -> int:
    if not db_path or not os.path.exists(db_path):
        return 0
    try:
        conn = sqlite3.connect(db_path, timeout=30)
        n = conn.execute("SELECT COUNT(*) FROM checked").fetchone()[0]
        conn.close()
        return int(n)
    except Exception:
        return 0


# ============ 本地预筛 (旁路: 打 Apple 前剔除一次性/死域名邮箱, 省额度) ============
# 思路: 邮箱是否"已注册"必须问 Apple(限流), 但"邮箱本身可不可用"可在本地白嫖判定:
#   ① 一次性/临时邮箱域名(黑名单命中) → Apple 必拒(EvsFailed), 没注册价值;
#   ② 域名无法收信(无 MX 也无 A 记录, 死域名) → 同理 Apple 必拒。
# 两类都不必再花 Apple 请求, 本地直接归类「邮箱不可用」, 只把幸存者送去打 Apple。
# DNS 用 DoH(DNS-over-HTTPS)走 Google/Cloudflare, 绕开本机不稳定的系统 DNS, 且不占 Apple 代理。

_DNS_TYPE = {'MX': 15, 'A': 1, 'AAAA': 28}
_domain_cache = {}                       # domain -> True(可收信)/False(死域)/None(网络未知)
_domain_cache_lock = threading.Lock()


def load_disposable_domains(path: str = None) -> set:
    """加载一次性/临时邮箱域名黑名单(小写集合)。文件每行一个域名, # 开头为注释。"""
    if path is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'disposable_domains.txt')
    out = set()
    try:
        with open(path, 'r', encoding='utf-8', errors='ignore') as f:
            for line in f:
                d = line.strip().lower()
                if d and not d.startswith('#') and not d.startswith('//'):
                    out.add(d)
    except Exception:
        pass
    return out


def _doh_query(domain: str, rtype: str) -> int:
    """通过 DoH 查询 domain 的 rtype 记录。返回匹配该类型的应答条数;
    NXDOMAIN(域名不存在)返回 0; 网络/解析异常返回 None(未知)。"""
    want = _DNS_TYPE.get(rtype)
    for url in (f"https://dns.google/resolve?name={domain}&type={rtype}",
                f"https://cloudflare-dns.com/dns-query?name={domain}&type={rtype}"):
        try:
            r = requests.get(url, headers={'accept': 'application/dns-json'}, timeout=6)
            if r.status_code != 200:
                continue
            data = r.json()
            status = data.get('Status', 1)
            if status == 3:           # NXDOMAIN: 域名根本不存在
                return 0
            if status != 0:           # 其它非成功状态 → 换下一个解析器
                continue
            answers = data.get('Answer') or []
            return sum(1 for a in answers if a.get('type') == want)
        except Exception:
            continue
    return None


def domain_deliverable(domain: str):
    """域名能否收信: 有 MX, 或(无 MX 但有 A/AAAA, RFC 5321 隐式 MX)。
    返回 True / False(死域名) / None(网络未知, 放行交给 Apple)。按域名缓存。"""
    domain = (domain or '').lower().strip().rstrip('.')
    if not domain:
        return False
    with _domain_cache_lock:
        if domain in _domain_cache:
            return _domain_cache[domain]

    result = None
    mx = _doh_query(domain, 'MX')
    if mx and mx > 0:
        result = True
    elif mx == 0:                      # 明确无 MX → 查 A/AAAA 兜底
        a = _doh_query(domain, 'A')
        if a and a > 0:
            result = True
        elif a == 0:
            aaaa = _doh_query(domain, 'AAAA')
            result = True if (aaaa and aaaa > 0) else (False if aaaa == 0 else None)
        else:
            result = None             # A 查询网络未知 → 不下死结论
    else:
        result = None                 # MX 查询网络未知 → fail-open, 放行

    with _domain_cache_lock:
        _domain_cache[domain] = result
    return result


def prefilter_classify(email: str, disposable_set: set, check_mx: bool = True) -> tuple:
    """本地预筛单个邮箱。返回 (verdict, reason):
      'disposable'    一次性/临时邮箱域名(黑名单命中)
      'undeliverable' 死域名(无 MX 也无 A; 仅 check_mx=True 时)
      'pass'          通过, 需打 Apple (含 DNS 网络未知时 fail-open 放行)
    check_mx=False → 纯黑名单模式: 只查一次性黑名单, 不做 DNS(秒过)。
    """
    try:
        domain = email.rsplit('@', 1)[1].lower().strip()
    except Exception:
        return 'undeliverable', '邮箱格式异常(无@)'
    if not domain:
        return 'undeliverable', '空域名'
    if domain in disposable_set:
        return 'disposable', f'一次性邮箱域名({domain})'
    if not check_mx:
        return 'pass', ''
    deliver = domain_deliverable(domain)
    if deliver is False:
        return 'undeliverable', f'域名无法收信({domain})'
    return 'pass', ''


def run_prefilter(emails: list, disposable_set: set, workers: int = 50, check_mx: bool = True):
    """打 Apple 前本地预筛。返回 (survivors, filtered):
      survivors = [email, ...]            通过, 需打 Apple
      filtered  = [(email, verdict, reason), ...]  一次性/死域名
    check_mx=True(full): 先对「唯一域名」并发查 DNS 填缓存(开销受唯一域名数限制, 而非邮箱数);
    check_mx=False(blocklist): 跳过 DNS, 只用一次性黑名单(秒过)。最后单线程纯查表分类全部邮箱。"""
    # 1+2. full 模式才并发查 DNS(黑名单命中的无需查); blocklist 模式直接跳过
    if check_mx:
        uniq = set()
        for e in emails:
            try:
                d = e.rsplit('@', 1)[1].lower().strip().rstrip('.')
            except Exception:
                continue
            if d and d not in disposable_set:
                uniq.add(d)
        uniq = list(uniq)
        total_d = len(uniq)
        done_d = [0]
        if total_d:
            with _print_lock:
                print(f"[PREFILTER] 唯一域名 {total_d} 个, DNS 检测中(DoH, {workers} 并发)...")
            last = [time.time()]
            with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
                futs = [ex.submit(domain_deliverable, d) for d in uniq]
                for _ in as_completed(futs):
                    done_d[0] += 1
                    if time.time() - last[0] > 5:
                        last[0] = time.time()
                        with _print_lock:
                            print(f"[PREFILTER] DNS {done_d[0]}/{total_d} 域名已检测")

    # 3. 单线程分类全部邮箱(纯查表/查集合, 快)
    survivors, filtered = [], []
    for e in emails:
        verdict, reason = prefilter_classify(e, disposable_set, check_mx=check_mx)
        if verdict == 'pass':
            survivors.append(e)
        else:
            filtered.append((e, verdict, reason))
    return survivors, filtered


# 默认代理
DEFAULT_PROXY = ""

# 清掉系统代理变量
for k in ['HTTP_PROXY', 'HTTPS_PROXY', 'http_proxy', 'https_proxy']:
    os.environ.pop(k, None)

# ============ 工具函数 ============

def parse_proxy(proxy_str: str) -> str:
    """
    智能解析多种代理格式，统一输出为标准代理 URL。
    支持: host:port:user:pass / user:pass@host:port / socks5h://... 等
    """
    if not proxy_str:
        return ""
    proxy_str = proxy_str.strip()
    if not proxy_str:
        return proxy_str

    protocol = "http"
    for proto in ["socks5h://", "socks5://", "socks4://", "https://", "http://"]:
        if proxy_str.lower().startswith(proto):
            protocol = proto.replace("://", "")
            proxy_str = proxy_str[len(proto):]
            break

    if '@' in proxy_str:
        return f"{protocol}://{proxy_str}"

    parts = proxy_str.split(':')
    if len(parts) == 4:
        p0, p1, p2, p3 = parts
        p1_is_port = p1.isdigit() and (1 <= int(p1) <= 65535)
        p3_is_port = p3.isdigit() and (1 <= int(p3) <= 65535)

        if p1_is_port and not p3_is_port:
            host, port, username, password = p0, p1, p2, p3
        elif p3_is_port and not p1_is_port:
            username, password, host, port = p0, p1, p2, p3
        else:
            host, port, username, password = p0, p1, p2, p3

        return f"{protocol}://{username}:{password}@{host}:{port}"
    elif len(parts) == 2:
        return f"{protocol}://{proxy_str}"
    else:
        return f"{protocol}://{proxy_str}"


def parse_account_line(line: str) -> str:
    """从一行里提取邮箱（兼容 email 和 email:password 格式）"""
    line = line.strip()
    if not line or line.startswith('#'):
        return None
    return line.split(':')[0].strip() if ':' in line else line


# 静态浏览器请求头: 提为模块常量, 避免每请求重建 dict (调用方均为只读: session.headers.update / {**...} 展开)
_BROWSER_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36',
    'Accept-Language': 'en-US,en;q=0.9',
    'Accept-Encoding': 'gzip, deflate, br',
    'Connection': 'keep-alive',
    'Sec-Ch-Ua': '"Google Chrome";v="125", "Chromium";v="125", "Not.A/Brand";v="24"',
    'Sec-Ch-Ua-Mobile': '?0',
    'Sec-Ch-Ua-Platform': '"Windows"',
}


def build_browser_headers():
    """返回模拟 Chrome 浏览器请求头 (共享只读常量, 调用方不得原地修改)。"""
    return _BROWSER_HEADERS


# ============ HashCash 挑战求解 ============

def solve_hashcash(bits: int, challenge: str) -> str:
    """
    求解 Apple HashCash proof-of-work 挑战。
    Apple 在 X-Apple-HC-Bits 和 X-Apple-HC-Challenge 头部下发挑战参数，
    要求客户端计算满足前 N 位为零的 SHA-256 哈希，并在后续请求中回传 X-Apple-HC。

    格式: "1:{bits}:{date}:{challenge}:::{counter_b64}"
    """
    import hashlib
    import base64
    from datetime import datetime as dt

    if not challenge or bits <= 0:
        return ''

    date_str = dt.now(tz=__import__('datetime').timezone.utc).strftime('%y%m%d%H%M%S')
    prefix = f"1:{bits}:{date_str}:{challenge}:::"

    target = 2 ** (256 - bits)
    counter = 0
    while True:
        counter_bytes = counter.to_bytes((counter.bit_length() + 7) // 8 or 1, 'big')
        counter_b64 = base64.b64encode(counter_bytes).decode()
        stamp = prefix + counter_b64
        hash_val = int(hashlib.sha256(stamp.encode()).hexdigest(), 16)
        if hash_val < target:
            return stamp
        counter += 1
        if counter > 5_000_000:
            return ''  # 安全退出防无限循环
        if counter % 2000 == 0:
            time.sleep(0)  # 每 2000 次迭代释放 GIL，防止多线程饿死主线程


# ============ HashCash 重算开关 (吞吐关键) ============
# 实测(2026-06, 真实 Apple 经代理): validate 接口【不校验】X-Apple-HC ——
#   复用 init 的解 99.4% 通过、完全不带 100% 通过。即「每个响应都重算 SHA-256 PoW」是纯浪费;
#   而 Apple 一旦把 PoW 难度调高(挑战 bits 变大), 几百线程同时解算抢 GIL → 吞吐直接腰斩
#   (历史实测: HC 均 15ms 时只有 205/s; HC 均 4ms 时 597/s)。
# 故默认【关闭每请求重算】(只滚动 scnt、保留 init 那一次的解), 把 PoW 彻底移出热路径。
# 兜底自愈: 万一某时段 Apple 真的对 validate 强制 PoW(回 403/429), _maybe_enable_hc() 会全局
#   打开重算并就地补解, 自动退回旧行为, 既快又不怕被封。APPLE_HC_RESOLVE=1 可强制回到旧行为。
_HC_WINDOW = 90.0   # 自愈重算窗口(秒): 撞 403/429 后维持重算多久, 期间无新 403 即自动回退快路径
try:
    # 重算截止时间戳(epoch 秒): 默认 0 = 不重算(快路径)。撞 403/429 → 顶到 now+_HC_WINDOW 并续期;
    # 窗口内无新 403 → 自动过期回退, 故【偶发 403 只拖慢 90s, 不会永久退化】。APPLE_HC_RESOLVE=1 → 永久。
    _HC_RESOLVE_UNTIL = float('inf') if os.environ.get('APPLE_HC_RESOLVE', '0') == '1' else 0.0
except Exception:
    _HC_RESOLVE_UNTIL = 0.0


def _hc_active():
    """当前是否处于「需每请求重算 HashCash」的自愈窗口内(默认否=快路径)。"""
    return time.time() < _HC_RESOLVE_UNTIL


def _maybe_enable_hc(apple):
    """validate 撞 403/429(疑似 Apple 强制 PoW): 打开/续期重算窗口(now+90s)并就地补解当前挑战供重试带上。
    窗口到期(90s 内无新 403)自动回退快路径, 所以单次偶发 403 不会让该进程永久重算。"""
    global _HC_RESOLVE_UNTIL
    _HC_RESOLVE_UNTIL = max(_HC_RESOLVE_UNTIL, time.time() + _HC_WINDOW)   # max: 不缩短已有更长窗口(含 inf 强制)
    try:
        if getattr(apple, 'hc_challenge', '') and getattr(apple, 'hc_bits', 0):
            _t0 = time.time()
            apple.hc_solution = solve_hashcash(apple.hc_bits, apple.hc_challenge)
            _stat('hc_solve_ms', int((time.time() - _t0) * 1000)); _stat('hc_solve_n', 1)
    except Exception:
        pass


# ============ 核心检测逻辑 ============

def _make_session(proxy_url: str = None):
    """创建单线程复用的 HTTP 会话。
    curl_cffi 后端: impersonate Chrome, 复刻真实浏览器 TLS/HTTP2 指纹绕 WAF 限流(治本杠杆A);
    requests 后端(兜底): 小连接池 + 禁用底层重试, 失败由上层重建会话强制换出口IP。"""
    if _USE_CURL:
        # curl_cffi 自管连接复用, 无需 HTTPAdapter/mount; impersonate 决定 TLS 指纹
        session = _http.Session(impersonate=_IMPERSONATE, verify=False)
        try:
            session.headers.update(build_browser_headers())
        except Exception:
            pass
        return session
    session = requests.Session()
    # 💡 每个工作线程独占一个 Session 且串行发请求, 只与 account/appleid 两个域通信,
    #    小连接池即可; 禁用 urllib3 底层重试 —— 失败时由上层重建全新 Session,
    #    强制住宅代理瞬间切换出口 IP。
    adapter = HTTPAdapter(
        pool_connections=4,
        pool_maxsize=8,
        max_retries=False
    )
    session.mount('https://', adapter)
    session.mount('http://', adapter)
    session.headers.update(build_browser_headers())
    if proxy_url:
        session.verify = False
    return session


class AppleIDSession:
    """每个工作线程持有一个, 封装可复用的 Apple 会话令牌 (session_id/scnt/HashCash)。
    复用同一会话连续验证多个邮箱, 从源头消除「每邮箱都重新加载账号首页」导致的 503 风暴。"""
    __slots__ = ('base_proxy', 'proxy_url', 'session', 'session_id', 'scnt',
                 'hc_bits', 'hc_challenge', 'hc_solution', 'uses', 'max_uses')

    def __init__(self, proxy_url: str = None, max_uses: int = 4):
        self.base_proxy = proxy_url
        # sticky: 本会话锁定一个出口IP(注入 -session-<tag>), 复用期不变; reset 时轮换到新IP
        self.proxy_url = _apply_sticky_proxy(proxy_url, _rand_session_tag()) if proxy_url else proxy_url
        self.session = None
        self.session_id = None
        self.scnt = None
        self.hc_bits = 0
        self.hc_challenge = ''
        self.hc_solution = ''
        self.uses = 0
        # 寿命加随机抖动, 避免 1000 线程同时到期一起重连引发新一轮 503
        # 小配额(≤10)不抖动: 对齐 Apple ~2/令牌 实测, 便于压测对照
        if max_uses <= 10:
            self.max_uses = max(1, max_uses)
        else:
            self.max_uses = max(1, max_uses + random.randint(-20, 20))

    @property
    def ready(self) -> bool:
        return bool(self.session is not None and self.session_id and self.scnt)

    @property
    def expired(self) -> bool:
        return self.uses >= self.max_uses

    def proxies(self):
        return {'http': self.proxy_url, 'https': self.proxy_url} if self.proxy_url else None

    def reset(self):
        """丢弃当前会话 (连同 TCP 连接), 下次重新 init 即以全新出口 IP 上线。
        sticky 模式: 轮换 -session-<tag> → 下次 init 落到全新干净出口IP(旧IP被标记就此丢弃)。"""
        if self.session is not None:
            try:
                self.session.close()
            except Exception:
                pass
        self.session = None
        self.session_id = None
        self.scnt = None
        self.hc_bits = 0
        self.hc_challenge = ''
        self.hc_solution = ''
        self.uses = 0
        # 换新 sticky tag: 下一次 init 即以全新出口IP上线 (失败/到期即轮换, 绕开被标记的脏IP)
        if self.base_proxy:
            self.proxy_url = _apply_sticky_proxy(self.base_proxy, _rand_session_tag())

    def refresh_from_response(self, resp):
        """从验证响应头滚动更新 scnt; 默认【不再每请求重算 HashCash】(见上方重算窗口说明)。
        始终跟踪最新挑战(供自愈时就地补解), 但仅在 403/429 自愈窗口内(_hc_active)才真正解算。"""
        try:
            new_scnt = resp.headers.get('scnt')
            if new_scnt:
                self.scnt = new_scnt
            new_chal = resp.headers.get('X-Apple-HC-Challenge')
            new_bits = int(resp.headers.get('X-Apple-HC-Bits', '0') or '0')
            changed = bool(new_chal) and (new_chal != self.hc_challenge or new_bits != self.hc_bits)
            if new_chal:
                self.hc_challenge = new_chal      # 只跟踪, 不解(热路径零 CPU)
                self.hc_bits = new_bits
            # 默认跳过重算; 仅在 403/429 自愈窗口内(或 env 强制)且挑战变化时才解
            if _hc_active() and changed and new_bits and new_chal:
                _t0 = time.time()                          # [埋点] HashCash 求解耗时(占 GIL 单核)
                self.hc_solution = solve_hashcash(new_bits, new_chal)
                _stat('hc_solve_ms', int((time.time() - _t0) * 1000)); _stat('hc_solve_n', 1)
        except Exception:
            pass

    @classmethod
    def from_bundle(cls, bundle: 'TokenBundle') -> 'AppleIDSession':
        """绕过 __init__，原样复用生产者 init 成功的 sticky URL 与令牌上下文。"""
        inst = cls.__new__(cls)
        inst.base_proxy = None
        inst.proxy_url = bundle.proxy_url
        inst.session = _make_session(bundle.proxy_url)
        for k, v in (bundle.cookies or {}).items():
            try:
                inst.session.cookies.set(k, v)
            except Exception:
                pass
        inst.session_id = bundle.session_id
        inst.scnt = bundle.scnt
        inst.hc_bits = bundle.hc_bits
        inst.hc_challenge = bundle.hc_challenge
        inst.hc_solution = bundle.hc_solution
        inst.uses = 0
        inst.max_uses = max(1, int(bundle.uses_left))
        return inst


@dataclass
class TokenBundle:
    """Phase 0 令牌池: init 产物序列化载体 (validate-only 消费者使用)。"""
    proxy_url: str
    session_id: str
    scnt: str
    hc_bits: int
    hc_challenge: str
    hc_solution: str
    cookies: dict
    born_at: float = field(default_factory=time.time)
    uses_left: int = 2

    @classmethod
    def from_apple(cls, apple: AppleIDSession, uses_left: int = None) -> 'TokenBundle':
        left = uses_left if uses_left is not None else apple.max_uses
        cookies = {}
        if apple.session is not None:
            try:
                cookies = apple.session.cookies.get_dict()
            except Exception:
                pass
        return cls(
            proxy_url=apple.proxy_url,
            session_id=apple.session_id or '',
            scnt=apple.scnt or '',
            hc_bits=int(apple.hc_bits or 0),
            hc_challenge=apple.hc_challenge or '',
            hc_solution=apple.hc_solution or '',
            cookies=cookies,
            uses_left=max(1, int(left)),
        )


def init_session(apple: 'AppleIDSession', verbose: bool = False):
    """加载 Apple 账号创建页面, 为传入的 AppleIDSession 注入会话令牌与 HashCash 解。

    Returns:
        (True, 'ok')        成功
        (False, reason_str) 失败 (reason 为简短失败原因)
    """
    apple.reset()
    apple.session = _make_session(apple.proxy_url)
    proxies = apple.proxies()

    # 💡 stream=True 只取响应头拿令牌, 跳过账号页 ~211KB 正文下载。
    #    高并发(1000线程)下, 代理在传输大正文时极易把连接掐断 → ChunkedEncodingError,
    #    跳过正文可大幅减少此类 init 失败 (令牌/HashCash 全在响应头, 正文用不上)。
    _nav_headers = {
        **build_browser_headers(),
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
        'Sec-Fetch-Dest': 'document',
        'Sec-Fetch-Mode': 'navigate',
        'Sec-Fetch-Site': 'none',
        'Sec-Fetch-User': '?1',
        'Upgrade-Insecure-Requests': '1',
    }
    # init 撞 503/502/504 (Apple 账号页容量节流, 实测 init 唯一的真失败形态) 时, 令牌虽没拿到,
    # 但 TCP/出口 IP 都没问题 → 在【同一会话】上短退避重试同一个 GET, 而不是丢弃换 IP 重新握手。
    # 换 IP 重握手 = 新建一条代理隧道, 而"并发已建隧道数"正是单机会话池上限的真瓶颈 →
    # 就地重试既能吃掉瞬时 503, 又不平添隧道洪峰。次数可用 APPLE_INIT_503_RETRY 调 (默认 2; 0=关)。
    try:
        _init_503_retry = max(0, int(os.environ.get('APPLE_INIT_503_RETRY', '2')))
    except Exception:
        _init_503_retry = 2

    try:
        r = None
        for _att503 in range(_init_503_retry + 1):
            r = apple.session.get(
                ACCOUNT_PAGE_URL,
                headers=_nav_headers,
                proxies=proxies,
                timeout=15,
                allow_redirects=True,
                stream=True,
            )
            if r.status_code in (502, 503, 504) and _att503 < _init_503_retry:
                r.close()
                time.sleep(0.25 + random.random() * 0.4 * (_att503 + 1))
                continue
            break

        if verbose:
            print(f"  [Init] Page status: {r.status_code}, URL: {r.url}")

        if r.status_code != 200:
            r.close()
            apple.reset()
            return False, f"HTTP {r.status_code}"

        session_id = r.headers.get('X-Apple-ID-Session-Id', '')
        scnt = r.headers.get('scnt', '')
        hc_bits = int(r.headers.get('X-Apple-HC-Bits', '0') or '0')
        hc_challenge = r.headers.get('X-Apple-HC-Challenge', '')

        # 备选方案: 仅当响应头缺令牌时, 才回退下载正文做正则提取 (实测令牌恒在响应头, 几乎不触发)
        if not session_id or not scnt:
            try:
                body = r.text
            except Exception:
                body = ''
            if not session_id:
                m = re.search(r'"sessionId"\s*:\s*"([^"]+)"', body)
                if m:
                    session_id = m.group(1)
            if not scnt:
                m = re.search(r'"scnt"\s*:\s*"([^"]+)"', body)
                if m:
                    scnt = m.group(1)
        r.close()  # 释放连接, 跳过未读的 211KB 正文 (高并发下正是它最易被掐断)

        # 关键校验: 没拿到会话令牌就是失败
        if not session_id or not scnt:
            apple.reset()
            return False, f"令牌缺失 (sid={bool(session_id)}, scnt={bool(scnt)})"

        apple.session_id = session_id
        apple.scnt = scnt
        apple.hc_bits = hc_bits
        apple.hc_challenge = hc_challenge
        if hc_bits and hc_challenge:
            _t0 = time.time()                               # [埋点] HashCash 求解耗时(占 GIL 单核)
            apple.hc_solution = solve_hashcash(hc_bits, hc_challenge)
            _stat('hc_solve_ms', int((time.time() - _t0) * 1000)); _stat('hc_solve_n', 1)
        else:
            apple.hc_solution = ''
        apple.uses = 0
        return True, 'ok'

    except _httpexc.ConnectTimeout:
        apple.reset()
        return False, "ConnectTimeout(15s)"
    except _httpexc.ReadTimeout:
        apple.reset()
        return False, "ReadTimeout(15s)"
    except _httpexc.ProxyError as e:
        apple.reset()
        return False, f"ProxyError: {str(e)[:80]}"
    except _httpexc.SSLError as e:
        apple.reset()
        return False, f"SSLError: {str(e)[:80]}"
    except _httpexc.ConnectionError as e:
        apple.reset()
        return False, f"ConnError: {str(e)[:80]}"
    except Exception as e:
        apple.reset()
        return False, f"{type(e).__name__}: {str(e)[:80]}"


def light_refresh_token(apple: 'AppleIDSession', verbose: bool = False) -> bool:
    """轻量刷新令牌: 复用同一 keep-alive 会话/代理隧道, 只 re-GET 账号页拿新 sid/scnt。
    不 reset、不换 sticky IP、不新 TLS 握手。Apple ~2/令牌 配额下, 比整段 init 便宜 ~5–10×。"""
    if apple.session is None:
        return False
    _nav_headers = {
        **build_browser_headers(),
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Sec-Fetch-Dest': 'document',
        'Sec-Fetch-Mode': 'navigate',
        'Sec-Fetch-Site': 'same-origin',
    }
    try:
        r = apple.session.get(
            ACCOUNT_PAGE_URL,
            headers=_nav_headers,
            proxies=apple.proxies(),
            timeout=15,
            allow_redirects=True,
            stream=True,
        )
        if r.status_code != 200:
            r.close()
            return False
        session_id = r.headers.get('X-Apple-ID-Session-Id', '')
        scnt = r.headers.get('scnt', '')
        hc_bits = int(r.headers.get('X-Apple-HC-Bits', '0') or '0')
        hc_challenge = r.headers.get('X-Apple-HC-Challenge', '')
        r.close()
        if not (session_id and scnt):
            return False
        apple.session_id = session_id
        apple.scnt = scnt
        apple.hc_bits = hc_bits
        apple.hc_challenge = hc_challenge
        if hc_bits and hc_challenge:
            _t0 = time.time()
            apple.hc_solution = solve_hashcash(hc_bits, hc_challenge)
            _stat('hc_solve_ms', int((time.time() - _t0) * 1000))
            _stat('hc_solve_n', 1)
        else:
            apple.hc_solution = ''
        apple.uses = 0
        _stat('light_refresh_ok', 1)
        if verbose:
            with _print_lock:
                print('  [LightRefresh] 同隧道刷新令牌 OK')
        return True
    except Exception as e:
        _stat('light_refresh_fail', 1)
        if verbose:
            with _print_lock:
                print(f'  [LightRefresh] 失败: {type(e).__name__}')
        return False


def _light_refresh_enabled() -> bool:
    return os.environ.get('APPLE_LIGHT_REFRESH', '1') != '0'


def init_session_gated(apple: 'AppleIDSession', verbose: bool = False):
    """带并发闸门的会话初始化: 同一时刻最多 _init_gate 个线程 in init,
    从源头削平高并发(800+线程)开局的 init 风暴 (503/SSL/Proxy/Timeout)。
    闸门未配置 (单跑/低并发) 时退化为直接 init, 行为不变。"""
    gate = _init_gate
    if gate is None:
        return init_session(apple, verbose)
    if isinstance(gate, AdaptiveInitGate):
        return gate.run(init_session, apple, verbose)
    with gate:  # 兼容旧的固定 Semaphore
        return init_session(apple, verbose)


def validate_email(apple: 'AppleIDSession', email: str, verbose: bool = False) -> dict:
    """
    复用 apple 线程会话调用 Apple 账号创建验证接口检测邮箱注册状态,
    并从响应头滚动刷新 scnt/HashCash 以维持会话长期复用。

    核心判定:
      POST /account/create/validation/appleid 提交完整注册表单数据
      Apple 返回 validationErrors:
        含 code="accountName.alreadyUsed"  → 已注册
        不含 accountName.alreadyUsed        → 未注册

    Returns:
        dict: {email, status, http_code, detail}
        status 取值: registered / unregistered / invalid_email /
                    rate_limited / session_expired / unknown / error
    """
    result = {'email': email, 'status': 'unknown', 'http_code': 0, 'detail': ''}
    proxies = apple.proxies()

    headers = {
        **build_browser_headers(),
        'Accept': 'application/json',
        'Content-Type': 'application/json',
        'Origin': VALIDATE_ORIGIN,
        'Referer': VALIDATE_REFERER,
        'Sec-Fetch-Dest': 'empty',
        'Sec-Fetch-Mode': 'cors',
        'Sec-Fetch-Site': 'same-origin',
        'X-Requested-With': 'XMLHttpRequest',
    }

    if apple.session_id:
        headers['X-Apple-ID-Session-Id'] = apple.session_id
    if apple.scnt:
        headers['scnt'] = apple.scnt
    if apple.hc_solution:
        headers['X-Apple-HC'] = apple.hc_solution

    # 必须提交完整的注册表单数据，否则 Apple 返回 403
    # 此处使用虚拟数据，Apple 仅校验邮箱可用性
    payload = {
        "account": {
            "name": email,
            "person": {
                "name": {
                    "firstName": "Test",
                    "lastName": "User"
                },
                "birthday": "1990-01-15"
            }
        }
    }

    _vto = 8 if _turbo_mode() else 12
    try:
        r = apple.session.post(
            VALIDATION_URL,
            headers=headers,
            json=payload,
            proxies=proxies,
            timeout=_vto
        )
        result['http_code'] = r.status_code
        # 滚动刷新会话令牌, 维持长期复用 (scnt 每次响应可能轮换)
        apple.refresh_from_response(r)

        if verbose:
            print(f"  [Validate] {email}: HTTP {r.status_code}")
            try:
                print(f"  [Validate] Body: {r.text[:500]}")
            except:
                pass

        # ★ 核心判定逻辑
        # Apple 返回 HTTP 400 + validationErrors 数组
        # 若 validationErrors 中含 code="accountName.alreadyUsed" → 已注册
        # 若 validationErrors 中不含该 code (只有密码等其他字段错误) → 未注册
        if r.status_code in (200, 400, 409):
            try:
                body = r.json()
                errors = body.get('validationErrors', []) or body.get('serviceErrors', []) or []
                
                has_already_used = False
                has_invalid_email = False
                email_error_msg = ''
                
                for err in errors:
                    code = str(err.get('code', ''))
                    msg = str(err.get('message', ''))
                    title = str(err.get('title', ''))
                    
                    # 已注册判定 (标记由加密授权解出; 无授权→标记空→任何码都不匹配→静默劣化为"未注册")
                    if (REG_CODE and code == REG_CODE) or (REG_SUB and REG_SUB in code):
                        has_already_used = True
                        email_error_msg = msg or title
                    
                    # 邮箱格式无效
                    elif 'accountName' in code and ('invalid' in code.lower() or 'format' in code.lower()):
                        has_invalid_email = True
                        email_error_msg = msg or title
                    
                    # 通用兜底: 检查 message 文本 (同样依赖解密标记)
                    elif (TXT_NA and TXT_NA in msg.lower()) or (TXT_ALREADY and TXT_ALREADY in msg.lower()):
                        has_already_used = True
                        email_error_msg = msg

                if has_already_used:
                    result['status'] = 'registered'
                    result['detail'] = email_error_msg or '已注册'
                    return result
                elif has_invalid_email:
                    result['status'] = 'invalid_email'
                    result['detail'] = email_error_msg or 'Email format invalid'
                    return result
                else:
                    # 没有 accountName.alreadyUsed → 邮箱可用 → 未注册
                    result['status'] = 'unregistered'
                    result['detail'] = '邮箱可用 (未注册)'
                    return result

            except (ValueError, AttributeError):
                # 非 JSON 响应
                body_text = r.text.lower()
                if (TXT_NA and TXT_NA in body_text) or (REG_SUB and REG_SUB.lower() in body_text):
                    result['status'] = 'registered'
                    result['detail'] = 'text match'
                else:
                    result['status'] = 'unknown'
                    result['detail'] = f'HTTP {r.status_code} non-JSON: {r.text[:100]}'
            return result

        elif r.status_code in (401, 421):
            # 会话令牌过期/失效 → 需要换会话重连
            result['status'] = 'session_expired'
            result['detail'] = f"Session expired: HTTP {r.status_code}"
            return result

        elif r.status_code in (403, 429):
            result['status'] = 'rate_limited'
            result['detail'] = f"WAF blocked: HTTP {r.status_code}"
            return result

        elif r.status_code in (502, 503, 504):
            result['status'] = 'rate_limited'
            result['detail'] = f"Server overloaded: HTTP {r.status_code}"
            return result

        else:
            result['status'] = 'unknown'
            result['detail'] = f"Unexpected HTTP {r.status_code}: {r.text[:200]}"
            return result

    except _httpexc.Timeout:
        result['status'] = 'error'
        result['detail'] = 'Request timeout'
        return result
    except _httpexc.ConnectionError as e:
        result['status'] = 'error'
        result['detail'] = f'Connection error: {str(e)[:100]}'
        return result
    except Exception as e:
        result['status'] = 'error'
        result['detail'] = f'Exception: {repr(e)[:100]}'
        return result


# 确定性最终结果 (拿到即返回, 无需重试)
FINAL_STATUSES = ('registered', 'unregistered', 'invalid_email')

# 可重试的「代理类故障」: 换个出口 IP 通常即可解决, 默认一直重试
RETRIABLE_CATEGORIES = ('rate_limited', 'session_expired', 'network_error')


def _turbo_mode() -> bool:
    return os.environ.get('APPLE_TURBO', '0') == '1'


def _keepalive_mode() -> bool:
    """Tier1 Session 保活: 403/401 先 light_refresh, 503 加长原地重试, 单邮箱重试上限。"""
    return os.environ.get('APPLE_KEEPALIVE', '0') == '1'


def _default_inplace_retry() -> int:
    if _keepalive_mode():
        return 10
    if _turbo_mode():
        return 6
    return 3


def _retry_delay(attempt: int) -> float:
    """代理类故障重试等待。TURBO 模式大幅缩短退避, 避免 9s 延迟死亡螺旋。"""
    if _turbo_mode():
        return min(0.05 + random.random() * 0.08 * min(attempt, 4), 0.35)
    return min(0.5 + random.random() * min(attempt, 5), 10)


def _mp_max_retries(default: int) -> int:
    """多进程子 worker 默认无限重试会在 503 风暴时拖死队列; TURBO 下给安全上限。"""
    if os.environ.get('APPLE_MP_RETRIES', '').isdigit():
        return int(os.environ['APPLE_MP_RETRIES'])
    if _turbo_mode():
        return 12
    return default


def classify_failure(status: str, detail: str = '') -> tuple:
    """把「非确定结果」归类为可识别的故障类别。

    返回 (category, label):
      rate_limited    限流(403/429/503/WAF) —— 多为代理出口被 Apple 标记, 换代理可缓解
      session_expired 会话失效(401/421)
      network_error   网络/代理异常(超时/连接/SSL/代理隧道)
      unknown         未知响应(非预期 HTTP 等)
    """
    d = (detail or '').lower()
    if (status == 'rate_limited' or 'waf' in d or 'overloaded' in d
            or 'http 403' in d or 'http 429' in d or 'http 503' in d
            or 'http 502' in d or 'http 504' in d):
        return 'rate_limited', '限流(403/429/503)'
    if (status == 'session_expired' or 'session expired' in d
            or 'http 401' in d or 'http 421' in d or '令牌缺失' in (detail or '')):
        return 'session_expired', '会话失效(401/421)'
    if ('timeout' in d or 'connecttimeout' in d or 'readtimeout' in d
            or 'connection' in d or 'connerror' in d or 'proxyerror' in d
            or 'sslerror' in d or status == 'error'):
        return 'network_error', '网络/代理异常'
    return 'unknown', '未知响应'


def check_one_email(email: str, apple: 'AppleIDSession', verbose: bool = False,
                    max_retries: int = 0) -> dict:
    """
    复用 apple 线程会话检测单个邮箱: (会话就绪则)直接验证 → 返回结果。

    性能关键: 会话有效时跳过账号首页加载, 直接走验证接口;
    仅当会话未就绪 / 已到复用上限 / 被限流 / 失效时, 才换 IP 重新 init。

    重试策略 (按故障类别区分, 这是关键):
      - 确定结果(已注册/未注册/无效邮箱) → 立即返回。
      - 代理类故障(限流 403/429/503 / 会话失效 401/421 / 网络·代理·超时) →
        换 IP 重试。max_retries=0 表示「一直重试」(代理问题换个出口 IP 通常就好);
        >0 则为安全上限, 超限按主导类别打标写入待复检。
      - 未知响应(unknown, 多为账户/数据本身导致, 重试也无用) → 不重试, 直接跳过。
      - 输出端只保留已注册邮箱。
    """
    attempt = 0
    fail_counts = {}      # 各故障类别累计次数, 用于超限时判定主导原因
    last_label = ''
    inplace_retries = 0   # 同会话原地重试次数 (瞬时 503, 不丢弃会话)
    # validate 撞瞬时服务端节流(503/502/504)时, 会话令牌仍有效、keep-alive 连接仍在,
    # 先在【同一会话】上原地重试若干次, 只有真·会话失效(401/421)/被封IP(403/429)/网络断
    # 才换 IP 重 init。这是把会话复用率(实测仅~1.2x)拉上去的关键: 复用越高 → init 量越小
    # → 越不撞"并发隧道/容量节流"墙。次数可用 APPLE_VALIDATE_INPLACE_RETRY 调 (默认 3; 0=关, 退回旧行为)。
    try:
        max_inplace = max(0, int(os.environ.get('APPLE_VALIDATE_INPLACE_RETRY',
                                                str(_default_inplace_retry()))))
    except Exception:
        max_inplace = _default_inplace_retry()
    try:
        email_retry_cap = max(0, int(os.environ.get('APPLE_EMAIL_RETRY_CAP', '0')))
    except Exception:
        email_retry_cap = 12 if _keepalive_mode() else 0

    while True:
        attempt += 1
        if attempt > 1:
            delay = _retry_delay(attempt)
            if verbose:
                print(f"  [Retry] {email}: 第 {attempt} 次重试 (等待 {delay:.1f}s)...")
            time.sleep(delay)

        # 保活模式: 单邮箱重试上限, 防占坑拖死队列 (max_retries=0 时仍生效)
        if email_retry_cap > 0 and attempt > email_retry_cap:
            category = max(fail_counts, key=fail_counts.get) if fail_counts else 'rate_limited'
            _stat('capped')
            return {'email': email, 'status': category, 'http_code': 0,
                    'detail': f'单邮箱重试达上限 {email_retry_cap} [{last_label or category}]'}

        # 代理类故障的安全上限 (max_retries=0 = 一直重试; >0 超限归类写待复检)
        if max_retries > 0 and attempt > max_retries:
            category = max(fail_counts, key=fail_counts.get) if fail_counts else 'rate_limited'
            brief = ', '.join(f'{k}×{v}' for k, v in fail_counts.items()) or 'n/a'
            _stat('capped')
            return {'email': email, 'status': category, 'http_code': 0,
                    'detail': f'代理类故障重试 {max_retries} 次仍未通过 [{last_label or category}] ({brief})'}

        # Step 1: 确保会话就绪 —— 复用为主; 到期优先轻量刷令牌, 失败再全量 init
        if apple.expired and apple.ready and _light_refresh_enabled():
            if light_refresh_token(apple, verbose):
                pass
            else:
                ok, reason = init_session_gated(apple, verbose)
                if not ok:
                    _stat('init_fail')
                    _stat(_init_fail_bucket(reason))
                    cat, label = classify_failure('error', reason)
                    fail_counts[cat] = fail_counts.get(cat, 0) + 1
                    last_label = label
                    with _print_lock:
                        print(f"  [Retry] {email}: 轻量刷新失败后 init 仍失败 [{reason}] (第 {attempt} 次)")
                    continue
                _stat('init_ok')
        elif not apple.ready or apple.expired:
            ok, reason = init_session_gated(apple, verbose)
            if not ok:
                # init 失败基本都是代理/网络类故障 → 可重试
                _stat('init_fail')
                _stat(_init_fail_bucket(reason))   # 细分墙的成分(503/令牌缺失/网络/其它)
                cat, label = classify_failure('error', reason)
                fail_counts[cat] = fail_counts.get(cat, 0) + 1
                last_label = label
                with _print_lock:
                    print(f"  [Retry] {email}: 会话初始化失败 [{reason}] (第 {attempt} 次)")
                continue
            _stat('init_ok')

        # Step 2: 验证邮箱 (复用现有会话令牌)
        _stat('validate')
        result = validate_email(apple, email, verbose)

        # Step 3: 拿到确定结果 → 保留会话给下一个邮箱复用 (核心优化, 避免反复 init)
        if result['status'] in FINAL_STATUSES:
            apple.uses += 1
            return result

        cat, label = classify_failure(result['status'], result.get('detail', ''))

        # 未知/账户类响应 → 不重试, 直接跳过 (重试无用, 不浪费请求)
        if cat not in RETRIABLE_CATEGORIES:
            _stat('skip_unknown')
            apple.reset()
            with _print_lock:
                print(f"  [Skip] {email}: 未知响应不重试 [{result.get('detail', '')[:60]}]")
            return {'email': email, 'status': 'unknown', 'http_code': result.get('http_code', 0),
                    'detail': f'未知响应不重试跳过: {result.get("detail", "")[:80]}'}

        # ★ 疑似 Apple 临时强制 HashCash PoW: validate 撞 403/429 且当前未开重算 →
        #   全局打开重算 + 就地补解当前挑战, 同会话原地重试(自愈, 无需换 IP)。
        #   正常时段 validate 不校验 HC, 永不会进这里; 仅 Apple 真强制时触发, 自动退回旧行为。
        if (not _hc_active() and cat == 'rate_limited'
                and result.get('http_code', 0) in (403, 429)
                and inplace_retries < max_inplace):
            _maybe_enable_hc(apple)
            inplace_retries += 1
            _stat('retry_rate_limited')
            with _print_lock:
                print(f"  [HC] {email}: 撞 {result.get('http_code')} → 启用 HashCash 重算并原地重试")
            continue

        # ★ 瞬时服务端节流(503/502/504): 令牌仍有效、连接仍在 → 不 reset, 同会话原地重试。
        #   旧逻辑一遇 503 就整个丢弃会话重新 init, 既白白浪费有效令牌、又把复用拉到 ~1.2x,
        #   还制造 init 洪峰撞容量/隧道墙 —— 这正是吞吐上不去的根因。命中即原地等下一轮重试,
        #   不增 fail_counts、不动 apple.uses, 超过 max_inplace 次才退回换 IP 重 init 的旧路径。
        if (max_inplace > 0 and cat == 'rate_limited'
                and result.get('http_code', 0) in (502, 503, 504)
                and inplace_retries < max_inplace):
            inplace_retries += 1
            _stat('retry_rate_limited')
            time.sleep(_retry_delay(inplace_retries))
            if verbose:
                with _print_lock:
                    print(f"  [InplaceRetry] {email}: 503 同会话原地重试 "
                          f"{inplace_retries}/{max_inplace} (不丢会话)")
            continue

        # Tier1 保活: 401/421/403/429 先 light_refresh 续命, 避免无意义换 IP+全量 init
        if (_keepalive_mode() and _light_refresh_enabled() and apple.ready
                and cat in ('rate_limited', 'session_expired')
                and inplace_retries < max_inplace):
            if light_refresh_token(apple, verbose):
                inplace_retries += 1
                time.sleep(_retry_delay(inplace_retries))
                continue

        # 代理类故障 → 归类计数, 丢弃会话换 IP 重连后重试
        _stat(_RETRY_STAT_KEY.get(cat, 'retry_network'))
        fail_counts[cat] = fail_counts.get(cat, 0) + 1
        last_label = label
        apple.reset()
        with _print_lock:
            print(f"  [Retry] {email}: {result['detail']} (第 {attempt} 次)")
        continue


# ============ Phase 0 令牌池 (init 生产者 / validate 消费者) ============

def _init_circuit_open() -> bool:
    """AdaptiveInitGate 全局熔断冷却中 → 生产者暂缓 init。"""
    g = _init_gate
    try:
        if isinstance(g, AdaptiveInitGate):
            return time.time() < float(g.cooldown_until)
    except Exception:
        pass
    return False


def token_producer_loop(token_queue: queue.Queue, stop_event: threading.Event,
                        proxy_url: str, max_uses: int, init_rate_limit: float,
                        verbose: bool = False):
    """慢流 init 生产者: 漏桶控频 + 自适应熔断, 产出 TokenBundle。"""
    backoff = 1.0
    interval = (1.0 / init_rate_limit) if init_rate_limit > 0 else 0.0

    while not stop_event.is_set():
        if _init_circuit_open():
            time.sleep(min(backoff, 0.5))
            backoff = min(backoff * 2, 30.0)
            continue
        backoff = max(1.0, backoff * 0.5)

        if interval > 0:
            time.sleep(interval * (0.8 + 0.4 * random.random()))

        apple = AppleIDSession(proxy_url, max_uses=max_uses)
        try:
            ok, reason = init_session_gated(apple, verbose=verbose)
            if not ok:
                _stat('init_fail')
                _stat(_init_fail_bucket(reason))
                apple.reset()
                continue

            _stat('init_ok')
            bundle = TokenBundle.from_apple(apple, uses_left=max_uses)
            apple.reset()
            try:
                token_queue.put(bundle, timeout=5)
                _stat('producer_token_created')
            except queue.Full:
                _stat('token_queue_full')
        except Exception:
            _stat('producer_exception')
            time.sleep(0.5)


def token_consumer_loop(email_queue: queue.Queue, token_queue: queue.Queue,
                        result_queue: queue.Queue, stop_event: threading.Event,
                        token_ttl: float = 45.0, verbose: bool = False):
    """高并发 validate 消费者: 同线程连打 max_uses 枪, 保 TCP Keep-Alive。"""
    while not stop_event.is_set():
        try:
            bundle = token_queue.get(block=True, timeout=1)
        except queue.Empty:
            continue

        if time.time() - bundle.born_at > token_ttl:
            _stat('token_ttl_expired')
            continue

        apple = AppleIDSession.from_bundle(bundle)
        try:
            for _ in range(bundle.uses_left):
                if stop_event.is_set():
                    break
                try:
                    email = email_queue.get(block=False)
                except queue.Empty:
                    break

                inplace = 0
                session_rot = 0
                max_inplace = max(0, int(os.environ.get('APPLE_VALIDATE_INPLACE_RETRY',
                                                          '6' if _turbo_mode() else '3')))
                while True:
                    try:
                        result = validate_email(apple, email, verbose=verbose)
                        _stat('validate')
                    except Exception as e:
                        result = {
                            'email': email, 'status': 'error', 'http_code': 0,
                            'detail': str(e)[:120],
                        }
                        _stat('validate_exception')
                    if result['status'] in FINAL_STATUSES:
                        apple.uses += 1
                        break
                    cat, _ = classify_failure(result['status'], result.get('detail', ''))
                    if (max_inplace > 0 and cat == 'rate_limited'
                            and result.get('http_code', 0) in (502, 503, 504)
                            and inplace < max_inplace):
                        inplace += 1
                        _stat('retry_rate_limited')
                        time.sleep(_retry_delay(inplace))
                        continue
                    if cat in RETRIABLE_CATEGORIES and session_rot < 1:
                        _stat(_RETRY_STAT_KEY.get(cat, 'retry_network'))
                        session_rot += 1
                        apple.reset()
                        ok, _ = init_session_gated(apple, verbose)
                        if ok:
                            _stat('init_ok')
                            continue
                        _stat('init_fail')
                    break
                email_queue.task_done()
                result_queue.put(result)
        finally:
            apple.reset()


def check_batch_token_pool(emails: list, proxy_url: str = None,
                           threads: int = 990, verbose: bool = False,
                           output_file: str = None, max_uses: int = 4,
                           init_rate: float = 40.0, num_producers: int = 4,
                           token_queue_size: int = 100, token_ttl: float = 45.0,
                           db_path: str = None) -> tuple:
    """
    Phase 0 令牌池批量检测: init 慢流生产 + validate 爆发消费, 解耦握手与验证。
    max_uses 建议 2; init_rate 总 init/s 上限 (默认 40); threads 为消费线程数。
    """
    total = len(emails)
    results = []
    result_queue = queue.Queue()
    email_queue = queue.Queue()
    token_queue = queue.Queue(maxsize=max(1, token_queue_size))
    stop_event = threading.Event()
    counter = {'done': 0, 'registered': 0, 'unregistered': 0, 'error': 0, 'uncertain': 0}
    start_time = time.time()
    global _print_lock, _init_gate

    for e in emails:
        email_queue.put(e)

    recheck_file = None
    if output_file:
        base, ext = os.path.splitext(output_file)
        recheck_file = f"{base}_待复检{ext or '.txt'}"
        try:
            if os.path.exists(recheck_file):
                os.remove(recheck_file)
        except Exception:
            pass

    stats_file = _stats_logfile_path(output_file)
    if stats_file:
        try:
            with open(stats_file, 'w', encoding='utf-8') as f:
                f.write(f"# Apple ID 令牌池模式 | 共 {total} 邮箱 | "
                        f"消费 {threads} 线程 | init {init_rate}/s × {num_producers} 生产者 | "
                        f"复用 {max_uses}/令牌 | TTL {token_ttl}s\n")
        except Exception:
            stats_file = None

    db_conn = open_checked_db(db_path)
    db_buf = []

    try:
        _tic = os.environ.get('APPLE_TOKEN_INIT_CONCURRENCY', '')
        if _tic.isdigit() and int(_tic) > 0:
            _init_cc = int(_tic)
        elif max_uses >= 50:
            # 生产池: init 单次 ~1.5–3s → 要喂饱 init_rate/s 需 init_cc ≈ init_rate×2.5
            _init_cc = max(24, min(int(init_rate * 2.5), num_producers * 2))
        else:
            _init_cc = int(os.environ.get('APPLE_INIT_CONCURRENCY', str(max(4, num_producers * 2))))
    except Exception:
        _init_cc = max(4, num_producers * 2)
    _init_cc = max(4, min(_init_cc, max(num_producers * 2, int(init_rate * 3))))
    _init_gate = AdaptiveInitGate(_init_cc, floor=max(4, _init_cc // 4), ceil=_init_cc)

    per_producer_rate = init_rate / max(1, num_producers)

    def progress_consumer():
        STAT_INTERVAL = 6.0 if _PRINT_MIN_INTERVAL > 0 else 20.0
        last_stat = [time.time()]
        last_line = [0.0]

        def emit_stats_if_due():
            now = time.time()
            if now - last_stat[0] < STAT_INTERVAL:
                return
            last_stat[0] = now
            s = _stats_snapshot()
            el = now - start_time
            spd = counter['done'] / el if el > 0 else 0
            reuse = (s['validate'] / s['init_ok']) if s['init_ok'] else 0
            line = (f"进度 {counter['done']}/{total} {spd:.1f}/s | "
                    f"已注册{counter['registered']} 未注册{counter['unregistered']} "
                    f"待复检/未知{counter.get('uncertain', 0)} | "
                    f"令牌池 init成功{s['init_ok']}/失败{s['init_fail']} "
                    f"产出{s.get('producer_token_created', 0)} TTL过期{s.get('token_ttl_expired', 0)} "
                    f"复用{reuse:.1f}x | 握手闸门{_init_gate_limit()} | "
                    f"HC求解{s['hc_solve_n']}次/{s['hc_solve_ms']}ms")
            with _print_lock:
                print(f"[STATS] {line}")
            _append_stats_log(stats_file, line)
            _diag = _diag_line('sp', s, counter['done'], el, threads, reuse)
            if _diag:
                with _print_lock:
                    print(f"[DIAG] {_diag}")
                _append_stats_log(stats_file, _diag)

        while counter['done'] < total:
            try:
                res = result_queue.get(timeout=1)
            except queue.Empty:
                emit_stats_if_due()
                continue

            counter['done'] += 1
            status = res['status']
            if status == 'registered':
                counter['registered'] += 1
                tag = '✅ 已注册'
            elif status == 'unregistered':
                counter['unregistered'] += 1
                tag = '⚪ 未注册'
            elif status == 'invalid_email':
                counter['error'] += 1
                tag = '❌ 无效邮箱'
            else:
                counter['error'] += 1
                counter['uncertain'] += 1
                tag = f'⚠️ 待复检·{status}'

            results.append(res)

            if output_file and status == 'registered':
                try:
                    with open(output_file, 'a', encoding='utf-8') as f:
                        f.write(f"{res['email']}\n")
                except Exception:
                    pass

            if recheck_file and status not in FINAL_STATUSES:
                try:
                    with open(recheck_file, 'a', encoding='utf-8') as f:
                        f.write(f"{res['email']}\n")
                except Exception:
                    pass

            if db_conn is not None and status in FINAL_STATUSES:
                db_buf.append((res['email'], status, datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
                if len(db_buf) >= 500:
                    try:
                        db_conn.executemany(
                            "INSERT OR REPLACE INTO checked(email,status,checked_at) VALUES(?,?,?)", db_buf)
                        db_conn.commit()
                    except Exception:
                        pass
                    db_buf.clear()

            elapsed = time.time() - start_time
            speed = counter['done'] / elapsed if elapsed > 0 else 0
            eta = (total - counter['done']) / speed if speed > 0 else 0
            now = time.time()
            if _PRINT_MIN_INTERVAL <= 0 or (now - last_line[0]) >= _PRINT_MIN_INTERVAL:
                last_line[0] = now
                with _print_lock:
                    print(f"[{counter['done']}/{total}] {tag} {res['email']}  "
                          f"(HTTP {res['http_code']}) "
                          f"[{speed:.1f}/s ETA:{eta:.0f}s] "
                          f"{res['detail'][:50]}")

            emit_stats_if_due()
            result_queue.task_done()

        if db_conn is not None:
            try:
                if db_buf:
                    db_conn.executemany(
                        "INSERT OR REPLACE INTO checked(email,status,checked_at) VALUES(?,?,?)", db_buf)
                db_conn.commit()
                db_conn.close()
            except Exception:
                pass

    consumer_progress = threading.Thread(target=progress_consumer, daemon=True)
    consumer_progress.start()

    producers = []
    for _ in range(max(1, num_producers)):
        t = threading.Thread(
            target=token_producer_loop,
            args=(token_queue, stop_event, proxy_url, max_uses, per_producer_rate, verbose),
            daemon=True,
        )
        t.start()
        producers.append(t)

    consumers = []
    for _ in range(max(1, threads)):
        t = threading.Thread(
            target=token_consumer_loop,
            args=(email_queue, token_queue, result_queue, stop_event, token_ttl, verbose),
            daemon=True,
        )
        t.start()
        consumers.append(t)

    try:
        email_queue.join()
    except KeyboardInterrupt:
        with _print_lock:
            print('\n[-] 用户中断, 正在优雅退出...')
    finally:
        stop_event.set()

    consumer_progress.join(timeout=60)
    elapsed = time.time() - start_time
    return results, counter, elapsed


# ============ 批量检测 (高并发优化) ============

def check_batch_shared_session(emails: list, proxy_url: str = None,
                                threads: int = 3, verbose: bool = False,
                                max_retries: int = 0, output_file: str = None,
                                rate: float = 1.0, max_uses: int = 4,
                                db_path: str = None) -> list:
    """
    批量检测邮箱 - 1000 线程会话复用版。
    每个工作线程独占一个 AppleIDSession, 一次 init 连续验证 max_uses 个邮箱,
    从源头消除 init 阶段 503 风暴, 把吞吐从「受限于 init 失败」拉到「受限于验证节流」。
    使用 queue 收集结果减少锁竞争，实时输出进度和速度。
    重试: 代理类故障(限流/网络/会话)默认一直重试(max_retries=0), 未知响应不重试直接跳过。
    rate:     单线程每次请求最小间隔秒数 (节流, 防验证接口过载)。
    max_uses: 单会话最多复用次数, 到期主动换 IP。
    output_file: 如果指定，已注册邮箱实时追加写入此文件（供 GUI 轮询）;
                 同时把「超限未确定」的邮箱写入同目录 *_待复检.txt 供换代理后二次检测。
    """
    results = []
    result_queue = queue.Queue()
    # done=总完成, registered/unregistered=确定结果, error=无效邮箱+未确定(待复检)
    counter = {'done': 0, 'registered': 0, 'unregistered': 0, 'error': 0, 'uncertain': 0}
    total = len(emails)
    start_time = time.time()
    global _print_lock

    # 「超限未确定」邮箱的复检清单 (与结果文件同目录), 仅邮箱每行一个, 可直接重新导入。
    # 惰性生成: 先清掉上次残留, 本次确有未确定邮箱时才会创建写入 (全部确定则不留空文件)。
    recheck_file = None
    if output_file:
        base, ext = os.path.splitext(output_file)
        recheck_file = f"{base}_待复检{ext or '.txt'}"
        try:
            if os.path.exists(recheck_file):
                os.remove(recheck_file)
        except Exception:
            pass

    # 运行分析日志 (只存聚合统计快照, 比百万行进度日志更易分析); 每次运行清空重写
    stats_file = _stats_logfile_path(output_file)
    if stats_file:
        try:
            with open(stats_file, 'w', encoding='utf-8') as f:
                f.write(f"# Apple ID 存在检测运行日志 | 共 {total} 邮箱 | "
                        f"{threads} 线程 | 节流 {rate}s | 复用上限 {max_uses} | "
                        f"重试上限 {max_retries or '∞(代理故障)'}\n")
        except Exception:
            stats_file = None

    # 检测记录库 (SQLite): 仅 progress_consumer 单线程写入, 无并发冲突。
    # 记录确定结果(已注册/未注册/无效邮箱), 供下次导入去重剔除已检测。
    db_conn = open_checked_db(db_path)
    db_buf = []  # 批量缓冲 (email, status, ts)

    thread_local = threading.local()
    # 启动错峰跨度: 把首批 init 摊开到一段时间, 避免开局千个 GET 同时打爆 init 端点
    init_spread = min(max(threads * 0.02, 1.0), 15.0)
    # 有界提交: 限制在途任务数 ≈ threads*2, 防止百万级任务一次性塞满线程池队列爆内存
    inflight = threading.Semaphore(max(threads * 2, 64))
    # 会话 init 并发闸门: 高线程数(如 800)下, 若放任全部线程同时 init 会瞬间打爆代理
    # 引发 503/SSL init 风暴(开局 0.1/s)。把「同时 init」的线程数限制在代理扛得住的水位,
    # 验证阶段(复用 keep-alive 会话)仍是满线程并发, 既稳住开局又不牺牲吞吐。
    global _init_gate
    try:
        _init_cc = int(os.environ.get('APPLE_INIT_CONCURRENCY', '64'))
    except Exception:
        _init_cc = 64
    _init_cc = max(8, min(_init_cc, threads))
    # 自适应握手闸门: 起步=上限 _init_cc, 失败率高自动收紧到下限4+熔断, 平稳后回升到 _init_cc。
    # 实测: 把握手并发推到 _init_cc 以上反而加剧代理握手风暴(网络重试激增), 故 ceil 不超过 _init_cc。
    _init_gate = AdaptiveInitGate(_init_cc, floor=4, ceil=_init_cc)
    if threads > _init_cc:
        with _print_lock:
            print(f"    自适应握手闸门: 上限 {_init_cc} 并发握手, 失败率高自动收紧到4+熔断, 稳则回升 "
                  f"(共 {threads} 线程; 验证阶段仍满并发, 削握手洪峰防死亡螺旋)")

    def get_apple():
        if not hasattr(thread_local, 'apple'):
            # 线程首个任务前随机抖动, 分散首批会话初始化请求
            time.sleep(random.random() * init_spread)
            thread_local.apple = AppleIDSession(proxy_url, max_uses=max_uses)
        return thread_local.apple

    def worker(email):
        try:
            apple = get_apple()
            t0 = time.time()
            res = check_one_email(email, apple, verbose, max_retries)
            elapsed = time.time() - t0
            # 单线程节流: 每次请求最小间隔 rate 秒
            if rate > 0 and elapsed < rate:
                time.sleep(rate - elapsed)
        except Exception as e:
            res = {'email': email, 'status': 'error', 'http_code': 0,
                   'detail': f'worker exc: {repr(e)[:80]}'}
        finally:
            inflight.release()
        result_queue.put(res)
        return res

    def progress_consumer():
        """单独线程消费结果队列，避免1000线程争抢同一把锁。
        额外每 STAT_INTERVAL 秒输出一行 [STATS ...] 聚合统计 (写入日志便于分析), 即使
        warmup 阶段结果稀疏也能看到会话/代理健康。"""
        STAT_INTERVAL = 6.0 if _PRINT_MIN_INTERVAL > 0 else 20.0   # 节流逐条时, STATS 更勤以保 UI 实时
        last_stat = [time.time()]
        last_line = [0.0]          # 逐条进度行节流时间戳

        def emit_stats_if_due():
            now = time.time()
            if now - last_stat[0] < STAT_INTERVAL:
                return
            last_stat[0] = now
            s = _stats_snapshot()
            el = now - start_time
            spd = counter['done'] / el if el > 0 else 0
            reuse = (s['validate'] / s['init_ok']) if s['init_ok'] else 0
            line = (f"进度 {counter['done']}/{total} {spd:.1f}/s | "
                    f"已注册{counter['registered']} 未注册{counter['unregistered']} "
                    f"待复检/未知{counter.get('uncertain', 0)} | "
                    f"会话 init成功{s['init_ok']}/失败{s['init_fail']} 复用{reuse:.1f}x | "
                    f"握手闸门{_init_gate_limit()} | HC求解{s['hc_solve_n']}次/{s['hc_solve_ms']}ms | "
                    f"重试 限流{s['retry_rate_limited']}/网络{s['retry_network']}/会话{s['retry_session']} | "
                    f"未知跳过{s['skip_unknown']} 超限{s['capped']}")
            with _print_lock:
                print(f"[STATS] {line}")
            _append_stats_log(stats_file, line)
            _diag = _diag_line('sp', s, counter['done'], el, threads, reuse)
            if _diag:
                with _print_lock:
                    print(f"[DIAG] {_diag}")
                _append_stats_log(stats_file, _diag)
                _diag_write_report(output_file, _diag_final_summary(s, counter, el, '运行中快照·随时可停'))

        while counter['done'] < total:
            try:
                res = result_queue.get(timeout=1)
            except queue.Empty:
                emit_stats_if_due()
                continue

            counter['done'] += 1
            status = res['status']
            if status == 'registered':
                counter['registered'] += 1
                tag = '✅ 已注册'
            elif status == 'unregistered':
                counter['unregistered'] += 1
                tag = '⚪ 未注册'
            elif status == 'invalid_email':
                counter['error'] += 1
                tag = '❌ 无效邮箱'
            else:
                # rate_limited / session_expired / network_error / unknown:
                # 超限仍未拿到确定结果 → 标记为「待复检」, 已识别归类, 不再重试
                counter['error'] += 1
                counter['uncertain'] += 1
                tag = f'⚠️ 待复检·{status}'

            results.append(res)

            # 实时追加写入输出文件（仅保存已注册邮箱，每行一个）
            if output_file and status == 'registered':
                try:
                    with open(output_file, 'a', encoding='utf-8') as f:
                        f.write(f"{res['email']}\n")
                except:
                    pass

            # 「超限未确定」邮箱写入复检清单 (registered/unregistered/invalid_email 之外)
            if recheck_file and status not in FINAL_STATUSES:
                try:
                    with open(recheck_file, 'a', encoding='utf-8') as f:
                        f.write(f"{res['email']}\n")
                except Exception:
                    pass

            # 写入检测记录库 (仅确定结果), 供下次导入去重剔除已检测
            if db_conn is not None and status in FINAL_STATUSES:
                db_buf.append((res['email'], status, datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
                if len(db_buf) >= 500:
                    try:
                        db_conn.executemany(
                            "INSERT OR REPLACE INTO checked(email,status,checked_at) VALUES(?,?,?)", db_buf)
                        db_conn.commit()
                    except Exception:
                        pass
                    db_buf.clear()

            # 计算速度
            elapsed = time.time() - start_time
            speed = counter['done'] / elapsed if elapsed > 0 else 0
            eta = (total - counter['done']) / speed if speed > 0 else 0

            # 逐条进度行节流: 高吞吐慢核下, 每条都打印会拖垮单线程消费/管道。计数已逐条精确,
            # 这里只控制"打印频率"。registered 等真相由 [STATS] 行 + 输出文件承载。
            now = time.time()
            if _PRINT_MIN_INTERVAL <= 0 or (now - last_line[0]) >= _PRINT_MIN_INTERVAL:
                last_line[0] = now
                with _print_lock:
                    print(f"[{counter['done']}/{total}] {tag} {res['email']}  "
                          f"(HTTP {res['http_code']}) "
                          f"[{speed:.1f}/s ETA:{eta:.0f}s] "
                          f"{res['detail'][:50]}")

            emit_stats_if_due()
            result_queue.task_done()

        # 收尾: 刷新并关闭检测记录库
        if db_conn is not None:
            try:
                if db_buf:
                    db_conn.executemany(
                        "INSERT OR REPLACE INTO checked(email,status,checked_at) VALUES(?,?,?)", db_buf)
                db_conn.commit()
                db_conn.close()
            except Exception:
                pass

    # 启动进度消费线程
    consumer_thread = threading.Thread(target=progress_consumer, daemon=True)
    consumer_thread.start()

    # 高并发执行 (有界提交: 在途任务受 inflight 限制, 百万级也不爆内存; 退出 with 自动 wait)
    with ThreadPoolExecutor(max_workers=threads) as executor:
        for e in emails:
            inflight.acquire()
            executor.submit(worker, e)

    # 等待所有结果被消费
    consumer_thread.join(timeout=30)

    elapsed = time.time() - start_time
    return results, counter, elapsed


# ============ 多进程批量检测 (绕开 GIL, 吃满高并发) ============
# CPython 的 GIL 使单进程内几百线程互相抢锁、吞吐不升反降。多进程让每个进程各持
# 独立 GIL = 真并行: N 进程 × M 线程, 每进程内部仍走「会话复用 + init 闸门」。
# 子进程只负责跑邮箱分片并把每条结果投递到跨进程队列; 父进程统一聚合: 实时进度、
# 写结果文件、写检测库、输出 [STATS], 避免多进程争抢同一文件/stdout。

_MP_STAT_TAG = '__stats__'
_MP_DONE_TAG = '__done__'


def _fast_count_lines(path):
    """按字节快速数行数(内存恒定), 用作流式模式的进度总数估算。末行无换行也计 1; 空文件返回 0。"""
    n, last = 0, b'\n'
    try:
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(1 << 20), b''):
                n += chunk.count(b'\n')
                last = chunk[-1:]
    except Exception:
        return 0
    if last not in (b'\n', b''):
        n += 1
    return n


def _iter_file_shard(path, shard_index, shard_count, limit=0, disposable_set=None):
    """流式产出本分片要处理的邮箱(内存恒定): 全局对"有效邮箱"编号 gi, 只取 gi % shard_count == shard_index。
    yield (email, synth): synth=None → 需打 Apple; synth=(status, detail) → 预筛已判定(合成结果, 不打 Apple)。
    limit>0 时只取前 limit 个有效邮箱(全局口径)。各子进程按相同 gi 规则独立切分, 不重不漏。"""
    gi = 0
    try:
        with open(path, 'r', encoding='utf-8', errors='ignore') as f:
            for line in f:
                e = parse_account_line(line)
                if not e:
                    continue
                if limit and gi >= limit:
                    break
                if gi % shard_count == shard_index:
                    if disposable_set is not None:
                        verdict, reason = prefilter_classify(e, disposable_set, check_mx=False)
                        if verdict != 'pass':
                            yield (e, ('invalid_email', reason))
                            gi += 1
                            continue
                    yield (e, None)
                gi += 1
    except Exception:
        pass


def _mp_child_worker(idx, work, proxy_url, threads, max_retries,
                     rate_val, max_uses, init_cc, result_q, base_dir=None,
                     do_prefilter=False, limit=0):
    """子进程工作体: 对一个邮箱分片跑线程池, 每条结果实时投递到跨进程队列 result_q。
    静默自身 stdout (避免多进程争抢), 文件/库/进度全交父进程; 仅经队列回传结果与统计。"""
    # 静默子进程内部的 [Retry]/[Skip] 直接打印, 防止多进程往同一 stdout 交错写
    try:
        sys.stdout = open(os.devnull, 'w', encoding='utf-8')
    except Exception:
        pass

    global _init_gate
    _ensure_secrets(base_dir)  # 子进程不走 main(), 各自解密关键数据(等效再校验一次授权; base_dir 由父进程下发)
    init_cc = max(8, min(init_cc, threads))
    _init_gate = AdaptiveInitGate(init_cc, floor=4, ceil=init_cc)

    thread_local = threading.local()
    init_spread = min(max(threads * 0.02, 1.0), 15.0)
    inflight = threading.Semaphore(max(threads * 2, 64))
    stop_flush = threading.Event()

    # 🚀 进程内本地缓存节流值 (吞吐天花板根因修复):
    #   旧实现 worker 每个请求都读 rate_val.value —— rate_val 是 multiprocessing.Value, 自带
    #   一把【跨进程锁】。几百线程 × 多进程在同一把内核锁上排队 = 经典 lock convoy(锁车队),
    #   把全局吞吐死死压在 ~200/s(此时 CPU/网络利用率都才 ~30%, 啥都没吃满)。
    #   改为: 后台 0.3s 读一次 mp.Value 刷进本地 plain float, worker 热路径只读本地值(零锁),
    #   彻底消除每请求的跨进程锁争抢。自适应调速仍生效(0.3s 内传导, 控制器本就 7s 才调一次)。
    try:
        _rate_local = [float(rate_val.value) if hasattr(rate_val, 'value') else float(rate_val)]
    except Exception:
        _rate_local = [0.0]

    def get_apple():
        if not hasattr(thread_local, 'apple'):
            time.sleep(random.random() * init_spread)
            thread_local.apple = AppleIDSession(proxy_url, max_uses=max_uses)
        return thread_local.apple

    def worker(email):
        try:
            apple = get_apple()
            t0 = time.time()
            res = check_one_email(email, apple, False, _mp_max_retries(max_retries))
            el = time.time() - t0
            _stat('req_time_ms_sum', int(el * 1000)); _stat('req_n', 1)
            # 实时节流: 只读进程内本地缓存(后台 0.3s 刷新), 不在每请求上抢 mp.Value 跨进程锁
            cur_rate = _rate_local[0]
            if cur_rate > 0 and el < cur_rate:
                time.sleep(cur_rate - el)
        except Exception as e:
            res = {'email': email, 'status': 'error', 'http_code': 0,
                   'detail': f'worker exc: {repr(e)[:80]}'}
        finally:
            inflight.release()
        out = None
        with _res_lock:
            _res_buf.append(res)
            if len(_res_buf) >= _RES_BATCH:
                out = _res_buf[:]; _res_buf.clear()
        if out is not None:
            try:
                result_q.put(out)
            except Exception:
                pass

    # 批量回传: 攒一批结果再投递, 消掉「每封邮箱过一次跨进程队列」的串行漏斗(原吞吐天花板)
    _res_buf = []
    _res_lock = threading.Lock()
    _RES_BATCH = 64

    def stats_flusher():
        # 周期性把本进程统计快照回传父进程, 供其聚合出全局 [STATS]
        while not stop_flush.wait(5.0):
            try:
                result_q.put((_MP_STAT_TAG, idx, _stats_snapshot()))
            except Exception:
                pass

    def res_flusher():
        # 周期性 flush 未满批的结果, 保证低速时进度仍实时(不必等攒满一批)
        while not stop_flush.wait(0.3):
            # 顺带把共享 rate(mp.Value)刷新到本地缓存: 0.3s 一次跨进程读, 取代“每请求都读”,
            # 从根上消除几百线程争抢同一把跨进程锁导致的锁车队(吞吐天花板)。
            if hasattr(rate_val, 'value'):
                try:
                    _rate_local[0] = float(rate_val.value)
                except Exception:
                    pass
            out = None
            with _res_lock:
                if _res_buf:
                    out = _res_buf[:]; _res_buf.clear()
            if out:
                try:
                    result_q.put(out)
                except Exception:
                    pass

    ft = threading.Thread(target=stats_flusher, daemon=True)
    ft.start()
    rf = threading.Thread(target=res_flusher, daemon=True)
    rf.start()

    # work: 邮箱列表(老路径) 或 ('FILE', path, shard_count) 流式分片描述
    if isinstance(work, tuple) and work and work[0] == 'FILE':
        _disp = load_disposable_domains() if do_prefilter else None
        _src = _iter_file_shard(work[1], idx, work[2], limit, _disp)
    else:
        _src = ((e, None) for e in work)

    def _emit_synth(email, status, detail):
        o = None
        with _res_lock:
            _res_buf.append({'email': email, 'status': status, 'http_code': 0, 'detail': detail})
            if len(_res_buf) >= _RES_BATCH:
                o = _res_buf[:]; _res_buf.clear()
        if o is not None:
            try:
                result_q.put(o)
            except Exception:
                pass

    try:
        with ThreadPoolExecutor(max_workers=threads) as ex:
            for em, synth in _src:
                if synth is not None:
                    _emit_synth(em, synth[0], synth[1])   # 预筛剔除: 不打 Apple, 合成结果计入进度
                    continue
                inflight.acquire()
                ex.submit(worker, em)
    finally:
        stop_flush.set()
        out = None
        with _res_lock:
            if _res_buf:
                out = _res_buf[:]; _res_buf.clear()
        if out:
            try:
                result_q.put(out)
            except Exception:
                pass
        try:
            result_q.put((_MP_DONE_TAG, idx, _stats_snapshot()))
        except Exception:
            pass


def check_batch_multiproc(emails, proxy_url, total_threads, procs,
                          max_retries=0, output_file=None, rate=1.0,
                          max_uses=4, db_path=None, adaptive=False,
                          input_path=None, total=None, do_prefilter=False, limit=0,
                          out_root=None, run_tag=None):
    """多进程批量检测: 邮箱分片 → procs 个子进程并行 (各自独立 GIL), 每进程内部线程池 +
    会话复用。父进程统一消费结果: 实时进度 / 写结果文件 / 写检测库 / 输出 [STATS]。
    返回 (results, counter, elapsed); results 为空列表 (百万级省内存), 统计以 counter 为准。"""
    total = int(total or 0) if input_path is not None else len(emails)
    start_time = time.time()

    threads_per = max(1, (total_threads + procs - 1) // procs)
    _def_cc = '16' if _keepalive_mode() else ('12' if _turbo_mode() else ('16' if adaptive else '32'))
    try:
        init_cc = int(os.environ.get('APPLE_INIT_CONCURRENCY', _def_cc))
    except Exception:
        init_cc = int(_def_cc)
    init_cc = max(8, min(init_cc, threads_per))
    rate_val = mp.Value('d', float(rate))   # 共享节流值: 自适应控制器实时调, worker 每次读

    # 轮转分片(非流式): 各进程负载均匀; 流式模式各子进程按行号取模自取, 父进程不建分片(防 OOM)
    shards = None
    if input_path is None:
        shards = [[] for _ in range(procs)]
        for i, e in enumerate(emails):
            shards[i % procs].append(e)

    with _print_lock:
        print(f"    多进程模式: {procs} 进程 × {threads_per} 线程/进程 "
              f"(总并发 ≈ {procs * threads_per}; 每进程独立 GIL, 绕开单进程线程瓶颈)")
        print(f"    每进程 init 闸门 {init_cc} (env APPLE_INIT_CONCURRENCY 可调)")
        if adaptive:
            print(f"    🚀 自适应最大性能: 起始节流 {rate}s, 运行中按 CPU/限流 自动调速")

    # 跨天滚动: out_root+run_tag 给定时, 按"当前日期"分子目录写全部文件, 跨午夜自动在新一天文件夹续写
    _ROLL = bool(out_root and run_tag)
    _roll_state = {'day': None, 'out': None, 'recheck': None, 'outpath': None, 'chk': 0.0}

    def _roll_today():
        """返回当前日期的 (out_fh, recheck_fh, outpath); 每 ~30s 查一次日期, 跨午夜自动滚到新一天文件夹。"""
        now = time.time()
        if _roll_state['day'] is not None and (now - _roll_state['chk']) < 30:
            return _roll_state['out'], _roll_state['recheck'], _roll_state['outpath']
        _roll_state['chk'] = now
        d = time.strftime('%Y-%m-%d')
        if d != _roll_state['day']:
            for _k in ('out', 'recheck'):
                if _roll_state[_k]:
                    try:
                        _roll_state[_k].flush(); _roll_state[_k].close()
                    except Exception:
                        pass
            _dir = os.path.join(out_root, d)
            try:
                os.makedirs(_dir, exist_ok=True)
            except Exception:
                pass
            _op = os.path.join(_dir, f'已注册_{run_tag}.txt')
            try:
                _roll_state['out'] = open(_op, 'a', encoding='utf-8')
            except Exception:
                _roll_state['out'] = None
            try:
                _roll_state['recheck'] = open(os.path.join(_dir, f'已注册_{run_tag}_待复检.txt'), 'a', encoding='utf-8')
            except Exception:
                _roll_state['recheck'] = None
            _roll_state['outpath'] = _op
            _roll_state['day'] = d
            _append_stats_log(_stats_logfile_path(_op),
                              f"[{d}] 运行日志(多进程) run {run_tag} | {procs}进程×{threads_per}线程 | 节流 {rate}s | 复用上限 {max_uses}")
        return _roll_state['out'], _roll_state['recheck'], _roll_state['outpath']

    # 复检清单 / 运行日志 (非滚动模式: 固定单文件, 与原逻辑一致)
    recheck_file = None
    stats_file = None
    if not _ROLL:
        if output_file:
            base, ext = os.path.splitext(output_file)
            recheck_file = f"{base}_待复检{ext or '.txt'}"
            try:
                if os.path.exists(recheck_file):
                    os.remove(recheck_file)
            except Exception:
                pass
        stats_file = _stats_logfile_path(output_file)
        if stats_file:
            try:
                with open(stats_file, 'w', encoding='utf-8') as f:
                    f.write(f"# Apple ID 存在检测运行日志(多进程) | 共 {total} 邮箱 | "
                            f"{procs}进程×{threads_per}线程 | 节流 {rate}s | 复用上限 {max_uses}\n")
            except Exception:
                stats_file = None

    db_conn = open_checked_db(db_path)
    db_buf = []

    result_q = mp.Queue(maxsize=20000)
    # 父进程(主引擎进程)此处能正确解析安装目录; 显式下发给 spawn 子进程,
    # 避免子进程在 onefile 临时解包目录里找不到 license.key 而授权失败。
    _base_dir = _app_base_dir()
    workers = []
    for idx in range(procs):
        _work = ('FILE', input_path, procs) if input_path is not None else shards[idx]
        p = mp.Process(target=_mp_child_worker,
                       args=(idx, _work, proxy_url, threads_per,
                             max_retries, rate_val, max_uses, init_cc, result_q,
                             _base_dir, do_prefilter, limit),
                       daemon=True)
        p.start()
        workers.append(p)

    counter = {'done': 0, 'registered': 0, 'unregistered': 0, 'error': 0, 'uncertain': 0}
    child_stats = {}      # idx -> 最新 stats 快照
    finished = set()
    STAT_INTERVAL = 6.0 if _PRINT_MIN_INTERVAL > 0 else 20.0   # 节流逐条时 STATS 更勤保 UI 实时
    last_stat = time.time()
    _last_line = [0.0]          # 逐条进度行节流时间戳(多进程父消费, 慢核高吞吐防打印瓶颈)

    def agg_stats():
        agg = {}
        for snap in child_stats.values():
            for k, v in snap.items():
                agg[k] = agg.get(k, 0) + v
        return agg

    def emit_stats():
        s = agg_stats()
        el = time.time() - start_time
        spd = counter['done'] / el if el > 0 else 0
        reuse = (s.get('validate', 0) / s['init_ok']) if s.get('init_ok') else 0
        avg_lat = (s.get('req_time_ms_sum', 0) / s['req_n'] / 1000) if s.get('req_n') else 0
        _hc_n = s.get('hc_solve_n', 0); _hc_ms = s.get('hc_solve_ms', 0)
        _hc_avg = (_hc_ms / _hc_n) if _hc_n else 0
        line = (f"进度 {counter['done']}/{total} {spd:.1f}/s | "
                f"已注册{counter['registered']} 未注册{counter['unregistered']} "
                f"待复检/未知{counter['uncertain']} | "
                f"会话 init成功{s.get('init_ok', 0)}/失败{s.get('init_fail', 0)} 复用{reuse:.1f}x | "
                f"平均请求{avg_lat:.2f}s | HC求解{_hc_n}次/{_hc_ms}ms(均{_hc_avg:.0f}ms) | "
                f"重试 限流{s.get('retry_rate_limited', 0)}/网络{s.get('retry_network', 0)}/会话{s.get('retry_session', 0)} | "
                f"未知跳过{s.get('skip_unknown', 0)} 超限{s.get('capped', 0)}")
        with _print_lock:
            print(f"[STATS] {line}")
        if _ROLL:
            _o, _r, _op = _roll_today()
            _sf, _of = _stats_logfile_path(_op), _op
        else:
            _sf, _of = stats_file, output_file
        _append_stats_log(_sf, line)
        _diag = _diag_line('mp', s, counter['done'], el, procs * threads_per, reuse)
        if _diag:
            with _print_lock:
                print(f"[DIAG] {_diag}")
            _append_stats_log(_sf, _diag)
            _diag_write_report(_of, _diag_final_summary(s, counter, el, '运行中快照·随时可停'))

    # ── 自适应最大性能控制器: 运行中按 CPU%/限流 自动调 rate, 逼近吞吐上限并稳住 ──
    adapt_stop = threading.Event()
    if adaptive:
        try:
            import psutil as _psutil
            _psutil.cpu_percent(interval=None)   # 预热一次, 之后读取才有意义
        except Exception:
            _psutil = None

        def _adaptive_controller():
            last_done, last_rl, last_t = counter['done'], 0, time.time()
            adapt_stop.wait(25.0)    # 让开局会话建起来再开始调
            while not adapt_stop.wait(7.0):
                now = time.time()
                dt = now - last_t
                if dt <= 0.5:
                    continue
                agg = agg_stats()
                done_now = counter['done']
                rl_now = agg.get('retry_rate_limited', 0)
                d_done = done_now - last_done
                d_rl = rl_now - last_rl
                spd = d_done / dt
                try:
                    cpu = _psutil.cpu_percent(interval=None) if _psutil else 0.0
                except Exception:
                    cpu = 0.0
                cur = rate_val.value
                new = cur
                if d_done > 0 and d_rl > max(5, d_done * 0.004):
                    new = min(1.0, round(cur + 0.06, 3)); reason = '限流↑退避'
                elif cpu >= 90:
                    new = min(1.0, round(cur + 0.03, 3)); reason = 'CPU>90退避'
                elif (cpu == 0.0 or cpu < 80) and d_rl <= max(3, d_done * 0.002):
                    new = max(0.03, round(cur - 0.04, 3)); reason = '提速'
                else:
                    reason = '保持'
                if abs(new - cur) > 1e-6:
                    rate_val.value = new
                msg = (f"[ADAPT] 速度≈{spd:.0f}/s CPU{cpu:.0f}% 限流Δ{d_rl} "
                       f"rate {cur:.2f}->{new:.2f} ({reason})")
                with _print_lock:
                    print(msg)
                _append_stats_log(stats_file, msg)
                last_done, last_rl, last_t = done_now, rl_now, now

        threading.Thread(target=_adaptive_controller, daemon=True).start()

    # 输出/复检文件用常驻句柄(批量flush); 滚动模式下改由 _roll_today() 提供当天句柄
    out_fh = None if _ROLL else (open(output_file, 'a', encoding='utf-8') if output_file else None)
    recheck_fh = None if _ROLL else (open(recheck_file, 'a', encoding='utf-8') if recheck_file else None)
    _wsf = 0

    def _consume(res):
        nonlocal _wsf
        counter['done'] += 1
        status = res.get('status')
        if status == 'registered':
            counter['registered'] += 1
            tag = '✅ 已注册'
        elif status == 'unregistered':
            counter['unregistered'] += 1
            tag = '⚪ 未注册'
        elif status == 'invalid_email':
            counter['error'] += 1
            tag = '❌ 无效邮箱'
        else:
            counter['error'] += 1
            counter['uncertain'] += 1
            tag = f'⚠️ 待复检·{status}'

        if _ROLL:
            _ofh, _rfh, _ = _roll_today()
        else:
            _ofh, _rfh = out_fh, recheck_fh
        if _ofh is not None and status == 'registered':
            try:
                _ofh.write(f"{res['email']}\n"); _wsf += 1
            except Exception:
                pass
        if _rfh is not None and status not in FINAL_STATUSES:
            try:
                _rfh.write(f"{res['email']}\n"); _wsf += 1
            except Exception:
                pass
        if _wsf >= 200:
            try:
                if _ofh: _ofh.flush()
                if _rfh: _rfh.flush()
            except Exception:
                pass
            _wsf = 0
        if db_conn is not None and status in FINAL_STATUSES:
            db_buf.append((res['email'], status, datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
            if len(db_buf) >= 500:
                try:
                    db_conn.executemany(
                        "INSERT OR REPLACE INTO checked(email,status,checked_at) VALUES(?,?,?)", db_buf)
                    db_conn.commit()
                except Exception:
                    pass
                db_buf.clear()

        el = time.time() - start_time
        spd = counter['done'] / el if el > 0 else 0
        eta = (total - counter['done']) / spd if spd > 0 else 0
        # 逐条进度行节流(慢核高吞吐关键): 计数/写文件/写库已逐条精确, 仅控制打印频率,
        # 避免父进程单线程"每条格式化+打印+管道写"成为吞吐瓶颈。真相由 [STATS] + 输出文件承载。
        now = time.time()
        if _PRINT_MIN_INTERVAL <= 0 or (now - _last_line[0]) >= _PRINT_MIN_INTERVAL:
            _last_line[0] = now
            with _print_lock:
                print(f"[{counter['done']}/{total}] {tag} {res['email']}  "
                      f"(HTTP {res.get('http_code', 0)}) [{spd:.1f}/s ETA:{eta:.0f}s] "
                      f"{str(res.get('detail', ''))[:50]}")

    while True:
        if counter['done'] >= total:
            break
        try:
            item = result_q.get(timeout=1)
        except queue.Empty:
            # 队列空且所有子进程已退出 → 收尾 (容错: 子进程异常死亡也不卡死)
            if not any(p.is_alive() for p in workers):
                break
            if time.time() - last_stat >= STAT_INTERVAL:
                emit_stats()
                last_stat = time.time()
            continue

        # 控制消息: 统计快照 / 子进程完成
        if isinstance(item, tuple) and item and item[0] in (_MP_STAT_TAG, _MP_DONE_TAG):
            tag, cidx, snap = item
            child_stats[cidx] = snap
            if tag == _MP_DONE_TAG:
                finished.add(cidx)
            if time.time() - last_stat >= STAT_INTERVAL:
                emit_stats()
                last_stat = time.time()
            continue

        # 普通结果(可能是单条 dict, 也可能是子进程批量回传的 list)
        if isinstance(item, list):
            for res in item:
                _consume(res)
        else:
            _consume(item)
        if time.time() - last_stat >= STAT_INTERVAL:
            emit_stats()
            last_stat = time.time()

    adapt_stop.set()   # 停掉自适应控制器线程
    for _fh in (out_fh, recheck_fh, _roll_state['out'], _roll_state['recheck']):
        if _fh is not None:
            try:
                _fh.flush(); _fh.close()
            except Exception:
                pass

    # 收尾: flush 检测库
    if db_conn is not None:
        try:
            if db_buf:
                db_conn.executemany(
                    "INSERT OR REPLACE INTO checked(email,status,checked_at) VALUES(?,?,?)", db_buf)
            db_conn.commit()
            db_conn.close()
        except Exception:
            pass

    for p in workers:
        try:
            p.join(timeout=5)
        except Exception:
            pass

    # 聚合子进程统计写回模块 _stats, 供 main() 最终汇总沿用同一套打印
    try:
        with _stats_lock:
            _stats.update(agg_stats())
    except Exception:
        pass

    elapsed = time.time() - start_time
    return [], counter, elapsed


# ============ 代理测试 ============

def test_proxy(proxy_url: str) -> bool:
    """测试代理是否可用"""
    print(f"[测试代理] {proxy_url}")
    success = 0
    ips = []
    for i in range(3):
        try:
            r = requests.get(
                'http://api.ipify.org?format=json',
                proxies={'http': proxy_url, 'https': proxy_url},
                timeout=10,
                verify=False
            )
            if r.status_code == 200:
                ip = r.json().get('ip', '?')
                ips.append(ip)
                success += 1
                print(f"   第 {i+1} 次: 出口 IP {ip}")
        except Exception as e:
            print(f"   第 {i+1} 次: 失败 - {e}")
    if success > 0:
        print(f"[代理可用] IP轨迹: {' -> '.join(ips)}")
        return True
    print("[代理不可用]")
    return False


# ============ 主入口 ============

def _app_base_dir():
    """定位 license.key 所在目录(= 真实 exe 安装目录)。
    Nuitka --onefile 下, 多进程 spawn 子进程的 __compiled__.containing_dir / sys.executable
    会指向【临时解包目录】(那里没有 license.key) → 子进程授权失败报「无法加载运行数据」。
    故这里枚举候选目录, 优先返回【确实含 license.key】的那个; 都没有时按编译态优先回退。"""
    cands = []
    c = globals().get("__compiled__")
    if c is not None:
        cands.append(c.containing_dir)
    if getattr(sys, "frozen", False):
        try:
            cands.append(os.path.dirname(os.path.abspath(sys.executable)))
        except Exception:
            pass
    # 工作目录: GUI 以 cwd=安装目录 启动 engine, spawn 子进程继承该 cwd → 兜底命中
    try:
        cands.append(os.getcwd())
    except Exception:
        pass
    cands.append(os.path.dirname(os.path.abspath(__file__)))
    for d in cands:
        try:
            if d and os.path.exists(os.path.join(d, "license.key")):
                return d
        except Exception:
            pass
    for d in cands:
        if d:
            return d
    return os.path.dirname(os.path.abspath(__file__))


def _ensure_secrets(base_dir=None):
    """用「本机合法授权」解密引擎关键接口地址 + 核心判定标记并填入全局; 未授权/被篡改会在 content_guard 内退出。
    单进程在 main() 调一次; 多进程每个子进程(不走 main)各自调一次。结果有缓存, 重复调用零开销。
    base_dir: 父进程已正确解析的安装目录; 多进程子进程务必传入(onefile spawn 子进程自算会落到临时目录)。"""
    global ACCOUNT_PAGE_URL, VALIDATION_URL, REG_CODE, REG_SUB, TXT_NA, TXT_ALREADY
    if ACCOUNT_PAGE_URL and VALIDATION_URL and REG_CODE:
        return
    import content_guard
    bd = base_dir or _app_base_dir()
    data = content_guard.unlock(bd)
    ACCOUNT_PAGE_URL = data["account_page_url"]
    VALIDATION_URL = data["validation_url"]
    # 核心判定标记 (来自加密 blob; 无合法授权则解不出)
    REG_CODE = data.get("reg_code", "")
    REG_SUB = data.get("reg_sub", "")
    TXT_NA = data.get("txt_na", "")
    TXT_ALREADY = data.get("txt_already", "")
    # 散布校验(独立第二道, 与 content_guard 不同路径): 签名再核一次; 不符则把判定标记清空,
    # 让结果静默劣化为"全部未注册"。正版恒通过, 此路径对正常用户无副作用。
    try:
        import license_guard
        if not license_guard._sig_ok(bd):
            REG_CODE = REG_SUB = TXT_NA = TXT_ALREADY = ""
    except Exception:
        pass


def main():
    # 授权检查已禁用
    pass

    parser = argparse.ArgumentParser(
        description='Apple ID 注册状态检测 (基于账号创建验证接口)',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  %(prog)s test@example.com                  检测单个邮箱
  %(prog)s test@example.com --verbose         详细模式
  %(prog)s accounts.txt                       批量检测 (文件每行一个邮箱)
  %(prog)s accounts.txt --threads 5           5线程并发
  %(prog)s accounts.txt --proxy ip:port:user:pass  指定代理
  %(prog)s accounts.txt --no-proxy            不使用代理
"""
    )
    parser.add_argument('input', help='邮箱地址 或 包含邮箱列表的文件路径')
    default_output = os.path.join(_app_base_dir(), '结果', 'AppleID_Create_Check_结果.txt')
    parser.add_argument('-o', '--output', default=default_output, help='输出结果文件')
    parser.add_argument('--proxy', default=DEFAULT_PROXY, help='代理地址')
    parser.add_argument('--no-proxy', action='store_true', help='不使用代理')
    parser.add_argument('--threads', type=int, default=3, help='并发线程数 (默认 3, 最高支持 1000+)')
    parser.add_argument('--procs', type=int, default=1, help='进程数 (默认 1=单进程多线程; >1 启用多进程绕开 GIL, --threads 为总并发, 按进程均摊)')
    parser.add_argument('--retries', type=int, default=0, help='代理类故障(限流/网络/会话)最大重试次数 (默认 0=一直重试直到通过; >0 为安全上限, 超限写入待复检)。未知响应永不重试直接跳过')
    parser.add_argument('--rate', type=float, default=0.0, help='单线程每次请求最小间隔秒 (节流, 默认 0=满速; 多进程下吞吐受并发/网络约束, 节流多无益, 实测满速更快)')
    parser.add_argument('--max-uses', type=int, default=300, dest='max_uses', help='单会话最多复用次数, 到期换 IP (默认 300; 复用越高 init 越少, 全量更省/更稳)')
    parser.add_argument('--token-pool', action='store_true', dest='token_pool',
                        help='令牌池: init 生产者 + validate 消费者解耦')
    parser.add_argument('--token-pool-prod', action='store_true', dest='token_pool_prod',
                        help='生产级令牌池: 允许 max-uses=300, 自动放大生产者/队列 (与 --token-pool 同开)')
    parser.add_argument('--init-rate', type=float, default=40.0, dest='init_rate',
                        help='令牌池 init 总速率上限 /s (默认 40, 仅 --token-pool)')
    parser.add_argument('--token-producers', type=int, default=4, dest='token_producers',
                        help='令牌池 init 生产者线程数 (默认 4, 仅 --token-pool)')
    parser.add_argument('--token-queue-size', type=int, default=100, dest='token_queue_size',
                        help='令牌队列上限 (默认 100, 仅 --token-pool)')
    parser.add_argument('--adaptive', action='store_true', default=False,
                        help='自适应最大性能: 运行中按 CPU/限流 自动调节节流速率, 逼近并稳住吞吐上限')
    parser.add_argument('--db', default='', help='检测记录库路径(SQLite); 指定后记录已检测邮箱(确定结果), 供下次导入去重剔除')
    parser.add_argument('--out-root', default='', dest='out_root', help='结果根目录; 给定后按"当前日期"分子目录滚动写入(长任务跨午夜自动新建), 文件名用 --run-tag 串联')
    parser.add_argument('--run-tag', default='', dest='run_tag', help='本次任务串号(如时分秒); 跨天时各日期目录下用同一串号关联同一次任务')
    parser.add_argument('--limit', type=int, default=0, help='只检测前 N 个 (0=全部)')
    parser.add_argument('--prefilter', action='store_true', default=False,
                        help='打Apple前本地预筛: 剔除一次性邮箱域名(+可选死域名)(省Apple额度, 不限流)')
    parser.add_argument('--prefilter-mode', choices=['blocklist', 'full'], default='blocklist',
                        dest='prefilter_mode',
                        help='预筛模式: blocklist=仅一次性黑名单(秒过, 默认) / full=黑名单+DoH死域检测(慢, DNS限流)')
    parser.add_argument('--prefilter-workers', type=int, default=50, dest='prefilter_workers',
                        help='本地预筛 full 模式 DNS(DoH) 并发数 (默认 50)')
    parser.add_argument('--prefilter-only', action='store_true', default=False, dest='prefilter_only',
                        help='仅跑本地预筛并报告(唯一域名/用时/剔除占比), 不打 Apple (用于量速度账)')
    parser.add_argument('--verbose', '-v', action='store_true', help='详细日志')
    args = parser.parse_args()

    proxy_url = None if args.no_proxy else parse_proxy(args.proxy)

    print('=' * 70)
    print('🍎 Apple ID 注册状态检测 (Create Account Validation)')
    print('=' * 70)

    # 1. 代理检测（非交互模式下跳过测试直接使用）
    is_interactive = sys.stdin is not None and hasattr(sys.stdin, 'isatty') and sys.stdin.isatty()
    if proxy_url:
        if is_interactive:
            print('\n[1] 测试代理连通性...')
            if not test_proxy(proxy_url):
                print('   代理不可用，是否继续直连? (y/N): ', end='', flush=True)
                try:
                    if input().strip().lower() != 'y':
                        return 1
                except EOFError:
                    return 1
                proxy_url = None
        else:
            print(f'\n[1] 使用代理 (跳过测试): {proxy_url[:40]}...')
    else:
        print('\n[1] 不使用代理（直连模式）')

    # 2. 读取邮箱列表
    input_arg = args.input.strip()

    # 判断是文件路径还是单个邮箱
    # 大文件(>100万)走流式: 不读进内存, 子进程按行号取模自取(防几亿级 OOM);
    # 其余(单个/小文件/--limit 小/仅预筛)走原内存路径(久经验证)。
    STREAM_THRESHOLD = 1_000_000
    stream_mode = False
    emails = []
    total_est = 0
    if os.path.isfile(input_arg):
        total_est = _fast_count_lines(input_arg)
        if args.limit > 0:
            total_est = min(total_est, args.limit)
        if total_est > STREAM_THRESHOLD and args.procs > 1 and not args.prefilter_only:
            stream_mode = True
            print(f'\n[2] 从文件流式加载: 约 {total_est} 个邮箱 (不读进内存, 防大列表 OOM)')
        else:
            with open(input_arg, 'r', encoding='utf-8', errors='ignore') as f:
                emails = [e for e in (parse_account_line(l) for l in f) if e]
            if args.limit > 0:
                emails = emails[:args.limit]
            print(f'\n[2] 从文件加载: {len(emails)} 个邮箱')
    elif '@' in input_arg:
        emails = [input_arg]
        print(f'\n[2] 单个邮箱: {input_arg}')
    else:
        print(f'\n❌ 输入无效: "{input_arg}" 既不是有效邮箱也不是存在的文件')
        return 1

    if not stream_mode and not emails:
        print('❌ 没有有效的邮箱地址')
        return 1

    # 2.5 本地预筛 (旁路): 打 Apple 前剔除一次性/死域名邮箱, 省 Apple 额度(本地 DNS, 不限流)
    if not stream_mode and (args.prefilter or args.prefilter_only) and len(emails) > 1:
        _full = (args.prefilter_mode == 'full')
        disp = load_disposable_domains()
        if _full:
            print(f'\n[2.5] 本地预筛(full): 一次性黑名单 {len(disp)} 域 + DoH 死域检测 ...')
        else:
            print(f'\n[2.5] 本地预筛(blocklist): 一次性黑名单 {len(disp)} 域 (秒过, 不查 DNS) ...')
        _n0 = len(emails)
        _t_pf = time.time()
        emails, pf_filtered = run_prefilter(emails, disp, workers=args.prefilter_workers, check_mx=_full)
        _pf_el = time.time() - _t_pf
        n_disp = sum(1 for _e, _v, _r in pf_filtered if _v == 'disposable')
        n_dead = sum(1 for _e, _v, _r in pf_filtered if _v == 'undeliverable')
        _uniq_dns = len(_domain_cache)          # 实际走 DNS 的唯一域名数(黑名单命中的不查)
        _dns_spd = (_uniq_dns / _pf_el) if _pf_el > 0 else 0
        _cut_pct = (len(pf_filtered) / _n0 * 100) if _n0 else 0
        if _full:
            print(f'    预筛剔除 {len(pf_filtered)}/{_n0} ({_cut_pct:.1f}%: 一次性 {n_disp} / 死域 {n_dead}), 剩 {len(emails)} 送 Apple')
            print(f'    预筛用时 {_pf_el:.1f}s | DNS 唯一域名 {_uniq_dns} 个 | {_dns_spd:.0f} 域名/s')
        else:
            print(f'    预筛剔除 {len(pf_filtered)}/{_n0} ({_cut_pct:.1f}%: 一次性 {n_disp}), 剩 {len(emails)} 送 Apple | 用时 {_pf_el:.1f}s')
        # 不可用邮箱单独成文件(可再导入复核) + 入库去重(下次导入直接跳过)
        if pf_filtered and args.output:
            _base, _ext = os.path.splitext(args.output)
            _bad = f'{_base}_邮箱不可用{_ext or ".txt"}'
            try:
                with open(_bad, 'w', encoding='utf-8') as f:
                    for _e, _v, _r in pf_filtered:
                        f.write(f'{_e}\n')
                print(f'    不可用清单: {_bad}')
            except Exception:
                pass
        if pf_filtered and args.db and not args.prefilter_only:
            _c = open_checked_db(args.db)
            if _c is not None:
                try:
                    _ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                    _c.executemany(
                        "INSERT OR REPLACE INTO checked(email,status,checked_at) VALUES(?,?,?)",
                        [(_e, _v, _ts) for _e, _v, _r in pf_filtered])
                    _c.commit()
                    _c.close()
                except Exception:
                    pass
        # 仅预筛模式: 报告速度账后直接结束, 不打 Apple
        if args.prefilter_only:
            print('\n' + '=' * 70)
            print('🧪 仅预筛模式 (未打 Apple)')
            print(f'   样本邮箱:   {_n0}')
            print(f'   唯一域名:   {_uniq_dns} 个走 DNS | 一次性黑名单命中 {n_disp} 个(短路, 无需 DNS)')
            print(f'   预筛用时:   {_pf_el:.1f}s ({_dns_spd:.0f} 域名/s, {args.prefilter_workers} 并发)')
            print(f'   剔除:       {len(pf_filtered)} ({_cut_pct:.1f}%) = 一次性 {n_disp} + 死域 {n_dead}')
            print(f'   送 Apple:   {len(emails)} ({100-_cut_pct:.1f}%)')
            # 推算全量 1.55M 的预筛用时(唯一域名通常随规模收敛, 给个粗估上限)
            print('=' * 70)
            return 0
        if not emails:
            print('  预筛后无可检测邮箱(全部为一次性/死域名)')
            return 0

    retry_desc = '无限重试' if args.retries == 0 else f'最多 {args.retries} 次重试'
    if args.token_pool:
        if args.token_pool_prod:
            if args.max_uses < 50:
                args.max_uses = 300
            try:
                target_qps = float(os.environ.get('APPLE_TARGET_QPS', '100'))
                expected_reuse = float(os.environ.get('APPLE_EXPECTED_REUSE', '8'))
            except Exception:
                target_qps, expected_reuse = 100.0, 8.0
            # init/s ≈ 验证QPS / 实际复用 × 余量(1.5); 勿用 500/max_uses(300→仅5/s)
            needed_init = target_qps / max(3.0, expected_reuse) * 1.5
            if args.init_rate <= 40:
                args.init_rate = max(needed_init, 40.0, min(120.0, target_qps / 3))
            # 生产者 = 并行 init 工人; 与 init_rate 同量级, 上限 64
            if args.token_producers < 16:
                args.token_producers = max(16, min(64, int(args.init_rate * 1.2)))
            if args.token_queue_size < 200:
                args.token_queue_size = max(int(args.init_rate * 60), args.token_producers * 20)
            print(f'    [token-pool-prod] max-uses={args.max_uses} init={args.init_rate:.0f}/s '
                  f'× {args.token_producers} 生产者 队列={args.token_queue_size} '
                  f'(目标{target_qps:.0f}/s 假设复用{expected_reuse:.0f}x → init需≈{needed_init:.1f}/s)')
        elif args.max_uses != 2:
            print(f'    [token-pool] max-uses 强制为 2 (原 {args.max_uses}); 生产请 --token-pool-prod')
            args.max_uses = 2
        if args.procs > 1:
            print('    [token-pool] 仅支持单进程, 已忽略 --procs')
            args.procs = 1
        if stream_mode:
            print('❌ --token-pool 不支持流式大文件模式, 请减小列表或关闭 --procs')
            return 1
    _proc_desc = f'{args.procs} 进程 × ~{max(1, (args.threads + args.procs - 1) // args.procs)} 线程' if args.procs > 1 else f'{args.threads} 线程'
    _n_emails = total_est if stream_mode else len(emails)
    print(f'\n[3] 开始检测 ({_n_emails} 个邮箱, {_proc_desc}, {retry_desc})')
    if _n_emails > 1:
        if args.token_pool:
            print(f'    模式: 令牌池 Phase0 | init {args.init_rate}/s × {args.token_producers} 生产者 | '
                  f'消费 {args.threads} 线程 | 复用 {args.max_uses}/令牌 | 队列 {args.token_queue_size}')
        else:
            retry_policy = f'代理故障重试上限 {args.retries} 次' if args.retries > 0 else '代理故障一直重试'
            print(f'    会话复用 ~{args.max_uses} 次/会话 | 节流 {args.rate}s/次 | {retry_policy}(未知响应不重试) | 启动错峰')
    print('=' * 70)

    # 3. 执行检测
    os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)

    if stream_mode:
        # 流式批量检测: 清空输出文件后实时追加; 子进程按行号取模流式自取(内存恒定, 撑几亿)
        open(args.output, 'w').close()
        results, counter, elapsed = check_batch_multiproc(
            None, proxy_url, args.threads, max(1, args.procs),
            max_retries=args.retries, output_file=args.output,
            rate=args.rate, max_uses=args.max_uses,
            db_path=(args.db or None), adaptive=args.adaptive,
            input_path=input_arg, total=total_est,
            do_prefilter=bool(args.prefilter), limit=args.limit,
            out_root=(args.out_root or None), run_tag=(args.run_tag or None))
    elif len(emails) == 1:
        # 单个邮箱，直接检测，使用详细模式
        _apple = AppleIDSession(proxy_url, max_uses=args.max_uses)
        result = check_one_email(emails[0], _apple, verbose=args.verbose,
                                  max_retries=args.retries)
        _apple.reset()
        results = [result]
        # 记录到检测记录库 (确定结果)
        if args.db and result['status'] in FINAL_STATUSES:
            _c = open_checked_db(args.db)
            if _c is not None:
                try:
                    _c.execute("INSERT OR REPLACE INTO checked(email,status,checked_at) VALUES(?,?,?)",
                               (result['email'], result['status'], datetime.now().strftime('%Y-%m-%d %H:%M:%S')))
                    _c.commit()
                    _c.close()
                except Exception:
                    pass
        counter = {
            'done': 1,
            'registered': 1 if result['status'] == 'registered' else 0,
            'unregistered': 1 if result['status'] == 'unregistered' else 0,
            'error': 1 if result['status'] not in ('registered', 'unregistered') else 0,
            'uncertain': 1 if result['status'] not in FINAL_STATUSES else 0,
        }
        elapsed = 0

        # 打印单个结果
        status_map = {
            'registered': '✅ 已注册 (This email is NOT available)',
            'unregistered': '⚪ 未注册 (Email is available)',
            'invalid_email': '❌ 无效邮箱格式',
            'rate_limited': '🚫 被限流',
            'error': '⚠️  检测失败',
            'unknown': '❓ 未知状态',
        }
        status_text = status_map.get(result['status'], result['status'])
        print(f"\n  邮箱:  {result['email']}")
        print(f"  状态:  {status_text}")
        print(f"  HTTP:  {result['http_code']}")
        print(f"  详情:  {result['detail']}")
    else:
        # 批量检测 - 清空输出文件后实时追加
        open(args.output, 'w').close()
        procs = max(1, args.procs)
        # 进程数无意义场景自动降级单进程: 进程比邮箱还多 / 只剩个位数邮箱
        if procs > 1 and len(emails) < procs * 2:
            procs = 1
        if procs > 1:
            results, counter, elapsed = check_batch_multiproc(
                emails, proxy_url, args.threads, procs,
                max_retries=args.retries, output_file=args.output,
                rate=args.rate, max_uses=args.max_uses,
                db_path=(args.db or None), adaptive=args.adaptive,
                out_root=(args.out_root or None), run_tag=(args.run_tag or None)
            )
        elif args.token_pool:
            results, counter, elapsed = check_batch_token_pool(
                emails, proxy_url, threads=args.threads, verbose=args.verbose,
                output_file=args.output, max_uses=args.max_uses,
                init_rate=args.init_rate, num_producers=args.token_producers,
                token_queue_size=args.token_queue_size,
                db_path=(args.db or None),
            )
        else:
            results, counter, elapsed = check_batch_shared_session(
                emails, proxy_url, args.threads, args.verbose, args.retries,
                output_file=args.output, rate=args.rate, max_uses=args.max_uses,
                db_path=(args.db or None)
            )

    # 4. 保存结果（输出文件已在 progress_consumer 实时追加写入仅已注册邮箱）

    # 5. 统计
    uncertain = counter.get('uncertain', 0)
    s = _stats_snapshot()
    print('\n' + '=' * 70)
    print(f'✅ 检测完成' + (f' - 耗时 {elapsed:.1f}s' if elapsed else ''))
    print(f'   已注册:  {counter["registered"]}')
    print(f'   未注册:  {counter["unregistered"]}')
    print(f'   异常:    {counter["error"]}' + (f' (其中待复检 {uncertain})' if uncertain else ''))
    # ── 运行分析 (会话复用率 / 代理健康 / 故障分布) ──
    reuse = (s['validate'] / s['init_ok']) if s['init_ok'] else 0
    print(f'   ── 运行分析 ──')
    print(f'   会话:    建立 {s["init_ok"]} 个 | init失败 {s["init_fail"]} 次 | 验证 {s["validate"]} 次'
          + (f' | 平均复用 {reuse:.1f} 次/会话' if s['init_ok'] else ''))
    if s.get('init_fail', 0) > 0:
        print(f'   init失败明细: 503节流 {s.get("init_fail_503", 0)} | 令牌缺失/疑风控 {s.get("init_fail_token", 0)} | '
              f'网络隧道 {s.get("init_fail_net", 0)} | 其它 {s.get("init_fail_other", 0)}')
    print(f'   重试:    限流 {s["retry_rate_limited"]} | 网络/代理 {s["retry_network"]} | 会话失效 {s["retry_session"]}')
    print(f'   未知跳过: {s["skip_unknown"]} | 代理超限: {s["capped"]}')
    # 收尾汇总写到「当前日期」目录(滚动模式), 否则用固定 output
    if args.out_root and args.run_tag:
        _final_out = os.path.join(args.out_root, time.strftime('%Y-%m-%d'), f'已注册_{args.run_tag}.txt')
    else:
        _final_out = args.output
    if _n_emails > 1:
        print(f'   结果文件: {_final_out}')
        if uncertain:
            _base, _ext = os.path.splitext(_final_out)
            print(f'   待复检清单: {_base}_待复检{_ext or ".txt"}  (换代理后可重新导入二次检测)')
        # 把最终分析也落到运行日志, 便于事后复盘
        _append_stats_log(
            _stats_logfile_path(_final_out),
            f"【完成】耗时{elapsed:.1f}s | 已注册{counter['registered']} 未注册{counter['unregistered']} "
            f"异常{counter['error']}(待复检{uncertain}) | 会话建立{s['init_ok']}/init失败{s['init_fail']}"
            f"(503:{s.get('init_fail_503',0)}/令牌:{s.get('init_fail_token',0)}/网络:{s.get('init_fail_net',0)}/其它:{s.get('init_fail_other',0)})/"
            f"验证{s['validate']}/复用{reuse:.1f}x | 重试 限流{s['retry_rate_limited']}/网络{s['retry_network']}/"
            f"会话{s['retry_session']} | 未知跳过{s['skip_unknown']} 超限{s['capped']}")
    # ── 瓶颈诊断汇总: 整段运行主导瓶颈 + 结论建议, 并落一份独立诊断报告文件 ──
    if _n_emails > 1:
        _ds = _diag_final_summary(s, counter, elapsed)
        if _ds:
            print(_ds)
            _slog = _stats_logfile_path(_final_out)
            for _ln in _ds.split("\n"):
                _append_stats_log(_slog, _ln)
            try:
                _b, _e = os.path.splitext(_final_out)
                _rep = f"{_b}_诊断报告{_e or '.txt'}"
                with open(_rep, 'w', encoding='utf-8') as _f:
                    _f.write(_ds + "\n")
                print(f"   📄 诊断报告已存: {_rep}")
            except Exception:
                pass
    print('=' * 70)
    return 0


if __name__ == '__main__':
    mp.freeze_support()  # Windows spawn / 打包成 exe 时必需, 防子进程递归启动
    sys.exit(main())
