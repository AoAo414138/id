# Apple ID 存在检测 · 独立版

脱离主项目单独运行的 Apple ID 注册状态批量检测工具，自带 GUI 界面。

原理：调用 Apple 账号创建页的邮箱校验接口（`/account/create/validation/appleid`），
根据返回的 `accountName.alreadyUsed` 判定邮箱是否已注册 Apple ID。**无需验证码**。

## 目录结构

```
id存在检查/
├─ app.py                    # GUI 界面（双击 启动检测.bat 运行）
├─ check_appleid_create.py   # 检测引擎（会话复用 + 分类重试 + 运行日志）
├─ 启动检测.bat              # 一键启动
├─ proxy_settings.json       # 代理配置（自动记忆）
├─ requirements.txt          # 依赖
├─ 检测记录.db               # SQLite 检测记录库（已检测邮箱，自动去重/断点续跑）
└─ 结果/                     # 输出目录
    ├─ AppleID存在检测_结果.txt       # 已注册邮箱（实时写入）
    ├─ AppleID存在检测_结果_待复检.txt # 超限/未知未确定，可换代理二检
    └─ AppleID存在检测_结果_运行日志.txt # 运行统计（会话复用率/代理健康/故障分布）
```

## 安装

需要 Python 3.8+：

```bash
pip install -r requirements.txt
```

## 使用

1. 双击 **启动检测.bat**（或命令行 `python app.py`）
2. 点 **📂 导入邮箱**，选一个 txt（每行一个邮箱，支持 `邮箱:密码` 格式，只取邮箱）
3. 设 **并发线程**（推荐 600~800）和 **代理**（`host:port:user:pass`，留空=直连）
4. 点 **▶ 开始检测**
5. 跑完点 **💾 导出已注册** 保存结果

## 性能与机制

- **去重 / 断点续跑**：每次导入自动①去重②剔除「检测记录库」里已检测过的邮箱，只跑新的；检测过程把确定结果（已注册/未注册/无效）写入 `检测记录.db`。大列表分批跑、跑断了重导，都不会重复检测
- **会话复用**：每个线程一次建会话连续验证 ~120 个邮箱，消除「每邮箱重连」导致的 503 风暴
- **分类重试**：限流/网络/会话类故障（代理问题）自动换 IP 重试；未知响应不重试直接跳过
- **运行分析**：每 20 秒一条 `[STATS]` 统计，跑完写「运行日志」便于复盘
- 子进程模式，界面不卡；启动/关闭自动清理残留检测进程，不留僵尸

> 提示：瓶颈通常是**住宅代理**（延迟 + 并发上限）。线程数并非越大越好——实测代理在
> 1000+ 并发时 init 失败率飙升、整体反而更慢，**600~800 往往最稳最快**。

## 命令行直接用（可选）

```bash
python check_appleid_create.py 邮箱列表.txt --threads 800 --proxy host:port:user:pass -o 结果/已注册.txt
python check_appleid_create.py test@example.com --no-proxy   # 单个检测
```

常用参数：`--threads` 并发数、`--proxy/--no-proxy` 代理、`--retries`（0=代理故障一直重试）、
`--rate` 单线程节流秒、`--max-uses` 单会话复用次数。
