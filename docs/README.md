# web-agent 设计文档索引

## 架构设计
- [01-架构设计总览](design/01-architecture-design.md) — 核心状态机、事件总线、质量门禁、Agent 角色定义

## 已完成模块
- [x] Core: errors.py, config.py, task_store.py, state_machine.py, signal_handler.py
- [x] Orchestrator: event_bus.py, auto_recovery.py
- [x] Quality: validator.py, semantic_gate.py, cross_review.py, evidence_gate.py
- [x] Observability: logger.py, tracer.py, metrics.py, alert.py
- [x] Security: inject_guard.py, crypto.py, path_guard.py
- [x] Agents: base_agent.py (MainAgent, WorkerAgent, DeputyAgent)
- [x] CLI: main.py

## 测试
- [x] test_state_machine.py (7 用例)
- [x] test_validator.py (7 用例)
- [x] test_agents.py (6 用例)
- [x] test_semantic_gate.py (6 用例)
- [x] test_cross_review.py (8 用例)
- [x] test_evidence_gate.py (10 用例)
- [x] test_inject_guard.py (12 用例)
- [x] test_path_guard.py (8 用例)
