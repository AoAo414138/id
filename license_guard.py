#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
机器码绑定授权 (离线, 非对称签名版 · 加固)。
======================================================================
原理: 机器码 = 本机多源硬件指纹(MachineGuid + C盘卷序列号 + CPU标识/型号 +
主板/整机厂商型号 + SMBIOS系统UUID + 网卡MAC + 系统盘序列号) 的哈希。
其中【系统UUID / 网卡MAC / 盘序列号 每实例唯一, 整盘克隆也各机不同】,
是区分"同母盘批量克隆机"的关键; 多源交叉, 克隆者需同时伪造全部来源才能仿冒。
授权码 = 作者用【私钥】对机器码做的 Ed25519 签名 + 用该签名派生密钥封装的
内容密钥(wrapped_K)。本程序内只内嵌【公钥】, 只能"验签", 无法"造签":
  → 即便逆向、dump、反编译, 也拿不到私钥, 无法给任意机器伪造授权码(根治注册机)。
授权码仅对"生成它的那台机器"有效, 复制到别的机器机器码就变, 验签失败。

加固点:
  - 多源硬件指纹(10 路, 含每实例唯一的SMBIOS系统UUID/网卡MAC/系统盘序列号), 抬高克隆成本。
  - 反调试增强(IsDebuggerPresent + CheckRemoteDebuggerPresent +
    NtQueryInformationProcess.ProcessDebugPort)。
  - 反 inline-hook: 校验取指纹关键 WinAPI 入口是否被挂 JMP(E9/EB/FF25)。
  - 关键明文(注册表路径/失败提示)做 XOR+base64 混淆, 防 strings 直接搜到"路标"。
出错一律放行, 绝不误杀正常用户。

配套:
  - keygen.py        作者端: 用私钥签发授权码 (私钥只在作者机器, 绝不随产物发布)。
  - content_guard.py 把关键运行数据用 wrapped_K 解出的内容密钥解密 → 功能与授权绑定。
"""

import os
import sys
import hmac
import base64
import ctypes
import hashlib

import _lic_crypto as _c

# ── 内嵌【公钥】(仅验签; 公开值, 放进产物无风险)。占位符由 _gen_keys.py 注入真实值 ──
_PUBKEY_HEX = "20789fb99595e685f4a7379bf498b61eca10b9b060a7e5feb37aaf9469feb643"

# ── 完整性自检: 校验内嵌公钥未被替换(防"换公钥+配套私钥"整套替换)。占位符由 _gen_keys.py 注入 ──
_CANARY = "680CD14E0D965682"


# ───────────────────────── 字符串去明文 (XOR 0x37 + base64) ─────────────────────────
# 关键"路标"字符串(注册表路径/失败提示)不再明文落在产物里, 防 `strings`/IDA 直接搜到验签点。
def _dx(s: str) -> str:
    try:
        return bytes(b ^ 0x37 for b in base64.b64decode(s)).decode("utf-8")
    except Exception:
        return ""


_REG_CRYPTO = "ZHhxY2B2ZXJrel5URVhEWFFDa3RFTkdDWFBFVkdfTg=="
_REG_MGUID = "elZUX15ZUnBCXlM="
_REG_BIOS = "f3Zlc2B2ZXJrc3JkdGV+Z2N+eHlrZE5EQ1Jaa3V+eGQ="
_REG_CPU0 = "f3Zlc2B2ZXJrc3JkdGV+Z2N+eHlrZE5EQ1Jaa3RSWUNFVltnRVhUUkREWEVrBw=="
_V_SYSMAN = "ZE5EQ1JaelZZQlFWVENCRVJF"
_V_SYSPROD = "ZE5EQ1JaZ0VYU0JUQ3lWWlI="
_V_BOARD = "dVZEUnVYVkVTZ0VYU0JUQw=="
_V_CPUNAME = "Z0VYVFJERFhFeVZaUmRDRV5ZUA=="
_MSG_FAIL_AUTH = "bNG5v9GqtNKTht+DkmoX0aub0auN0aud0bm/0aq00b+h0bm/0aq00Je20aCX0aK/1Le135iA0KOfF3Bifh/Tj4zQn7zSjbgeF9KZu9G/p9GIt9GDjNKnudKxut+Ip9+Wu9S3tT3Rq43Srp/Ql7YNFw=="
_CG_INFO_KEYGEN = "H9OKq9+3stCjnxdcUk5QUlkZR04X0rCa0JC23qWS04+N35iS0auN0q6f0Je20JqJ0rim0bm/0aq00Je2Hg=="


def _pubkey() -> bytes:
    return bytes.fromhex(_PUBKEY_HEX)


def _integrity_ok() -> bool:
    try:
        calc = hashlib.sha256(_pubkey() + b"::aol-idcheck-bind::2026").hexdigest().upper()[:16]
        return hmac.compare_digest(calc, _CANARY)
    except Exception:
        return False


# ───────────────────────── 反调试 / 反 hook (出错一律放行) ─────────────────────────
def _debugger_present() -> bool:
    """检测调试器附加(x64dbg/OllyDbg/IDA 等)。出错一律放行, 绝不误杀正常用户。"""
    try:
        k32 = ctypes.windll.kernel32
        if k32.IsDebuggerPresent():
            return True
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.CheckRemoteDebuggerPresent.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
        flag = ctypes.c_int(0)
        if k32.CheckRemoteDebuggerPresent(k32.GetCurrentProcess(), ctypes.byref(flag)) and flag.value:
            return True
        # NtQueryInformationProcess(ProcessDebugPort=7): 附调试器时端口非 0 (最可靠的用户态判据)。
        if _nt_debug_port():
            return True
    except Exception:
        return False
    return False


def _nt_debug_port() -> bool:
    try:
        ntdll = ctypes.windll.ntdll
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        ntdll.NtQueryInformationProcess.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
        ntdll.NtQueryInformationProcess.restype = ctypes.c_long
        port = ctypes.c_void_p(0)
        ret = ctypes.c_ulong(0)
        status = ntdll.NtQueryInformationProcess(
            k32.GetCurrentProcess(), 7, ctypes.byref(port),
            ctypes.sizeof(port), ctypes.byref(ret))
        if status == 0 and port.value:
            return True
    except Exception:
        return False
    return False


def _entry_hooked(dll: str, fn: str) -> bool:
    """关键 WinAPI 入口若被挂 inline-hook(首字节 E9/EB 近跳 或 FF25 间接跳) → 视为被篡改。
    读不到/异常一律按"未挂钩"放行 (避免误杀)。"""
    try:
        lib = ctypes.WinDLL(dll)
        fp = getattr(lib, fn, None)
        if fp is None:
            return False
        addr = ctypes.cast(fp, ctypes.c_void_p).value
        if not addr:
            return False
        b = (ctypes.c_ubyte * 2).from_address(addr)
        if b[0] in (0xE9, 0xEB):
            return True
        if b[0] == 0xFF and b[1] == 0x25:
            return True
    except Exception:
        return False
    return False


def _apis_clean() -> bool:
    """取指纹依赖的关键 API 未被 inline-hook → True。被挂钩(克隆者伪造机器码常用手法) → False。
    注意: kernel32/advapi32 里这些导出只是转发到 kernelbase 的 JMP 桩(首字节天然是跳转),
    必须校验【真正实现所在的 kernelbase】, 否则会把正常转发误判为 hook。老系统无 kernelbase
    导出时 getattr 取不到 → 跳过(放行)。"""
    try:
        for fn in ("GetVolumeInformationW", "RegQueryValueExW",
                   "GetSystemFirmwareTable", "RegGetValueW"):
            if _entry_hooked("kernelbase", fn):
                return False
    except Exception:
        return True
    return True


# ───────────────────────── ⑤ SMBIOS 原始固件表 ↔ 注册表 交叉校验 ─────────────────────────
def _smbios_table() -> bytes:
    """取 SMBIOS 原始固件表(去掉 8 字节 RawSMBIOSData 头)。固件级数据, 比注册表镜像更难伪造。"""
    try:
        k32 = ctypes.windll.kernel32
        k32.GetSystemFirmwareTable.restype = ctypes.c_uint
        k32.GetSystemFirmwareTable.argtypes = [ctypes.c_uint, ctypes.c_uint,
                                               ctypes.c_void_p, ctypes.c_uint]
        RSMB = 0x52534D42  # 'RSMB'
        size = k32.GetSystemFirmwareTable(RSMB, 0, None, 0)
        if not size:
            return b""
        buf = ctypes.create_string_buffer(size)
        got = k32.GetSystemFirmwareTable(RSMB, 0, buf, size)
        if not got or got < 8:
            return b""
        raw = buf.raw[:got]
        length = int.from_bytes(raw[4:8], "little")
        return raw[8:8 + length] if 0 < length <= len(raw) - 8 else raw[8:]
    except Exception:
        return b""


def _norm_uuid(raw: bytes) -> str:
    """SMBIOS 系统 UUID(16 字节) → 小写十六进制串。
    防呆: 全 0 / 全 FF / 长度不符 → 视为无效返回 ''(个别主板/虚拟机用全 0 或全 FF 占位,
    不能让这种"垃圾常量"再次把不同机器哈希到同一个机器码上)。"""
    try:
        if len(raw) != 16 or raw == b"\x00" * 16 or raw == b"\xff" * 16:
            return ""
        return bytes(raw).hex().lower()
    except Exception:
        return ""


def _parse_smbios() -> dict:
    """解析 SMBIOS: Type1(系统)厂商/型号 + Type2(主板)型号, 全部 strip+lower。失败/无数据返回 {}。"""
    out = {}
    try:
        data = _smbios_table()
        n = len(data)
        i = 0
        guard = 0
        while i + 4 <= n and guard < 256:
            guard += 1
            stype = data[i]
            slen = data[i + 1]
            if slen < 4:
                break
            formatted = data[i:i + slen]
            p = i + slen
            end = p
            while end + 1 < n and not (data[end] == 0 and data[end + 1] == 0):
                end += 1
            strset = data[p:end]
            strings = [s.decode("latin-1", "ignore").strip().lower()
                       for s in strset.split(b"\x00")]

            def gv(idx):
                return strings[idx - 1] if 1 <= idx <= len(strings) else ""

            if stype == 1 and slen >= 6:        # System Information
                out["sys_manu"] = gv(formatted[4])
                out["sys_prod"] = gv(formatted[5])
                if slen >= 24:                  # UUID 位于 Type1 偏移 8..23 (16 字节)
                    out["sys_uuid"] = _norm_uuid(formatted[8:24])
            elif stype == 2 and slen >= 6:      # Baseboard
                out["board_prod"] = gv(formatted[5])
            elif stype == 127:                  # End-of-table
                break
            i = end + 2
        return out
    except Exception:
        return {}


def _spoof_detected() -> bool:
    """交叉校验: 注册表 HARDWARE 镜像(易被改) vs SMBIOS 原始固件表(难伪造)。
    两侧都拿得到且明显不一致 → 有人改注册表伪造指纹 → True。任一侧取不到/异常 → False(放行, 不误杀)。"""
    try:
        sm = _parse_smbios()
        if not sm:
            return False
        sub = _dx(_REG_BIOS)
        pairs = (
            (_reg_str(sub, _dx(_V_SYSMAN)).strip().lower(), sm.get("sys_manu", "")),
            (_reg_str(sub, _dx(_V_SYSPROD)).strip().lower(), sm.get("sys_prod", "")),
            (_reg_str(sub, _dx(_V_BOARD)).strip().lower(), sm.get("board_prod", "")),
        )
        for reg_v, sm_v in pairs:
            if reg_v and sm_v and reg_v != sm_v:
                return True
        return False
    except Exception:
        return False


def _env_clean() -> bool:
    """运行环境可信: 公钥未被换 + 无调试器 + 关键 API 未被挂钩 + 注册表指纹未被伪造。"""
    return (_integrity_ok() and (not _debugger_present())
            and _apis_clean() and (not _spoof_detected()))


# ───────────────────────── 多源硬件指纹 (全部稳定项; 失败软降为空) ─────────────────────────
def _reg_str(subkey: str, value: str) -> str:
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey, 0,
                           winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
        v, _ = winreg.QueryValueEx(k, value)
        winreg.CloseKey(k)
        return str(v).strip()
    except Exception:
        return ""


def _machine_guid() -> str:
    return _reg_str(_dx(_REG_CRYPTO), _dx(_REG_MGUID))


def _volume_serial(root: str = "C:\\") -> str:
    try:
        ser = ctypes.c_uint(0)
        ctypes.windll.kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(root), None, 0, ctypes.byref(ser),
            None, None, None, 0)
        return str(ser.value)
    except Exception:
        return ""


def _cpu_name() -> str:
    return _reg_str(_dx(_REG_CPU0), _dx(_V_CPUNAME))


def _bios_id() -> str:
    """整机/主板厂商+型号 (SMBIOS, 注册表镜像; 稳定, 不随重启/网络变化)。"""
    sub = _dx(_REG_BIOS)
    return "/".join([
        _reg_str(sub, _dx(_V_SYSMAN)),
        _reg_str(sub, _dx(_V_SYSPROD)),
        _reg_str(sub, _dx(_V_BOARD)),
    ])


def _system_uuid() -> str:
    """SMBIOS 系统 UUID (每实例唯一: 物理机由主板固件分配, 虚拟机由 Hypervisor 分配,
    重启/重装系统都不变)。这是区分"同一母盘批量克隆机"的关键来源——其余指纹(MachineGuid/
    卷序列号/CPU型号/主板型号)在克隆机上全部相同, 唯独本值各机不同。
    取不到 / 全 0 / 全 FF 等垃圾值软降为空(回退到其余源, 绝不误杀正常用户)。"""
    try:
        return _parse_smbios().get("sys_uuid", "")
    except Exception:
        return ""


def _nic_mac() -> str:
    """物理网卡 MAC 指纹: 取以太网/无线网卡 MAC, 去重+排序后拼接(与枚举顺序无关 → 稳定)。
    过滤回环/隧道/全 0; 纯 ctypes(iphlpapi.GetAdaptersInfo)无第三方依赖。
    取不到软降为空; 换网卡会变(与换主板/硬盘同属预期)。"""
    try:
        import ctypes

        class IP_ADDR_STRING(ctypes.Structure):
            pass
        IP_ADDR_STRING._fields_ = [
            ("Next", ctypes.POINTER(IP_ADDR_STRING)),
            ("IpAddress", ctypes.c_char * 16),
            ("IpMask", ctypes.c_char * 16),
            ("Context", ctypes.c_ulong),
        ]

        class IP_ADAPTER_INFO(ctypes.Structure):
            pass
        IP_ADAPTER_INFO._fields_ = [
            ("Next", ctypes.POINTER(IP_ADAPTER_INFO)),
            ("ComboIndex", ctypes.c_ulong),
            ("AdapterName", ctypes.c_char * 260),
            ("Description", ctypes.c_char * 132),
            ("AddressLength", ctypes.c_uint),
            ("Address", ctypes.c_ubyte * 8),
            ("Index", ctypes.c_ulong),
            ("Type", ctypes.c_uint),
            ("DhcpEnabled", ctypes.c_uint),
            ("CurrentIpAddress", ctypes.POINTER(IP_ADDR_STRING)),
            ("IpAddressList", IP_ADDR_STRING),
            ("GatewayList", IP_ADDR_STRING),
            ("DhcpServer", IP_ADDR_STRING),
            ("HaveWins", ctypes.c_int),
            ("PrimaryWinsServer", IP_ADDR_STRING),
            ("SecondaryWinsServer", IP_ADDR_STRING),
            ("LeaseObtained", ctypes.c_long),
            ("LeaseExpires", ctypes.c_long),
        ]

        iphlp = ctypes.windll.iphlpapi
        iphlp.GetAdaptersInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        iphlp.GetAdaptersInfo.restype = ctypes.c_ulong
        size = ctypes.c_ulong(0)
        iphlp.GetAdaptersInfo(None, ctypes.byref(size))
        if not size.value:
            return ""
        buf = ctypes.create_string_buffer(size.value)
        if iphlp.GetAdaptersInfo(ctypes.cast(buf, ctypes.c_void_p), ctypes.byref(size)) != 0:
            return ""
        macs = set()
        p = ctypes.cast(buf, ctypes.POINTER(IP_ADAPTER_INFO))
        while p:
            ai = p.contents
            if ai.Type in (6, 71) and ai.AddressLength == 6:   # 6=以太网, 71=无线
                mac = bytes(ai.Address[:6])
                if mac != b"\x00" * 6:
                    macs.add(mac.hex())
            p = ai.Next
        return ",".join(sorted(macs))
    except Exception:
        return ""


def _disk_serial() -> str:
    """系统盘 \\\\.\\PhysicalDrive0 硬件序列号(IOCTL_STORAGE_QUERY_PROPERTY)。
    以 0 访问权限打开设备 → 免管理员; 纯 ctypes 无第三方依赖。
    取不到/空软降为空; 换系统盘会变(与换主板同属预期)。"""
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.CreateFileW.restype = ctypes.c_void_p
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                    ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
        k32.DeviceIoControl.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                        wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                        ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        FILE_SHARE_RW = 0x1 | 0x2
        OPEN_EXISTING = 3
        IOCTL_STORAGE_QUERY_PROPERTY = 0x2D1400
        INVALID = ctypes.c_void_p(-1).value
        h = k32.CreateFileW("\\\\.\\PhysicalDrive0", 0, FILE_SHARE_RW,
                            None, OPEN_EXISTING, 0, None)
        if not h or h == INVALID:
            return ""
        try:
            # STORAGE_PROPERTY_QUERY: PropertyId=StorageDeviceProperty(0), QueryType=Standard(0)
            query = (ctypes.c_ulong * 3)(0, 0, 0)
            buf = ctypes.create_string_buffer(1024)
            ret = wintypes.DWORD(0)
            ok = k32.DeviceIoControl(h, IOCTL_STORAGE_QUERY_PROPERTY,
                                     ctypes.byref(query), ctypes.sizeof(query),
                                     buf, ctypes.sizeof(buf), ctypes.byref(ret), None)
            if not ok or ret.value < 32:
                return ""
            raw = buf.raw[:ret.value]
            off = int.from_bytes(raw[24:28], "little")  # STORAGE_DEVICE_DESCRIPTOR.SerialNumberOffset
            if off == 0 or off >= len(raw):
                return ""
            end = raw.find(b"\x00", off)
            if end < 0:
                end = len(raw)
            return raw[off:end].decode("latin-1", "ignore").strip()
        finally:
            k32.CloseHandle(h)
    except Exception:
        return ""


def machine_code() -> str:
    """本机机器码 (稳定; 重启不变, 换主板/硬盘/重装系统会变)。格式 XXXX-XXXX-XXXX-XXXX。
    多源: MachineGuid | C盘卷序列号 | CPU标识 | CPU型号 | 主板/整机厂商型号 | 系统UUID |
    网卡MAC | 系统盘序列号。其中【系统UUID/MAC/盘序列号 每实例唯一】, 即便整盘克隆也各机不同,
    根治"克隆机撞码 → 授权可复用"; 克隆者需同时伪造全部来源, 单点 hook 不再奏效。"""
    raw = "|".join([
        _machine_guid(),
        _volume_serial("C:\\"),
        os.environ.get("PROCESSOR_IDENTIFIER", ""),
        _cpu_name(),
        _bios_id(),
        _system_uuid(),
        _nic_mac(),
        _disk_serial(),
    ])
    h = hashlib.sha256(raw.encode("utf-8", "ignore")).hexdigest().upper()
    code = h[:16]
    return "-".join(code[i:i + 4] for i in range(0, 16, 4))


def _norm_mc(mc: str) -> str:
    return (mc or "").strip().upper().replace(" ", "").replace("-", "")


def _mc_message(mc: str = None) -> bytes:
    mc = mc if mc is not None else machine_code()
    return _norm_mc(mc).encode("utf-8")


def _decode_license(code: str):
    """授权码 → (sig 64B, wrapped_K)。格式错误抛异常。"""
    raw = _c.b64d((code or "").strip())
    if len(raw) < 64 + 16 + 32:
        raise ValueError("bad length")
    return raw[:64], raw[64:]


def verify(code: str, mc: str = None) -> bool:
    """验签: 公钥校验授权码是否为"本机机器码"的合法签名。"""
    try:
        if not _env_clean():
            return False
        sig, _wrapped = _decode_license(code)
        return _c.ed25519_verify(_pubkey(), _mc_message(mc), sig)
    except Exception:
        return False


def recover_content_key(code: str, mc: str = None):
    """验签通过后, 用签名派生的密钥解出内容密钥 K (供 content_guard 解密关键数据)。
    返回 32 字节 K; 任何失败返回 None。"""
    try:
        if not _env_clean():
            return None
        sig, wrapped = _decode_license(code)
        if not _c.ed25519_verify(_pubkey(), _mc_message(mc), sig):
            return None
        kek = _c.kdf(sig, b"aol-idcheck-kek")
        return _c.open_box(kek, wrapped)
    except Exception:
        return None


def _license_path(base_dir: str) -> str:
    return os.path.join(base_dir, "license.key")


def _read_license(base_dir: str) -> str:
    p = _license_path(base_dir)
    try:
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8", errors="ignore") as f:
                return f.read().strip()
    except Exception:
        pass
    return ""


def _sig_ok(base_dir: str) -> bool:
    """纯签名核验(不含反调试/反hook 环境闸), 供引擎"散布校验"二次确认用。
    对正版恒为 True(零误杀); 仅当 license.key 缺失/签名不符(伪造/patch)时为 False。"""
    try:
        code = _read_license(base_dir)
        sig, _wrapped = _decode_license(code)
        return _c.ed25519_verify(_pubkey(), _mc_message(), sig)
    except Exception:
        return False


def is_licensed(base_dir: str) -> bool:
    # 独立再设一道闸(散布校验: 即便 verify 被 patch, 这里也拦一次)
    if not _env_clean():
        return False
    code = _read_license(base_dir)
    return bool(code) and verify(code)


def recover_content_key_file(base_dir: str):
    """从 license.key 恢复内容密钥 K; 失败返回 None。"""
    return recover_content_key(_read_license(base_dir))


def save_license(base_dir: str, code: str) -> bool:
    """校验通过(且能解出内容密钥)才写入 license.key。"""
    code = (code or "").strip()
    if not verify(code) or recover_content_key(code) is None:
        return False
    try:
        with open(_license_path(base_dir), "w", encoding="utf-8") as f:
            f.write(code)
        return True
    except Exception:
        return False


def require_or_exit(base_dir: str):
    """非交互(引擎)用: 未授权直接退出, 防止绕过 GUI 直接跑 engine。"""
    if not _env_clean() or not is_licensed(base_dir):
        try:
            sys.stderr.write(_dx(_MSG_FAIL_AUTH) + machine_code() + "\n")
            sys.stderr.flush()
        except Exception:
            pass
        sys.exit(87)


if __name__ == "__main__":
    print("机器码:", machine_code())
    print(_dx(_CG_INFO_KEYGEN))
