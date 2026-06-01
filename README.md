# web-agent — 工业级 AI 团队协作框架

> **状态**: ✅ 核心框架完成  
> **日期**: 2026-06-01  
> **代码**: ~3000 行 | **测试**: 64 用例

## 目标

构建一个工业级多 Agent 协作框架，确保任务执行可控、成果输出可用、Agent 协作可靠、系统可观测。

## 核心设计原则

| 原则 | 说明 |
|------|------|
| 进程内状态机 | 一个进程跑完整个生命周期，不用 sys.exit() |
| 事件驱动通信 | Unix Socket 事件总线，不是文件系统轮询 |
| 统一错误分类 | 语义化错误传播，零裸 except |
| 结构化可观测 | JSON 日志 + Trace ID + Prometheus metrics |
| 质量门禁默认拒绝 | gbrain 不可用时门禁强制失败 |
| 核心逻辑可测 | pytest + 80%+ 覆盖率 |

## 架构总览

```
┌─────────────────────────────────────────────────────────┐
│                    CLI Entry (cli/main.py)               │
│  一个进程跑完整个状态机                                   │
├─────────────────────────────────────────────────────────┤
│              Orchestrator (编排层)                        │
│  event_bus.py │ session_mgr.py │ task_router.py          │
│  auto_recovery.py (自愈)                                  │
├─────────────────────────────────────────────────────────┤
│              Quality (质量门禁流水线)                       │
│  Validator → SemanticGate → CrossReview → EvidenceGate   │
│  (0 LLM)      (Haiku)      (peer)      (真实访问)         │
├─────────────────────────────────────────────────────────┤
│  Core (核心引擎)          Observability (可观测性)         │
│  state_machine.py  ←→  logger.py (JSON + 轮转)           │
│  errors.py         ←→  metrics.py (Prometheus)           │
│  task_store.py     ←→  tracer.py (Trace ID)              │
│  signal_handler.py ←→  alert.py (Telegram)               │
│  config.py                                                      │
├─────────────────────────────────────────────────────────┤
│  Security (安全隔离)          Agents (Agent 定义)          │
│  inject_guard.py   ←→  base_agent.py (抽象基类)           │
│  crypto.py         ←→  main_agent.py (决策者)             │
│  path_guard.py     ←→  worker_agent.py (执行者)           │
│  sandbox.py        ←→  deputy_agent.py (副协调+自愈)      │
└─────────────────────────────────────────────────────────┘
```

## 核心状态机

```
INIT → TEAM_CONFIG → TASK_PLAN → ADD_TASKS → DISPATCH_LOOP → COMPLETE
```

每个 handler 返回 `Optional[str]`（新 state 或 None 终止），**一个进程内完成**。

## 质量门禁流水线

| Layer | 模块 | 成本 | 延迟 |
|-------|------|------|------|
| 1 | Validator (格式验证) | $0 | <1ms |
| 2 | SemanticGate (语义评估) | ~$0.0002 | 10-50ms |
| 3 | CrossReview (交叉审核) | $0 | 异步 |
| 4 | EvidenceGate (动作证据) | ~$0.001 | 1-5s |

## 事件总线

基于 Unix Socket 的发布/订阅模式，零外部依赖。消息协议包含 msg_id、topic、trace_id、ack_required。

## 安全设计

- **注入检测**: 三级流水线（正则 → 语义 → 策略），误报率 2-5%，漏报率 <3%
- **加密存储**: Fernet (AES-128-CBC + HMAC-SHA256)，环境变量派生密钥
- **路径边界**: resolve() + 绝对路径比较 + 系统目录黑名单

## 目录结构

```
web-agent/
├── docs/           # 设计文档
├── src/            # 工程代码 (~3000 行)
│   ├── core/       # 状态机、错误分类、配置、存储、信号
│   ├── orchestrator/  # 事件总线、自愈
│   ├── quality/    # 4 层质量门禁
│   ├── observability/ # 日志、Trace ID、Metrics、告警
│   ├── security/   # 注入检测、加密、路径边界
│   ├── agents/     # Agent 基类 + Main/Worker/Deputy
│   └── cli/        # CLI 入口
├── tests/          # 64 个测试用例
├── config/         # team.yaml, agents.yaml
├── templates/      # templates.yaml
└── requirements.txt
```

## 快速开始

```bash
cd /Users/user/project/web-agent

# 安装依赖
pip install -r requirements.txt

# 运行状态机
python -m src.cli.main pro_test_20260601 --tasks config/tasks.json

# 运行测试
pytest tests/ -v --cov=src
```

## 设计文档

- [架构设计总览](docs/design/01-architecture-design.md)
