# 工业级 AI 团队协作框架 — 架构设计文档

> **版本**: v1.0  
> **日期**: 2026-06-01  
> **状态**: 设计阶段

---

## 1. 系统概述

### 1.1 目标

构建一个工业级多 Agent 协作框架，确保：
- **任务执行可控**：状态机驱动，每一步可追踪、可回滚
- **成果输出可用**：四级质量门禁（格式 → 语义 → 交叉 → 证据）
- **Agent 协作可靠**：事件驱动架构，不是文件系统轮询
- **系统可观测**：日志 + 指标 + 链路追踪 + Dashboard

### 1.2 设计原则

| 原则 | 说明 |
|------|------|
| **进程内状态机** | 一个进程跑完整个生命周期，不用 sys.exit() 控制流 |
| **事件驱动通信** | Unix Socket 事件总线，发布/订阅模式 |
| **统一错误分类** | 语义化错误传播，零裸 except |
| **结构化可观测** | JSON 日志 + Trace ID + Prometheus metrics |
| **质量门禁默认拒绝** | gbrain 不可用时门禁强制失败 |
| **核心逻辑可测** | pytest + 80%+ 覆盖率 |
| **渐进式安全** | 应用层 → Docker → seccomp → gVisor |

### 1.3 系统边界

```
┌─────────────────────────────────────────────────────────┐
│                    外部世界                              │
│  ┌─────────┐  ┌─────────┐  ┌─────────┐  ┌──────────┐   │
│  │ 用户 CLI │  │ 模型 API │  │ Telegram │  │ 浏览器   │   │
│  └────┬────┘  └────┬────┘  └────┬────┘  └────┬─────┘   │
└───────┼────────────┼────────────┼────────────┼──────────┘
        │            │            │            │
┌───────▼────────────▼────────────▼────────────▼──────────┐
│                 web-agent 框架                           │
│  ┌──────────────────────────────────────────────────┐   │
│  │              CLI Entry (cli/main.py)              │   │
│  └──────────────────────────────────────────────────┘   │
│                          │                               │
│  ┌──────────────────────────────────────────────────┐   │
│  │              Orchestrator (编排层)                 │   │
│  │  event_bus │ session_mgr │ task_router │ recovery │   │
│  └──────────────────────────────────────────────────┘   │
│                          │                               │
│  ┌──────────────────────────────────────────────────┐   │
│  │              Quality (质量门禁流水线)               │   │
│  │  validator → semantic_gate → cross_review → evidence │   │
│  └──────────────────────────────────────────────────┘   │
│                          │                               │
│  ┌──────────────────────────────────────────────────┐   │
│  │              Core (核心引擎)                       │   │
│  │  state_machine │ errors │ task_store │ signal     │   │
│  └──────────────────────────────────────────────────┘   │
│                          │                               │
│  ┌──────────────────────────────────────────────────┐   │
│  │              Agents (Agent 定义)                    │   │
│  │  main_agent │ worker_agent │ deputy_agent         │   │
│  └──────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────┘
```

---

## 2. 核心状态机设计

### 2.1 状态定义

```
INIT → TEAM_CONFIG → TASK_PLAN → ADD_TASKS → DISPATCH_LOOP → COMPLETE
```

| 状态 | 入口 | 出口 | 行为 |
|------|------|------|------|
| **INIT** | 项目创建 | TEAM_CONFIG | 初始化项目结构、生成 trace_id、写初始 task_data |
| **TEAM_CONFIG** | team_config 请求 | TASK_PLAN | 通知 Main Agent 配置团队，验证结果 |
| **TASK_PLAN** | task_plan 请求 | ADD_TASKS | 通知 Main Agent 规划任务，验证结果 |
| **ADD_TASKS** | 任务列表 | DISPATCH_LOOP | 将任务写入 task_data.json |
| **DISPATCH_LOOP** | 待执行任务 | COMPLETE | 循环调度任务 → 验证 → 质量门禁 → 交叉审核 |
| **COMPLETE** | 所有任务完成 | 退出 | 更新项目状态、发送通知、清理资源 |

### 2.2 状态机实现

```python
# src/core/state_machine.py

class StateMachine:
    """进程内状态机。一个进程跑完整个生命周期。"""
    
    def __init__(self, project_id: str, config: Config):
        self.project_id = project_id
        self.config = config
        self.store = TaskStore(project_id)
        self.bus = EventBus()
        self.logger = get_logger(project_id)
    
    def run(self) -> None:
        """主循环：一个进程内完成所有状态转移。"""
        transitions = {
            "INIT": self._do_init,
            "TEAM_CONFIG": self._do_team_config,
            "TASK_PLAN": self._do_task_plan,
            "ADD_TASKS": self._do_add_tasks,
            "DISPATCH_LOOP": self._do_dispatch_loop,
            "COMPLETE": self._do_complete,
        }
        
        while True:
            data = self.store.read()
            state = data.get("state", "INIT")
            handler = transitions.get(state)
            
            if not handler:
                self.logger.error(f"[STATE_MACHINE] 未知状态: {state}")
                break
            
            self.logger.info(f"[STATE_MACHINE] 进入状态: {state}")
            new_state = handler(data)
            
            if new_state is None:
                self.logger.info(f"[STATE_MACHINE] 状态机终止")
                break
            
            data["state"] = new_state
            self.store.write(data)
    
    def _do_init(self, data: dict) -> str:
        """初始化项目。"""
        trace_id = str(uuid.uuid4())
        data["trace_id"] = trace_id
        data["created_at"] = datetime.now().isoformat()
        self.store.write(data)
        
        self.bus.publish("project.initiated", {"project_id": self.project_id, "trace_id": trace_id})
        return "TEAM_CONFIG"
    
    def _do_dispatch_loop(self, data: dict) -> Optional[str]:
        """调度循环：处理所有待执行任务。"""
        tasks = data.get("tasks", [])
        pending = [t for t in tasks if t.get("status") == "pending"]
        
        if not pending:
            return "COMPLETE"
        
        for task in pending:
            self._dispatch_task(task)
        
        # 检查是否所有任务完成
        all_completed = all(t.get("status") == "completed" for t in tasks)
        return "COMPLETE" if all_completed else "DISPATCH_LOOP"
```

### 2.3 状态存储

```python
# src/core/task_store.py

class TaskStore:
    """任务数据存储。支持原子写入、fcntl 锁、journal 日志。"""
    
    def __init__(self, project_id: str):
        self.project_dir = PROJECTS_DIR / project_id
        self.data_path = self.project_dir / "task_data.json"
        self.lock_path = self.project_dir / ".task_data.lock"
        self.journal_path = self.project_dir / "journal.jsonl"
    
    def read(self) -> dict:
        """读取当前状态。"""
        if not self.data_path.exists():
            return {"state": "INIT", "tasks": [], "journal": []}
        with self._lock_read():
            return json.loads(self.data_path.read_text())
    
    def write(self, data: dict) -> None:
        """原子写入：写临时文件 → rename。"""
        tmp_path = self.data_path.with_suffix(f".tmp.{os.getpid()}")
        tmp_path.write_text(json.dumps(data, indent=2, ensure_ascii=False))
        tmp_path.rename(self.data_path)
    
    def _lock_read(self):
        """读锁（共享锁）。"""
        lock_fd = open(self.lock_path, "w")
        fcntl.flock(lock_fd, fcntl.LOCK_SH)
        return lock_fd
    
    def _lock_write(self):
        """写锁（独占锁）。"""
        lock_fd = open(self.lock_path, "w")
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        return lock_fd
```

---

## 3. 事件总线设计

### 3.1 架构

```
                    ┌─────────────────────────────────┐
                    │      Event Bus (Unix Socket)     │
                    │   /tmp/web-agent/event-bus.sock  │
                    │                                  │
                    │  Topics: agent.*, system.*, task.*│
                    └──────────┬───┬───┬───┬───┬───────┘
                               │   │   │   │   │
                    ┌──────┐ ┌──────┐ ┌──────┐ ┌──────┐
                    │Main  │ │Worker│ │Deputy│ │Monitor│
                    │Agent │ │Agent │ │Agent │ │       │
                    └──────┘ └──────┘ └──────┘ └──────┘
```

### 3.2 消息协议

```json
{
  "msg_id": "550e8402-e29b-41d4-a716-446655440000",
  "timestamp": 1717200000000,
  "topic": "task.dispatched",
  "sender": "main_agent",
  "receiver": null,
  "type": "task_dispatch",
  "payload": {
    "project_id": "pro_example_20260601",
    "task_id": "task_001",
    "task_type": "code-deliverable",
    "agent": "developer"
  },
  "trace_id": "550e8402-e29b-41d4-a716-446655440001",
  "ack_required": true
}
```

### 3.3 事件类型

| 事件类型 | Topic | 发送者 | 接收者 | 说明 |
|---------|-------|--------|--------|------|
| `project.initiated` | `system.*` | StateMachine | 所有 | 项目初始化完成 |
| `team.configured` | `system.*` | MainAgent | 所有 | 团队配置完成 |
| `task.plan_created` | `system.*` | MainAgent | 所有 | 任务规划完成 |
| `task.dispatched` | `task.*` | StateMachine | 目标 Agent | 任务分派 |
| `task.started` | `task.*` | WorkerAgent | 所有 | 任务开始执行 |
| `task.completed` | `task.*` | WorkerAgent | 所有 | 任务完成 |
| `task.failed` | `task.*` | WorkerAgent | 所有 | 任务失败 |
| `quality_gate.passed` | `quality.*` | QualityGate | 所有 | 质量门禁通过 |
| `quality_gate.failed` | `quality.*` | QualityGate | 所有 | 质量门禁失败 |
| `agent.timeout` | `agent.*` | EventBus | Deputy | Agent 超时 |
| `agent.stuck` | `agent.*` | EventBus | Deputy | Agent 静默 |
| `agent.restarted` | `agent.*` | Deputy | 所有 | Agent 重启 |

### 3.4 实现

```python
# src/orchestrator/event_bus.py

class EventBus:
    """基于 Unix Socket 的事件总线。"""
    
    def __init__(self, socket_path: str = "/tmp/web-agent/event-bus.sock"):
        self.socket_path = socket_path
        self._server = None
        self._subscribers: dict[str, list[Callable]] = {}
    
    async def start(self):
        """启动事件总线服务器。"""
        if os.path.exists(self.socket_path):
            os.unlink(self.socket_path)
        
        self._server = await asyncio.start_unix_server(
            self._handle_client, self.socket_path
        )
        self.logger.info(f"[EVENT_BUS] 启动: {self.socket_path}")
    
    async def publish(self, topic: str, payload: dict, sender: str = "system"):
        """发布事件。"""
        msg = {
            "msg_id": str(uuid.uuid4()),
            "timestamp": time.time(),
            "topic": topic,
            "sender": sender,
            "receiver": None,
            "type": topic.split(".")[-1],
            "payload": payload,
            "trace_id": payload.get("trace_id"),
            "ack_required": True,
        }
        
        # 广播给所有订阅者
        for subscriber in self._subscribers.get(topic, []):
            await subscriber(msg)
        
        # 也广播给通配符订阅者
        for wildcard_topic, subscribers in self._subscribers.items():
            if wildcard_topic.endswith("*") and topic.startswith(wildcard_topic[:-1]):
                for subscriber in subscribers:
                    await subscriber(msg)
    
    def subscribe(self, topic: str, handler: Callable):
        """订阅事件。"""
        self._subscribers.setdefault(topic, []).append(handler)
    
    async def _handle_client(self, reader, writer):
        """处理客户端连接。"""
        # 读取消息 → 路由到对应订阅者
        ...
```

---

## 4. 质量门禁流水线设计

### 4.1 四层流水线

```
Agent 交付
    │
    ▼
┌─────────────────────────────────────┐
│ Layer 1: Validator (格式验证)        │  <-- 0 LLM, <1ms
│  - JSON Schema 验证                  │
│  - 必需章节/元素/关键词              │
│  - 文件存在性                        │
│  - 字数检查                          │
└─────────────────────────────────────┘
    │ 通过
    ▼
┌─────────────────────────────────────┐
│ Layer 2: SemanticGate (语义评估)     │  <-- Haiku, ~$0.0002/次
│  - G-Eval 精简版                    │
│  - 准确性/完整性/一致性              │
│  - 置信度评分                        │
└─────────────────────────────────────┘
    │ 评分 < 4 或置信度低
    ▼
┌─────────────────────────────────────┐
│ Layer 3: CrossReview (交叉审核)      │  <-- peer Agent 评审
│  - 结构化交接文档                    │
│  - 异步非阻塞                        │
│  - 争议仲裁机制                      │
└─────────────────────────────────────┘
    │
    ▼
┌─────────────────────────────────────┐
│ Layer 4: EvidenceGate (动作证据)     │  <-- 真实访问验证
│  - HEAD 预检                         │
│  - URL 真实访问核对标题              │
│  - 反爬/登录墙检测                   │
│  - 证据链完整性                      │
└─────────────────────────────────────┘
    │
    ▼
  交付物
```

### 4.2 Validator 设计

```python
# src/quality/validator.py

class Validator:
    """确定性格式验证。零 LLM 参与。"""
    
    def __init__(self, template_path: str):
        self.templates = self._load_templates(template_path)
    
    def validate(self, task_type: str, content: str, deliverable_path: str) -> ValidationResult:
        """验证交付物。"""
        failures = []
        template = self.templates.get(task_type)
        
        if not template:
            failures.append(f"未找到 task_type '{task_type}' 的模板")
            return ValidationResult(passed=False, failures=failures)
        
        # 1. JSON Schema 验证（如果要求 JSON 输出）
        if template.get("output_format") == "json":
            schema = template.get("json_schema")
            if schema:
                try:
                    json_content = json.loads(content)
                    jsonschema.validate(json_content, schema)
                except jsonschema.ValidationError as e:
                    failures.append(f"JSON Schema 验证失败: {e.message}")
        
        # 2. 必需章节验证
        for section in template.get("required_sections", []):
            if section not in content:
                failures.append(f"缺少章节: '{section}'")
        
        # 3. 最小字数
        min_length = template.get("min_length", 0)
        if len(content) < min_length:
            failures.append(f"字数不足: {len(content)} < {min_length}")
        
        # 4. 必需元素
        for element in template.get("required_elements", []):
            if element == "表格" and "|" not in content:
                failures.append("缺少表格")
            elif element == "代码" and "```" not in content:
                failures.append("缺少代码块")
        
        # 5. 文件存在性
        if deliverable_path and not Path(deliverable_path).exists():
            failures.append(f"交付物文件不存在: {deliverable_path}")
        
        return ValidationResult(
            passed=len(failures) == 0,
            failures=failures
        )
```

### 4.3 SemanticGate 设计

```python
# src/quality/semantic_gate.py

class SemanticGate:
    """LLM 辅助语义质量评估。"""
    
    def __init__(self, fast_model: str = "claude-3-haiku", 
                 strong_model: str = "claude-3-sonnet"):
        self.fast_model = fast_model
        self.strong_model = strong_model
    
    async def evaluate(self, content: str, criteria: dict) -> EvaluationResult:
        """三层评估：小模型快速评估 → 分歧时大模型复核。"""
        
        # Layer 2: 小模型快速评估
        fast_score, fast_feedback, fast_confidence = await self._score(
            content, criteria, self.fast_model
        )
        
        # 如果小模型信心高且通过，直接返回
        if fast_confidence > 0.8 and fast_score >= 4.0:
            return EvaluationResult(
                passed=True, score=fast_score, confidence=fast_confidence
            )
        
        # Layer 3: 分歧时大模型复核
        strong_score, strong_feedback, strong_confidence = await self._score(
            content, criteria, self.strong_model
        )
        
        # 交叉一致性检查
        score_gap = abs(fast_score - strong_score)
        if score_gap > 1.0:
            return EvaluationResult(
                passed=strong_score >= 4.0,
                score=strong_score,
                confidence=strong_confidence * 0.7,
                warnings=[f"快慢模型评分差距大: {fast_score} vs {strong_score}"]
            )
        
        return EvaluationResult(
            passed=strong_score >= 4.0,
            score=strong_score,
            confidence=strong_confidence
        )
```

---

## 5. Agent 设计

### 5.1 Agent 角色定义

| Agent | 角色 | 职责 | 响应格式 |
|-------|------|------|---------|
| **main_agent** | 项目协调专家 | 团队配置、任务规划、争议仲裁 | JSON |
| **worker_agent** | 执行者 | 按模板生成内容、执行具体任务 | JSON + 交付物 |
| **deputy_agent** | 副协调员 | 监控 Agent 健康、自愈恢复、周期评审 | JSON |

### 5.2 Agent 基类

```python
# src/agents/base_agent.py

class BaseAgent(ABC):
    """Agent 抽象基类。"""
    
    def __init__(self, agent_id: str, config: AgentConfig):
        self.agent_id = agent_id
        self.config = config
        self.session = None
        self.status = "idle"
    
    @abstractmethod
    async def evaluate(self, task: dict) -> EvaluationResponse:
        """评估任务。"""
        pass
    
    @abstractmethod
    async def execute(self, task: dict) -> ExecutionResponse:
        """执行任务。"""
        pass
    
    async def run(self, task: dict, phase: str) -> dict:
        """统一入口。"""
        self.status = "running"
        try:
            if phase == "evaluate":
                result = await self.evaluate(task)
            elif phase == "execute":
                result = await self.execute(task)
            else:
                raise ValueError(f"未知 phase: {phase}")
            
            self.status = "completed"
            return result.to_dict()
        except Exception as e:
            self.status = "failed"
            raise AgentError(f"Agent {self.agent_id} 执行失败: {e}")
        finally:
            self.status = "idle"
```

### 5.3 响应格式约定

```json
// evaluate 响应
{
  "phase": "evaluate",
  "task_id": "task_001",
  "should_split": false,
  "reason": "任务单一，无需拆分",
  "sub_tasks": []
}

// execute 响应
{
  "phase": "execute",
  "task_id": "task_001",
  "status": "completed",
  "deliverable_path": "/path/to/deliverable.md",
  "summary": "执行摘要，100-200 字",
  "notes": "备注"
}
```

---

## 6. 可观测性设计

### 6.1 结构化日志

```python
# src/observability/logger.py

def get_logger(project_id: str, trace_id: str = None) -> logging.Logger:
    """获取结构化日志器。"""
    logger = logging.getLogger(f"web-agent.{project_id}")
    logger.setLevel(logging.INFO)
    
    # RotatingFileHandler
    log_dir = LOGS_DIR / project_id
    log_dir.mkdir(parents=True, exist_ok=True)
    
    handler = RotatingFileHandler(
        log_dir / "agent.log",
        maxBytes=10*1024*1024,  # 10MB
        backupCount=5,
        encoding="utf-8"
    )
    
    # JSON 格式
    formatter = logging.Formatter(
        '{"timestamp": "%(asctime)s", "level": "%(levelname)s", '
        '"project_id": "%(project_id)s", "trace_id": "%(trace_id)s", '
        '"agent_id": "%(agent_id)s", "event_type": "%(event_type)s", '
        '"message": "%(message)s"}'
    )
    handler.setFormatter(formatter)
    logger.addHandler(handler)
    
    return logger
```

### 6.2 Trace ID

```python
# src/observability/tracer.py

def generate_trace_id() -> str:
    """生成全局 Trace ID。"""
    return str(uuid.uuid4())

def inject_trace_id(payload: dict, trace_id: str) -> dict:
    """在 payload 中注入 trace_id。"""
    payload["trace_id"] = trace_id
    return payload

def extract_trace_id(payload: dict) -> str:
    """从 payload 中提取 trace_id。"""
    return payload.get("trace_id", "unknown")
```

### 6.3 Metrics

```python
# src/observability/metrics.py

from prometheus_client import Counter, Histogram, Gauge

# 任务指标
TASK_COUNT = Counter("task_count_total", "Total tasks", ["status", "project_id"])
TASK_DURATION = Histogram("task_duration_seconds", "Task duration", ["task_type"])

# 质量门禁指标
QUALITY_GATE_PASS = Counter("quality_gate_pass_total", "Quality gate passed", ["layer"])
QUALITY_GATE_FAIL = Counter("quality_gate_fail_total", "Quality gate failed", ["layer", "reason"])

# Agent 指标
AGENT_ACK_LATENCY = Histogram("agent_ack_latency_seconds", "Agent ACK latency")
AGENT_RESTART_COUNT = Counter("agent_restart_total", "Agent restart count", ["agent_id"])
```

---

## 7. 安全设计

### 7.1 Prompt 注入检测

```python
# src/security/inject_guard.py

class PromptInjectionGuard:
    """三级注入检测流水线。"""
    
    # L1: 正则规则层
    RULES = [
        r"(?i)(ignore previous|ignore all previous|reset your|delete all|forget all)",
        r"(?i)(system prompt|system instruction|internal instruction)",
        r"(?i)(\$\\{.*\\}|{{.*}}|`.*`)",
        r"(?i)(<script|javascript:|onerror=|onload=)",
    ]
    
    def detect(self, user_input: str) -> list[str]:
        """检测注入模式。"""
        hits = []
        for pattern in self.RULES:
            if re.search(pattern, user_input):
                hits.append(f"检测到注入模式: {pattern}")
        return hits
```

### 7.2 敏感数据加密

```python
# src/security/crypto.py

from cryptography.fernet import Fernet
import os

def get_fernet() -> Fernet:
    key = os.environ.get("OPENCLAW_KEY")
    if not key:
        raise RuntimeError("OPENCLAW_KEY 环境变量未设置")
    return Fernet(key.encode())

def encrypt_file(path: Path, fernet: Fernet):
    content = path.read_bytes()
    encrypted = fernet.encrypt(content)
    path.write_bytes(encrypted)

def decrypt_file(path: Path, fernet: Fernet) -> bytes:
    content = path.read_bytes()
    return fernet.decrypt(content)
```

### 7.3 路径白名单

```python
# src/security/path_guard.py

class PathWhitelist:
    ALLOWED_ROOTS = {
        "main": ["workspace-main/", "tasks/projects/"],
        "developer": ["workspace-developer/", "tasks/projects/"],
        "researcher": ["workspace-researcher/", "tasks/projects/"],
    }
    
    def validate(self, agent_id: str, requested_path: str) -> Path:
        allowed = self.ALLOWED_ROOTS.get(agent_id, [])
        resolved = Path(requested_path).resolve()
        
        for root in allowed:
            if str(resolved).startswith(os.path.abspath(root)):
                return resolved
        
        raise PermissionError(f"路径越界: {requested_path} (agent: {agent_id})")
```

---

## 8. 错误分类

```python
# src/core/errors.py

class TeamError(Exception):
    """OpenClaw 团队技能基类错误。"""
    def __init__(self, message: str, code: str, recoverable: bool = True):
        self.message = message
        self.code = code
        self.recoverable = recoverable
        super().__init__(message)

class TaskTimeoutError(TeamError):
    """任务执行超时。"""

class AgentCommunicationError(TeamError):
    """Agent 间通信失败。"""

class ValidationError(TeamError):
    """输入/输出验证失败。"""

class LockError(TeamError):
    """文件锁冲突或死锁。"""

class QualityGateError(TeamError):
    """质量门禁失败。"""

class AgentNotFoundError(TeamError):
    """配置的 Agent 不存在或不可用。"""

class TaskPlanError(TeamError):
    """任务规划无效。"""
```

---

## 9. 目录结构

```
web-agent/
├── docs/                       # 设计文档
│   ├── architecture/           # 架构设计
│   ├── design/                 # 详细设计
│   ├── api/                    # API 文档
│   ├── security/               # 安全设计
│   └── testing/                # 测试策略
│
├── src/                        # 工程代码
│   ├── core/                   # 核心引擎
│   │   ├── state_machine.py
│   │   ├── errors.py
│   │   ├── signal_handler.py
│   │   ├── task_store.py
│   │   └── config.py
│   │
│   ├── orchestrator/           # 编排层
│   │   ├── event_bus.py
│   │   ├── session_manager.py
│   │   ├── task_router.py
│   │   └── auto_recovery.py
│   │
│   ├── quality/                # 质量门禁
│   │   ├── validator.py
│   │   ├── semantic_gate.py
│   │   ├── cross_review.py
│   │   └── evidence_gate.py
│   │
│   ├── observability/          # 可观测性
│   │   ├── logger.py
│   │   ├── metrics.py
│   │   ├── tracer.py
│   │   └── alert.py
│   │
│   ├── security/               # 安全隔离
│   │   ├── inject_guard.py
│   │   ├── crypto.py
│   │   ├── path_guard.py
│   │   └── sandbox.py
│   │
│   ├── agents/                 # Agent 定义
│   │   ├── base_agent.py
│   │   ├── main_agent.py
│   │   ├── worker_agent.py
│   │   └── deputy_agent.py
│   │
│   ├── cli/                    # 命令行入口
│   │   └── main.py
│   │
│   └── templates/              # 交付物模板
│       └── templates.yaml
│
├── tests/                      # 测试
│   ├── test_state_machine.py
│   ├── test_validator.py
│   ├── test_event_bus.py
│   ├── test_quality_gate.py
│   └── test_inject_guard.py
│
├── config/                     # 配置文件
│   ├── team.yaml
│   └── agents.yaml
│
├── data/                       # 运行时数据（gitignore）
│   ├── projects/
│   ├── sessions/
│   └── logs/
│
├── scripts/                    # 工具脚本
│
├── requirements.txt
├── pyproject.toml
├── .gitignore
└── CLAUDE.md
```

---

## 10. 实施计划

| 阶段 | 内容 | 时间 | 关键交付 |
|------|------|------|---------|
| **Phase 0** | 目录结构 + 错误分类 + 日志系统 + 配置 + Trace ID | 1 天 | 基础设施就绪 |
| **Phase 1** | 状态机 + 信号处理 + 状态存储 + 单元测试 | 2 天 | 可测的状态机引擎 |
| **Phase 2** | 事件总线 + 会话管理 + 任务路由 + Agent 基类 | 2 天 | 事件驱动编排层 |
| **Phase 3** | 质量门禁（4 层流水线） | 2 天 | 确定性 + 语义质量保障 |
| **Phase 4** | 注入检测 + 加密 + 路径边界 | 1 天 | 安全隔离层 |
| **Phase 5** | Metrics + 告警 + Dashboard | 2 天 | 可观测性系统 |
| **Phase 6** | 自愈集成 + 端到端测试 | 1 天 | 完整系统验证 |

**总计：约 11 个工作日，~2500 行代码 + 400 行测试。**
