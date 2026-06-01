# CLAUDE.md — 工业级 AI 团队协作框架设计

## 项目目标

在 `/Users/user/project/web-agent` 设计一个全新的工业级 AI 团队协作框架，确保：
- **任务执行可控**：状态机驱动，每一步可追踪、可回滚
- **成果输出可用**：三级质量门禁（格式验证 → 语义评估 → 交叉审核）
- **Agent 协作可靠**：事件驱动架构，不是文件系统轮询
- **系统可观测**：日志 + 指标 + 链路追踪 + Dashboard

## 架构原则（吸取 openclaw 教训）

| 教训 | 新框架设计 |
|------|-----------|
| sys.exit() 控制流 | 进程内状态机，handler 返回新 state |
| 文件系统轮询 | 事件总线 + 信号量，异步通信 |
| 裸 except 静默吞掉 | 统一错误分类 + 语义化错误传播 |
| 日志追加无轮转 | RotatingFileHandler + JSON 结构化输出 |
| 无 Trace ID | 全局 trace_id 贯穿整个调用链 |
| 质量门禁静默跳过 | 默认拒绝，gbrain 不可用时门禁强制失败 |
| 13 处裸 except | 零裸 except，所有异常精确捕获 |
| 无测试 | 核心逻辑 80%+ 覆盖率 |
| 明文存储敏感数据 | 加密存储 + 自动轮换 |
| 无注入防护 | 用户输入注入扫描 + 语义过滤 |

## 目录结构

```
web-agent/
├── core/                    # 核心引擎（纯逻辑，可测）
│   ├── state_machine.py     # 状态机（进程内循环）
│   ├── errors.py            # 统一错误分类
│   ├── signal_handler.py    # 优雅退出
│   └── config.py            # 配置加载
│
├── orchestrator/            # 编排层
│   ├── event_bus.py         # 事件总线（Redis/Unix socket）
│   ├── session_manager.py   # 会话管理（生命周期控制）
│   ├── task_router.py       # 任务路由（按 task_type 分发）
│   └── auto_recovery.py     # Agent 自愈（静默检测 + 重启）
│
├── quality/                 # 质量门禁
│   ├── validator.py         # 格式验证（确定性规则）
│   ├── semantic_gate.py     # 语义质量评估（LLM 辅助）
│   ├── cross_review.py      # 交叉审核（peer review）
│   └── evidence_gate.py     # 动作证据校验（URL 真实访问）
│
├── observability/           # 可观测性
│   ├── logger.py            # 结构化日志（JSON + 轮转）
│   ├── metrics.py           # Prometheus metrics
│   ├── tracer.py            # Trace ID 链路追踪
│   └── alert.py             # 告警（Telegram + 多渠道）
│
├── security/                # 安全隔离
│   ├── inject_guard.py      # Prompt 注入检测
│   ├── crypto.py            # 敏感数据加密
│   ├── path_guard.py        # 文件系统权限边界
│   └── sandbox.py           # 沙箱（seccomp + 进阶 Firecracker）
│
├── agents/                  # Agent 定义
│   ├── base_agent.py        # Agent 基类
│   ├── main_agent.py        # Main Agent（决策者）
│   ├── worker_agent.py      # Worker Agent（执行者）
│   └── deputy_agent.py      # Deputy Agent（副协调 + 自愈）
│
├── templates/               # 交付物模板
│   └── templates.yaml       # 各 task_type 的交付物模板
│
├── tests/                   # 测试
│   ├── test_state_machine.py
│   ├── test_validator.py
│   ├── test_event_bus.py
│   └── test_quality_gate.py
│
├── cli/                     # 命令行入口
│   └── main.py              # 主入口（一个进程跑完整个状态机）
│
├── config/                  # 配置文件
│   ├── team.yaml            # 团队配置
│   └── agents.yaml          # Agent 模型配置
│
└── data/                    # 运行时数据（gitignore）
    ├── projects/            # 项目数据
    ├── sessions/            # 会话状态
    └── logs/                # 日志（轮转）
```

## 核心状态机

```
INIT → TEAM_CONFIG → TASK_PLAN → ADD_TASKS → DISPATCH_LOOP → COMPLETE
```

**关键差异**：
- 每个 handler 返回 `Optional[str]`（新 state 或 None 终止）
- 主循环在同一个进程内，不 sys.exit()
- 信号处理捕获 SIGINT/SIGTERM → 优雅退出

## 事件总线

```
Agent A ──publish──> EventBus ──subscribe──> Agent B
                      │
                      └──subscribe──> Metrics Collector
                      └──subscribe──> Alert Manager
```

事件类型：
- `task_created` / `task_started` / `task_completed`
- `quality_gate_passed` / `quality_gate_failed`
- `agent_timeout` / `agent_stuck` / `agent_restart`
- `cross_review_passed` / `cross_review_failed`

## 质量门禁流水线

```
Agent 交付 → Validator(格式) → SemanticGate(语义) → CrossReview(peer) → EvidenceGate(动作证据) → 交付物
```

- Validator：确定性规则（字数、章节、关键词），零 LLM
- SemanticGate：LLM 辅助语义评估，但结果可配置
- CrossReview：不同 Agent 互相评审
- EvidenceGate：真实访问 URL 验证动作证据

## 错误分类

```python
class TeamError(Exception):
    code: str
    recoverable: bool

class TaskTimeoutError(TeamError): ...
class AgentCommunicationError(TeamError): ...
class ValidationError(TeamError): ...
class LockError(TeamError): ...
class QualityGateError(TeamError): ...
class AgentNotFoundError(TeamError): ...
class TaskPlanError(TeamError): ...
```

## 测试策略

- 核心逻辑（state_machine、validator、event_bus）：pytest + 80%+ 覆盖率
- 质量门禁：mock gbrain + 单元测试
- 端到端：用 testbed 项目跑完整流程

## 实施阶段

| 阶段 | 内容 | 时间 |
|------|------|------|
| Phase 0 | 目录结构 + 配置 + 错误分类 + 日志系统 | 1 天 |
| Phase 1 | 核心状态机 + 信号处理 + 测试 | 2 天 |
| Phase 2 | 事件总线 + 会话管理 + Agent 基类 | 2 天 |
| Phase 3 | 质量门禁（Validator + SemanticGate + CrossReview） | 2 天 |
| Phase 4 | 安全（注入检测 + 加密 + 路径边界） | 1 天 |
| Phase 5 | 可观测性（Metrics + Tracer + Alert） | 2 天 |
| Phase 6 | 自愈 + 端到端测试 | 1 天 |
