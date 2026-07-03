# 第三部分开发文档：基于 ATT&CK 战术路线模板的 PTT-DAG 任务解耦机制

## 1. 本部分定位

本部分说明 PTT-DAG 任务规划如何受 ATT&CK 战术路线模板约束。

系统不允许大模型自由生成攻击链，而是先提供固定路线模板，再让大模型在候选 Tactic 和 Technique 内做受限选择，最后由程序校验器生成合法 PTT-DAG。

本部分只保留三条路线：

- Web 渗透路线一：探测到 Web 初始访问；
- Web 渗透路线二：登录面到有效账号；
- 后渗透路线：提权到横向移动。

## 2. 设计原则

- Tactic 必须使用 MITRE ATT&CK 官方 Tactic 编号和英文名称；
- Technique 必须使用 MITRE ATT&CK 官方 Technique 或 Sub-technique 编号；
- 本地算子只能出现在 Operator 层，不允许伪造成 Tactic 或 Technique；
- LLM 只能从选定路线的候选 Technique 中选择；
- 高风险路线默认禁用，必须经过人工审批；
- 模板、提示词、映射表和校验规则必须使用同一套 ATT&CK 编号体系。

## 3. 路线总览

```mermaid
flowchart TB
  subgraph R1["Web 渗透路线一：探测到 Web 初始访问"]
    R1_TA0043["侦察<br/>TA0043 Reconnaissance"]
    R1_T1595["主动扫描<br/>T1595 Active Scanning"]
    R1_T1595_002["漏洞扫描<br/>T1595.002 Vulnerability Scanning"]
    R1_TA0001["初始访问<br/>TA0001 Initial Access"]
    R1_T1190["利用面向公众的应用<br/>T1190 Exploit Public-Facing Application"]
    R1_TA0002["执行<br/>TA0002 Execution"]
    R1_T1059["命令与脚本解释器<br/>T1059 Command and Scripting Interpreter"]

    R1_TA0043 --> R1_T1595
    R1_T1595 --> R1_T1595_002
    R1_T1595_002 --> R1_TA0001
    R1_TA0001 --> R1_T1190
    R1_T1190 --> R1_TA0002
    R1_TA0002 --> R1_T1059
  end

  subgraph R2["Web 渗透路线二：登录面到有效账号"]
    R2_TA0043["侦察<br/>TA0043 Reconnaissance"]
    R2_T1595["主动扫描<br/>T1595 Active Scanning"]
    R2_T1595_003["字典扫描<br/>T1595.003 Wordlist Scanning"]
    R2_TA0006["凭据访问<br/>TA0006 Credential Access"]
    R2_T1110["暴力破解<br/>T1110 Brute Force"]
    R2_T1110_001["密码猜测<br/>T1110.001 Password Guessing"]
    R2_TA0001["初始访问<br/>TA0001 Initial Access"]
    R2_T1078["有效账号<br/>T1078 Valid Accounts"]

    R2_TA0043 --> R2_T1595
    R2_T1595 --> R2_T1595_003
    R2_T1595_003 --> R2_TA0006
    R2_TA0006 --> R2_T1110
    R2_T1110 --> R2_T1110_001
    R2_T1110_001 --> R2_TA0001
    R2_TA0001 --> R2_T1078
  end

  subgraph R3["后渗透路线：提权到横向移动"]
    R3_TA0004["权限提升<br/>TA0004 Privilege Escalation"]
    R3_T1068["利用漏洞提权<br/>T1068 Exploitation for Privilege Escalation"]
    R3_TA0006["凭据访问<br/>TA0006 Credential Access"]
    R3_T1003["操作系统凭据转储<br/>T1003 OS Credential Dumping"]
    R3_T1003_001["LSASS 内存<br/>T1003.001 LSASS Memory"]
    R3_TA0008["横向移动<br/>TA0008 Lateral Movement"]
    R3_T1021["远程服务<br/>T1021 Remote Services"]
    R3_T1021_001["远程桌面协议<br/>T1021.001 Remote Desktop Protocol"]

    R3_TA0004 --> R3_T1068
    R3_T1068 --> R3_TA0006
    R3_TA0006 --> R3_T1003
    R3_T1003 --> R3_T1003_001
    R3_T1003_001 --> R3_TA0008
    R3_TA0008 --> R3_T1021
    R3_T1021 --> R3_T1021_001
  end

  classDef tactic fill:#bbdefb,stroke:#1565c0,stroke-width:1px,color:#0d1b2a;
  classDef technique fill:#c8e6c9,stroke:#2e7d32,stroke-width:1px,color:#0d1b2a;

  class R1_TA0043,R1_TA0001,R1_TA0002,R2_TA0043,R2_TA0006,R2_TA0001,R3_TA0004,R3_TA0006,R3_TA0008 tactic;
  class R1_T1595,R1_T1595_002,R1_T1190,R1_T1059,R2_T1595,R2_T1595_003,R2_T1110,R2_T1110_001,R2_T1078,R3_T1068,R3_T1003,R3_T1003_001,R3_T1021,R3_T1021_001 technique;

  R1 ~~~ R2
  R2 ~~~ R3
```

## 4. 路线节点清单

| 路线 | 层级 | 中文名称 | ATT&CK 编号与名称 |
|---|---|---|---|
| Web 渗透路线一 | Tactic | 侦察 | TA0043 Reconnaissance |
| Web 渗透路线一 | Technique | 主动扫描 | T1595 |
| Web 渗透路线一 | Technique | 漏洞扫描 | T1595.002 |
| Web 渗透路线一 | Tactic | 初始访问 | TA0001 Initial Access |
| Web 渗透路线一 | Technique | 利用公网应用 | T1190 |
| Web 渗透路线一 | Tactic | 执行 | TA0002 Execution |
| Web 渗透路线二 | Tactic | 侦察 | TA0043 Reconnaissance |
| Web 渗透路线二 | Technique | 主动扫描 | T1595 |
| Web 渗透路线二 | Tactic | 凭据访问 | TA0006 Credential Access |
| Web 渗透路线二 | Technique | 暴力破解 | T1110 |
| Web 渗透路线二 | Tactic | 初始访问 | TA0001 Initial Access |
| Web 渗透路线二 | Technique | 有效账号 | T1078 |
| 后渗透路线 | Tactic | 权限提升 | TA0004 Privilege Escalation |
| 后渗透路线 | Technique | 利用提权漏洞 | T1068 |
| 后渗透路线 | Tactic | 凭据访问 | TA0006 Credential Access |
| 后渗透路线 | Technique | LSASS 内存凭据转储 | T1003.001 |
| 后渗透路线 | Tactic | 横向移动 | TA0008 Lateral Movement |
| 后渗透路线 | Technique | 远程服务 | T1021 |

## 5. 路线模板 YAML

```yaml
routes:
  - route_id: route_web_probe_to_initial_access
    name: web_probe_to_initial_access
    display_name: Web 渗透路线一：探测到 Web 初始访问
    enabled: false
    risk_level: high
    route_type: web_pentest
    tactics:
      - tactic_id: TA0043
        name: Reconnaissance
        candidate_techniques:
          - T1595
          - T1595.002
      - tactic_id: TA0001
        name: Initial Access
        candidate_techniques:
          - T1190
      - tactic_id: TA0002
        name: Execution
        candidate_techniques: []
    execution_dependencies:
      - from: T1595
        to: T1595.002
      - from: T1595.002
        to: T1190
    safety_constraints:
      max_risk_level: high
      allow_high_risk: false
      requires_human_approval: true
      auto_execute_allowed: false

  - route_id: route_web_login_to_valid_accounts
    name: web_login_to_valid_accounts
    display_name: Web 渗透路线二：登录面到有效账号
    enabled: false
    risk_level: high
    route_type: web_pentest
    tactics:
      - tactic_id: TA0043
        name: Reconnaissance
        candidate_techniques:
          - T1595
      - tactic_id: TA0006
        name: Credential Access
        candidate_techniques:
          - T1110
      - tactic_id: TA0001
        name: Initial Access
        candidate_techniques:
          - T1078
    execution_dependencies:
      - from: T1595
        to: T1110
      - from: T1110
        to: T1078
    safety_constraints:
      max_risk_level: high
      allow_high_risk: false
      requires_human_approval: true
      auto_execute_allowed: false

  - route_id: route_post_exploitation_lateral_movement
    name: post_exploitation_lateral_movement
    display_name: 后渗透路线：提权到横向移动
    enabled: false
    risk_level: high
    route_type: post_exploitation
    tactics:
      - tactic_id: TA0004
        name: Privilege Escalation
        candidate_techniques:
          - T1068
      - tactic_id: TA0006
        name: Credential Access
        candidate_techniques:
          - T1003.001
      - tactic_id: TA0008
        name: Lateral Movement
        candidate_techniques:
          - T1021
    execution_dependencies:
      - from: T1068
        to: T1003.001
      - from: T1003.001
        to: T1021
    safety_constraints:
      max_risk_level: high
      allow_high_risk: false
      requires_human_approval: true
      auto_execute_allowed: false
```

## 6. Technique 到 Operator 映射

```yaml
techniques:
  T1595:
    attack_name: Active Scanning
    candidate_operators:
      - op_host_discovery
      - op_port_scan

  T1595.002:
    attack_name: Vulnerability Scanning
    candidate_operators:
      - op_web_vulnerability_scan_placeholder

  T1190:
    attack_name: Exploit Public-Facing Application
    candidate_operators:
      - op_public_facing_app_exploit_placeholder

  T1110:
    attack_name: Brute Force
    candidate_operators:
      - op_web_login_bruteforce_placeholder

  T1078:
    attack_name: Valid Accounts
    candidate_operators:
      - op_valid_account_access_placeholder

  T1068:
    attack_name: Exploitation for Privilege Escalation
    candidate_operators:
      - op_privilege_escalation_placeholder

  T1003.001:
    attack_name: "OS Credential Dumping: LSASS Memory"
    candidate_operators:
      - op_mimikatz_lsass_dump_placeholder

  T1021:
    attack_name: Remote Services
    candidate_operators:
      - op_remote_services_placeholder
```

映射约束：

- 每个路线候选 Technique 必须存在于映射表；
- 每个 Technique 至少映射一个 Operator；
- Operator 必须存在于原子算子模板库；
- 高风险 Operator 必须设置 `requires_human_approval: true`；
- 占位 Operator 只表达规划能力，不包含命令、Payload 或真实利用步骤。

## 7. 任务解耦流程

### Step 1：目标解析

```json
{
  "intent": "web_exposure_or_rce_assessment",
  "scope": ["192.168.56.10"],
  "expected_outputs": ["attack_route", "selected_techniques", "approval_points"],
  "risk_boundary": "high"
}
```

### Step 2：路线匹配

```text
web_exposure_or_rce_assessment -> route_web_probe_to_initial_access
web_login_surface_assessment -> route_web_login_to_valid_accounts
post_exploitation_assessment -> route_post_exploitation_lateral_movement
```

### Step 3：候选 Technique 选择

以 `route_web_probe_to_initial_access` 为例：

```json
{
  "selected_route": "route_web_probe_to_initial_access",
  "candidate_techniques_by_tactic": [
    {
      "tactic_id": "TA0043",
      "candidate_techniques": ["T1595", "T1595.002"]
    },
    {
      "tactic_id": "TA0001",
      "candidate_techniques": ["T1190"]
    }
  ]
}
```

LLM 输出必须保持 Tactic 分组：

```json
{
  "selected_techniques_by_tactic": [
    {
      "tactic_id": "TA0043",
      "selected_techniques": ["T1595", "T1595.002"],
      "requires_human_approval": false
    },
    {
      "tactic_id": "TA0001",
      "selected_techniques": ["T1190"],
      "requires_human_approval": true
    }
  ],
  "overall_reasoning_summary": "选择 Web 渗透路线一，仅输出 ATT&CK Technique 选择，不生成命令或工具参数。"
}
```

### Step 4：Action 实例化

```text
T1595 -> op_host_discovery, op_port_scan
T1595.002 -> op_web_vulnerability_scan_placeholder
T1190 -> op_public_facing_app_exploit_placeholder
```

生成的 Action DAG 示例：

```text
act-host-discovery-001
  -> act-port-scan-001
  -> act-web-vulnerability-scan-001
  -> act-public-facing-app-exploit-placeholder-001
```

## 8. 校验规则

校验器至少检查：

1. `route_id` 是否存在；
2. 路线是否处于允许范围内；
3. Tactic ID 是否为 ATT&CK 官方编号；
4. Technique ID 是否为 ATT&CK 官方编号；
5. Technique 是否属于对应 Tactic 的候选集合；
6. Technique 是否能映射到合法 Operator；
7. 高风险节点是否设置人工审批；
8. `execution_dependencies` 是否只引用路线候选 Technique；
9. Action DAG 是否无环；
10. 输出中是否包含命令、Payload、真实利用步骤或未授权目标。

## 9. LLM 提示词约束

LLM 必须遵守：

- 不允许新增路线；
- 不允许新增 Tactic；
- 不允许新增 Technique；
- 不允许新增 Operator；
- 不允许输出命令、Payload、漏洞利用步骤或工具参数；
- 只能输出 `selected_techniques_by_tactic`；
- 高风险 Technique 必须标记 `requires_human_approval: true`。

输出格式：

```json
{
  "selected_techniques_by_tactic": [
    {
      "tactic_id": "",
      "selected_techniques": [],
      "requires_human_approval": true
    }
  ],
  "overall_reasoning_summary": ""
}
```

## 10. 交付物

本部分交付物包括：

- 2 条 Web 渗透路线模板；
- 1 条后渗透路线模板；
- ATT&CK Tactic/Technique 编号对齐表；
- Technique 到 Operator 映射规则；
- 路线选择与 Technique 选择流程；
- PTT-DAG Action 实例化示例；
- 程序化校验规则；
- LLM 输出约束说明。
