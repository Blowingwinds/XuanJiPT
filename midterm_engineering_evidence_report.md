# 玄机 XuanJiPT 一阶段任务规划原型工程落地佐证报告

## 结论摘要

当前代码库已完成“一阶段：任务规划原型”的核心工程闭环：固定战术路线模板、Technique 受限选择、Technique-Operator 映射、Operator Template 实例化 Action、PTT-DAG 生成、程序化 Validator 校验。系统定位清晰：当前重点是可追溯的规划与调度前验证，而不是高风险实战自动化执行。

工程主线应表述为：渗透测试技术基础与安全战术约束先行，大语言模型仅在候选集合内做受限选择或解释，不能自由生成攻击链、命令、Payload、新路线、新 Technique 或新 Operator。

实测结果：

```text
python -m pytest
66 passed in 1.23s
```

端到端规划验证摘要：

```json
{
  "input_intent": "basic_security_assessment",
  "selected_route_id": "route_basic_exposure_assessment",
  "route_selection_reason": "intent_matched:basic_security_assessment",
  "node_count": 19,
  "edge_count": 28,
  "action_operator_ids": [
    "op_host_discovery",
    "op_port_scan",
    "op_service_fingerprint",
    "op_web_title",
    "op_web_header_analysis",
    "op_web_tech_stack",
    "op_cve_lookup",
    "op_report_summary"
  ],
  "validation_valid": true,
  "validation_errors": []
}
```

## 模块一：代码实现成熟度矩阵

| 模块名称 | 对应核心代码文件 | 当前实现状态 |
|---|---|---|
| PTT-DAG 四级模型 | `ptt_orchestrator/core/models.py`：`PTTNode`、`PTTEdge`、`PTTDAG` | 已完成 |
| Goal-Tactic-Technique-Action 实例化 | `ptt_orchestrator/core/planner.py`：`plan_from_route()` | 已完成 |
| DAG 依赖展开 | `ptt_orchestrator/core/planner.py`：`_apply_execution_dependencies()` 将 Technique 依赖展开为 Action `depends_on` 边 | 已完成 |
| DAG 合法性验证 | `ptt_orchestrator/core/validator.py`：层级边、Action 依赖、环检测 | 已完成 |
| 路线模板约束 | `data/route_templates.yaml`：基础暴露面评估等 4 条路线，3 条启用、1 条高危禁用 | 已完成 |
| LLM 受限选择 | `config/llm_policy.yaml`：默认关闭 LLM，仅允许 Technique 选择和解释，禁止命令、攻击链、新增 ID | 已完成 |
| Technique-Operator 映射 | `data/technique_operator_mapping.yaml`：Technique 到候选算子集合 | 已完成 |
| 算子库与副作用模型 | `data/operator_templates.yaml`：15 个算子，5 类副作用字段 | 已完成 |
| 算子注册校验 | `ptt_orchestrator/core/operator_registry.py`：重复 ID、风险审批、副作用字段、结果 schema 校验 | 已完成 |
| 工具适配器接口 | `ptt_orchestrator/adapters/base.py`、`ptt_orchestrator/adapters/mock_adapter.py` | Mock 阶段 |
| 调度器 | `ptt_orchestrator/core/scheduler.py` | 开发中，占位 |
| 黑板状态 | `ptt_orchestrator/core/blackboard.py`、`config/blackboard_policy.yaml` | Mock 阶段 |
| GraphRAG / 动态知识图谱 | 目前以 PTT-DAG、路线模板、Technique Profile、Operator Template 形成结构化知识约束 | 基础数据结构已具备，真正 GraphRAG 检索与动态图更新未落地 |

### PTT-DAG 核心引擎

`models.py` 已定义 PTT-DAG 的基础数据结构：

- `PTTNode`：支持 `Goal`、`Tactic`、`Technique`、`Action` 四级节点。
- `PTTEdge`：支持 `contains`、`depends_on`、`data_flow` 边。
- `PTTDAG`：保存图 ID、路线 ID、节点、边和元数据。
- `OperatorTemplate`：承载 Action 实例化所需的算子模板信息。

`planner.py` 中 `plan_from_route()` 完成四级解耦落地：

```text
User Goal
  -> selected route
  -> route.tactics
  -> selected Technique
  -> candidate Operator Template
  -> Action node
```

DAG 依赖逻辑由两层实现：

- `contains` 边表达 `Goal -> Tactic -> Technique -> Action` 的语义包含关系。
- `depends_on` 边表达 Action 之间的执行依赖，由 route 中的 `execution_dependencies` 自动展开。

`validator.py` 对 DAG 做最终约束：

- `contains` 必须符合合法层级。
- `depends_on` 只能是 `Action -> Action`。
- `depends_on` 子图必须无环。

### 知识约束与解耦机制

`data/route_templates.yaml` 已落地 4 条路线：

- `route_basic_exposure_assessment`：基础暴露面评估，已启用。
- `route_web_service_risk_assessment`：Web 服务风险评估，已启用。
- `route_internal_asset_discovery`：内网资产发现，已启用。
- `route_credential_risk_assessment`：凭据风险检查，高风险路线，默认禁用。

LLM 受限选择体现在三层：

- `config/llm_policy.yaml`：禁止命令生成、Payload 生成、利用步骤、凭据猜测步骤、自由攻击链、新路线、新 Technique、新 Operator、越权扩展。
- `prompts/technique_selection_prompt.md`：要求输出 `selected_techniques_by_tactic`，只允许从选定路线的 Tactic 候选 Technique 中选择。
- `validator.py`：`validate_technique_selection()` 拒绝平铺 `selected_techniques`，拒绝错误 Tactic 候选和未知 Technique。

### 算子库与副作用模型

`data/operator_templates.yaml` 当前封装 15 个算子：

```text
op_host_discovery
op_port_scan
op_service_fingerprint
op_web_title
op_web_header_analysis
op_web_tech_stack
op_tls_certificate
op_cve_lookup
op_config_risk_check
op_asset_type_classification
op_service_role_classification
op_asset_inventory_summary
op_report_summary
op_weak_credential_check
op_default_credential_check
```

已实现 5 个副作用量化字段：

```text
network_noise
service_disruption
credential_exposure
state_change
audit_log_impact
```

`operator_registry.py` 中 `REQUIRED_SIDE_EFFECT_KEYS` 强制每个算子声明完整副作用字段；高危或关键风险算子必须设置人工审批。

## 模块二：PPT 核心代码与日志展示建议

### 展示片段 1：受限规划核心循环

推荐展示：`ptt_orchestrator/core/planner.py` 中 `plan_from_route()` 的 Tactic、Technique、Operator 实例化逻辑。

推荐理由：

- 能证明系统不是让模型自由生成攻击链。
- Technique 必须来自 route 的 `candidate_techniques`。
- Action 必须来自 `technique_operator_mapping.yaml` 和 `operator_templates.yaml`。

可配 PPT 说明：

```text
Planner 只负责从受控路线、Technique 映射和 Operator Template 中实例化 PTT-DAG；
不选择路线、不发明 Technique、不生成命令，安全决策最终交由 Validator。
```

### 展示片段 2：Action 实例化与审批状态

推荐展示：`ptt_orchestrator/core/planner.py` 中 `_build_action_node()`。

推荐理由：

- Action 节点绑定 `operator_id`，来源可追溯。
- Action 写入 `inputs`、`outputs`、`risk_level`、`allowed_tools`、`side_effects`。
- 高风险 Action 自动进入 `waiting_approval`。

### 展示片段 3：Validator 安全闸门

推荐展示：`ptt_orchestrator/core/validator.py` 中 `_validate_action_risk_and_approval()` 与 `_validate_edges()`。

推荐理由：

- 高风险 Action 必须 `requires_human_approval: true`。
- 高风险 Action 必须处于 `waiting_approval`。
- `depends_on` 必须是 Action 之间的依赖。
- 依赖图必须无环。

### 展示片段 4：算子模板结构

推荐展示：`data/operator_templates.yaml` 中 `op_port_scan`。

推荐理由：

- 展示了输入、输出、前置条件、风险等级、副作用、审批需求、可用工具和结果 schema。
- 能体现“算子模板是 Action 的唯一来源”，不是 LLM 临时生成命令。

可放 PPT 的示例结构：

```yaml
operator_id: op_port_scan
name: port_scan
mapped_techniques:
  - port_discovery
required_inputs:
  - host
outputs:
  - open_ports
  - closed_ports
  - filtered_ports
risk_level: medium
side_effects:
  network_noise: medium
  service_disruption: low
  credential_exposure: none
  state_change: none
  audit_log_impact: medium
allowed_tools:
  - nmap_adapter
  - mock_adapter
```

## 模块三：工程难点与代码级解法

### 难点一：抽象渗透意图到 DAG 节点的受控映射

问题：

用户目标通常是自然语言，如果直接让模型规划，容易出现自由攻击链、越权技术、未注册动作或不可审计步骤。

代码级解法：

- `route_selector.py` 只从启用路线中选择 route。
- `planner.py` 只遍历 route 内声明的 Tactic 和候选 Technique。
- `_selected_techniques_by_tactic()` 拒绝平铺 Technique 列表，强制保持 Tactic 分组。
- `_candidate_operator_ids()` 只从 Technique-Operator 映射表取候选算子。

答辩表述：

```text
系统将 LLM 从“自由规划器”降级为“候选集合内的受限选择器”，规划主链路由渗透测试战术模板和程序化验证共同约束。
```

### 难点二：依赖冲突与非法 DAG 边控制

问题：

路线模板描述的是 Technique 之间的逻辑顺序，但真实调度发生在 Action 层；如果直接混用层级边和执行边，容易产生非法依赖或环。

代码级解法：

- `_apply_execution_dependencies()` 将 Technique 依赖展开为 Action `depends_on` 边。
- `_validate_edges()` 强制 `depends_on` 只能是 `Action -> Action`。
- `_find_cycle()` 使用 DFS 检测依赖环。

答辩表述：

```text
系统将语义包含关系和执行依赖关系拆开建模：contains 保证任务层级可解释，depends_on 保证调度顺序可验证。
```

### 难点三：高风险 Action 拦截

问题：

原型中存在凭据风险类模板，但一阶段不能进入自动化执行。

代码级解法：

- `route_credential_risk_assessment` 默认 `enabled: false`。
- 高危算子 `op_weak_credential_check`、`op_default_credential_check` 标记 `risk_level: high` 和 `requires_human_approval: true`。
- `planner.py` 默认拒绝超出风险约束的算子。
- `validator.py` 强制高风险 Action 必须 `waiting_approval`。

答辩表述：

```text
高风险能力在知识模板中可表达，但在运行链路中默认不可自动执行，只能作为审批机制和安全边界的验证对象。
```

## 模块四：下阶段开发缺口诊断

### 缺口一：异构工具语义封装仍处于接口阶段

当前状态：

- `BaseToolAdapter` 仅定义 `supports()`、`build_command()`、`execute()`、`parse_result()`。
- `MockAdapter` 返回模拟结果。
- 真实 `nmap_adapter`、`web_probe_adapter`、`nuclei_adapter` 等只在 `tool_registry.yaml` 中声明，尚未实现。

需要补充的方法：

```text
validate_inputs()
capability_score()
normalize_error()
dry_run()
health_check()
estimate_side_effects()
```

工程依据：

下一阶段应把 Operator 的语义输入输出和真实工具参数之间建立稳定映射，并保留 dry-run 与 scope revalidation，避免从规划直接滑向不可控执行。

### 缺口二：调度器尚未承接 DAG 状态机

当前状态：

- `config/execution_policy.yaml` 已定义 `max_parallel_actions`、`ready_status`、`terminal_statuses`、`dependency_success_status`。
- `ptt_orchestrator/core/scheduler.py` 当前仍是占位，`ready_actions()` 返回空列表。

需要实现：

```text
select_ready_actions(dag, execution_policy)
respect_depends_on_status()
skip_waiting_approval()
enforce_max_parallel_actions()
emit_scheduler_events()
```

工程依据：

调度器应只消费已经通过 `validate_ptt_dag()` 的 DAG，且只调度 `ready` Action；`waiting_approval`、`failed`、`skipped` 等终态必须被明确排除。

### 缺口三：目标黑板状态同步尚未落地

当前状态：

- `blackboard.py` 只是内存字段容器。
- `blackboard_policy.yaml` 已定义资产、服务、发现、Action 结果、事件的命名空间和合并规则。
- 尚未实现原子更新、并发锁、版本号、冲突合并、敏感字段脱敏。

需要补充的方法：

```text
apply_action_result()
merge_asset()
merge_service()
append_finding()
append_event()
redact_sensitive_fields()
snapshot()
```

并发设计缺口：

- 缺少 Action 结果回填的互斥锁。
- 缺少基于版本号的乐观并发控制。
- 缺少失败结果与成功结果的覆盖规则执行。
- 缺少事件时间戳与 action_id 强制校验。

工程依据：

7-8 月应重点实现“目标黑板状态同步”，使每个 Action 的结构化结果能稳定回填到 assets、services、findings、action_results 和 events，从而支撑 GraphRAG 式上下文更新和后续自适应决策。

## 答辩建议表述

建议避免表述：

```text
模型自主规划渗透路径
模型生成攻击链
模型微调
自动化漏洞利用
自动执行高危操作
```

建议采用表述：

```text
安全战术模板驱动的受限任务规划
基于 PTT-DAG 的可追溯规划与调度前验证
LLM 在候选 Technique 集合内进行受限选择
Operator Template 约束 Action 来源、风险和副作用
Validator 作为下游调度前的程序化安全闸门
当前阶段聚焦任务规划原型，不涉及高风险实战自动化执行
```
