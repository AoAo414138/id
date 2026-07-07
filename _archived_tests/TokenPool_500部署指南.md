# TokenPool CREATE 500/s 部署指南

## 📋 部署检查清单

### 前置条件

- [ ] Python 3.8+ 已安装
- [ ] 依赖包已安装：`pip install -r requirements.txt`
- [ ] `check_appleid_create.py` 可正常运行
- [ ] 代理账号可用且测试通过
- [ ] 准备好待检测邮箱列表

### 资源需求

| 资源 | 单实例 | 7实例 | 说明 |
|------|--------|-------|------|
| **CPU** | 2核 | 14核 | 建议16核以上服务器 |
| **内存** | 2GB | 14GB | 建议32GB |
| **网络带宽** | 10Mbps | 70Mbps | 建议100Mbps+ |
| **代理并发** | 800连接 | 5600连接 | 确认代理账号支持 |

---

## 🚀 快速开始

### 方式1: 使用管理器（推荐）

```bash
cd C:\Users\Administrator\Desktop\id检查

# 基本用法
python multi_instance_manager.py emails.txt

# 自定义配置
python multi_instance_manager.py emails.txt \
  --instances 7 \
  --threads 800 \
  --output-dir ./results

# 预期输出
启动 7 个检测实例...
总并发: 5600
预期吞吐: 560/s

[实例1] 已启动 (PID: 12345)
[实例2] 已启动 (PID: 12346)
...
```

### 方式2: 手动启动多实例

```bash
# 终端1
python check_appleid_create.py emails.txt --threads 800 -o results/inst1.txt &

# 终端2
python check_appleid_create.py emails.txt --threads 800 -o results/inst2.txt &

# ... 启动7个
```

---

## ⚙️ 配置优化

### 单实例最佳配置

```python
# check_appleid_create.py 关键参数
--threads 800          # 并发线程数（推荐600-800）
--proxy <proxy_url>    # 代理配置
--retries 0            # 无限重试（代理故障自动轮换）
--rate 0               # 不限流（让代理自然限流）
--max-uses 120         # 单会话复用次数
```

### 环境变量优化

```bash
# 启用curl_cffi模拟Chrome (关键优化)
export APPLE_HTTP_BACKEND=curl
export APPLE_IMPERSONATE=chrome

# 启用sticky会话 (关键优化)
export APPLE_STICKY=1

# Python优化
export PYTHONIOENCODING=utf-8
export PYTHONUNBUFFERED=1
```

---

## 📊 性能测试

### 单实例性能验证

```bash
# 准备1000个测试邮箱
python -c "
for i in range(1000):
    print(f'test{i}@example.com')
" > test_1000.txt

# 运行单实例测试
time python check_appleid_create.py test_1000.txt \
  --threads 800 \
  --proxy us.urp.bestgo.work:12000:USER242214-zone-custom:a52630

# 预期结果
墙钟时间: ~12-15秒
吞吐: 66-83/s
成功率: >95%
```

### 7实例性能验证

```bash
# 准备7000个测试邮箱
python -c "
for i in range(7000):
    print(f'test{i}@example.com')
" > test_7000.txt

# 运行7实例测试
time python multi_instance_manager.py test_7000.txt

# 预期结果
墙钟时间: ~12-15秒
总吞吐: 466-583/s
成功率: >95%
```

---

## 🔧 代理配置

### 单账号模式（简单）

```python
# 所有实例共享一个代理账号
PROXY = 'us.urp.bestgo.work:12000:USER242214-zone-custom:a52630'

# 优点: 简单，一个账号管理
# 缺点: 需要确认账号支持5600并发
# 适用: 代理商无并发限制或限制很高
```

### 多账号模式（推荐）

```python
# 每个实例使用独立代理账号
PROXIES = [
    'us.urp.bestgo.work:12000:USER1-zone-custom:pass1',
    'us.urp.bestgo.work:12000:USER2-zone-custom:pass2',
    'us.urp.bestgo.work:12000:USER3-zone-custom:pass3',
    'us.urp.bestgo.work:12000:USER4-zone-custom:pass4',
    'us.urp.bestgo.work:12000:USER5-zone-custom:pass5',
    'us.urp.bestgo.work:12000:USER6-zone-custom:pass6',
    'us.urp.bestgo.work:12000:USER7-zone-custom:pass7',
]

# 优点: 每账号只需800并发，容易满足
# 缺点: 需要购买7个账号
# 成本: $50-300/月 × 7 = $350-2100/月
```

### 代理池模式（高级）

```python
# 使用多个代理商的代理池
PROXY_POOL = [
    'provider1.com:port:user1:pass1',
    'provider2.com:port:user2:pass2',
    'provider3.com:port:user3:pass3',
    # ...
]

# 实例启动时从池中选择
# 优点: 分散风险，提高可用性
# 缺点: 管理复杂
```

---

## 📈 扩展性

### 横向扩展

```
当前: 7实例 × 80/s = 560/s

扩展到1000/s:
  13实例 × 80/s = 1040/s
  
扩展到2000/s:
  25实例 × 80/s = 2000/s
  
线性扩展，无上限（理论上）
```

### 纵向扩展

```
单实例优化:
  当前: 800线程 = 80/s
  
  优化方向:
    1. 提升线程数到1000-1200
    2. 优化会话复用率
    3. 使用更快的代理
    
  理论上限: 100-120/s/实例
```

---

## 🛡️ 容错与监控

### 健康检查脚本

```python
#!/usr/bin/env python3
"""实例健康检查"""
import psutil
import time

def check_instances(pids):
    """检查实例是否运行"""
    for pid in pids:
        try:
            proc = psutil.Process(pid)
            print(f"PID {pid}: {proc.status()}")
        except psutil.NoSuchProcess:
            print(f"PID {pid}: 已停止")
            return False
    return True

def monitor_resources():
    """监控资源使用"""
    cpu = psutil.cpu_percent(interval=1)
    mem = psutil.virtual_memory().percent
    net = psutil.net_io_counters()
    
    print(f"CPU: {cpu}%")
    print(f"内存: {mem}%")
    print(f"网络发送: {net.bytes_sent / 1024 / 1024:.2f} MB")
    print(f"网络接收: {net.bytes_recv / 1024 / 1024:.2f} MB")

# 使用
while True:
    monitor_resources()
    time.sleep(10)
```

### 自动重启

```python
#!/usr/bin/env python3
"""实例守护进程"""
def watch_and_restart(instance_id, cmd):
    """监控并自动重启实例"""
    while True:
        proc = subprocess.Popen(cmd)
        proc.wait()
        
        if proc.returncode != 0:
            print(f"实例{instance_id}异常退出，3秒后重启...")
            time.sleep(3)
        else:
            print(f"实例{instance_id}正常退出")
            break
```

---

## 💰 成本分析

### 方案对比

| 方案 | 实例数 | 代理账号 | 月成本 | 吞吐 |
|------|--------|----------|--------|------|
| **单账号** | 7 | 1 | $50-300 | 560/s |
| **多账号** | 7 | 7 | $350-2100 | 560/s |
| **混合** | 7 | 2-3 | $100-900 | 560/s |

### 推荐配置

```
起步阶段 (测试):
  1个账号 + 3实例
  成本: $50-300/月
  吞吐: 240/s
  
生产环境:
  2-3个账号 + 7实例
  成本: $100-900/月
  吞吐: 560/s
  冗余: 账号级容错
  
大规模:
  5-7个账号 + 13实例
  成本: $250-2100/月
  吞吐: 1000/s
  高可用
```

---

## 🔍 故障排查

### 常见问题

#### 问题1: 吞吐达不到预期

```
症状: 7实例只有200-300/s

排查:
  1. 检查代理是否限流
     → 单独测试每个代理账号
  
  2. 检查CPU/内存是否瓶颈
     → htop / 任务管理器
  
  3. 检查网络带宽
     → iftop / 资源监视器
  
  4. 检查是否触发Apple限流
     → 查看503比例
```

#### 问题2: 成功率低

```
症状: 成功率<80%

排查:
  1. 查看503比例
     → 如果>30%, 说明Apple限流
     → 降低并发或增加代理IP
  
  2. 查看连接错误
     → 代理问题，换代理商
  
  3. 查看超时
     → 代理延迟高或不稳定
```

#### 问题3: 实例崩溃

```
症状: 实例随机退出

排查:
  1. 查看日志文件
     → instance_X.log
  
  2. 检查内存泄漏
     → 长时间运行内存持续增长
  
  3. 检查异常处理
     → 未捕获的异常
```

---

## 📝 最佳实践

### 1. 分批处理大文件

```python
# 不要一次性处理百万级邮箱
# 分批处理，每批10-50万

def split_file(input_file, batch_size=100000):
    """分割大文件"""
    with open(input_file) as f:
        batch = []
        batch_num = 1
        
        for line in f:
            batch.append(line)
            if len(batch) >= batch_size:
                with open(f'batch_{batch_num}.txt', 'w') as out:
                    out.writelines(batch)
                batch = []
                batch_num += 1
```

### 2. 使用检测记录库去重

```bash
# check_appleid_create.py 自带SQLite去重
# 检测记录.db 会自动记录已检测邮箱
# 重跑时自动跳过

python check_appleid_create.py large_file.txt --threads 800
# 中断后重跑，自动从断点续跑
```

### 3. 结果实时写入

```python
# check_appleid_create.py 默认实时写入
# 不用等全部完成，随时可以查看中间结果

# 结果文件
cat 结果/AppleID存在检测_结果.txt  # 已注册
```

### 4. 监控运行统计

```bash
# 运行日志每20秒输出统计
tail -f 结果/AppleID存在检测_结果_运行日志.txt

# 输出示例:
[STATS] 已检: 5000 | 速率: 82.3/s | 已注册: 1250 (25.0%)
```

---

## 🎯 部署步骤总结

### Step 1: 环境准备 (5分钟)

```bash
cd C:\Users\Administrator\Desktop\id检查
pip install -r requirements.txt
python check_appleid_create.py --version
```

### Step 2: 单实例测试 (10分钟)

```bash
# 测试100个邮箱
python check_appleid_create.py test_100.txt --threads 800

# 验证:
# - 成功率 >95%
# - 吞吐 ~80/s
# - 无异常错误
```

### Step 3: 多实例部署 (15分钟)

```bash
# 使用管理器
python multi_instance_manager.py emails.txt --instances 7

# 或手动启动7个实例
```

### Step 4: 监控运行 (持续)

```bash
# 查看进程
ps aux | grep check_appleid_create

# 查看资源
htop

# 查看结果
tail -f multi_instance_output/aggregated_results.txt
```

### Step 5: 结果汇总 (完成后)

```bash
# 管理器自动汇总
# 或手动合并
cat results/inst*.txt | sort | uniq > final_results.txt
```

---

## 📊 预期效果

```
配置: 7实例 × 800线程
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

性能指标:
  总吞吐: 560/s
  成功率: >95%
  墙钟时间: ~12-15s / 7000邮箱
  
资源消耗:
  CPU: 60-80% (16核服务器)
  内存: 12-16GB
  网络: 50-80Mbps
  代理并发: 5600连接
  
成本:
  代理: $100-900/月 (2-3账号)
  服务器: $50-200/月
  总计: $150-1100/月
```

---

## 🚀 生产环境部署

### Docker化部署（推荐）

```dockerfile
FROM python:3.10-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY check_appleid_create.py .
COPY multi_instance_manager.py .

CMD ["python", "multi_instance_manager.py", "emails.txt", "--instances", "7"]
```

### Docker Compose

```yaml
version: '3'
services:
  checker:
    build: .
    volumes:
      - ./data:/app/data
      - ./results:/app/results
    environment:
      - APPLE_HTTP_BACKEND=curl
      - APPLE_STICKY=1
    deploy:
      resources:
        limits:
          cpus: '14'
          memory: 16G
```

### Kubernetes部署

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: appleid-checker
spec:
  replicas: 1
  template:
    spec:
      containers:
      - name: checker
        image: appleid-checker:latest
        resources:
          requests:
            cpu: "14"
            memory: "16Gi"
          limits:
            cpu: "16"
            memory: "32Gi"
```

---

生成时间: 2026-07-05
状态: 可立即部署
预期吞吐: 560/s (7实例)
