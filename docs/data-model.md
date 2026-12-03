# 数据模型

> 全系统围绕「步骤树」流转。所有讲解、问题、改动都必须带代码位置，没有位置信息的结论不上界面。

---

## 1. 模型全景

```
SourceCode
    │ parser.parse()
    ▼
StepTree ──> StepNode[] ──> CodeRange / SideEffect / RiskFlag
    │
    ├─ llm.stream_explain() ──> StepExplain[]
    ├─ rules.detect()       ──> Issue[]
    └─ llm.generate_patch() ──> Patch[] ──> DiffEntry[]
```

---

## 2. 核心结构

### CodeRange

一切可追溯的基础。

```python
@dataclass
class CodeRange:
    start_line: int      # 1-based
    end_line: int
    start_col: int = 0
    end_col: int = 0

    def contains(self, line: int) -> bool:
        return self.start_line <= line <= self.end_line
```

**约束**：讲解、问题、改动、风险提示都必须带 CodeRange，前端据此高亮。

### StepNode

产品的核心抽象。

```python
@dataclass
class StepNode:
    id: str                       # "step_001"
    type: StepType
    code_range: CodeRange
    code: str                     # 原始代码片段
    children_ids: list[str]
    deps: list[str]               # 依赖的前置步骤
    vars_in: list[str]
    vars_out: list[str]
    side_effects: list[SideEffect]
    risk_flags: list[RiskFlag]
    summary: str | None = None    # LLM 讲解后填充
```

### StepType

```python
class StepType(str, Enum):
    MODULE = "module"
    FUNCTION_DEF = "function"
    CLASS_DEF = "class"
    ASSIGN = "assign"
    BRANCH = "branch"
    LOOP = "loop"
    CALL = "call"
    IMPORT = "import"
    RETURN = "return"
    RAISE = "raise"
    TRY = "try"
    IO = "io"
    SQL_QUERY = "sql_query"     # SQL 语句（已接入 sqlglot）
    SHELL_CMD = "shell_cmd"     # Shell 命令（已接入 tree-sitter）
    OTHER = "other"
```

### SideEffect

讲解时最重要的信息之一——「这段代码动了什么」。

```python
@dataclass
class SideEffect:
    kind: Literal[
        "file_read", "file_write", "file_delete",
        "network", "db_read", "db_write",
        "system_cmd", "env_modify",
    ]
    target: str                 # 文件名 / URL / 表名 / 命令
    description: str
    code_range: CodeRange
```

### RiskFlag

```python
@dataclass
class RiskFlag:
    kind: Literal[
        "irreversible",     # 删除、覆盖等不可逆
        "privilege",        # sudo、chmod
        "injection",        # 拼接 SQL / 命令
        "external_input",   # 依赖外部输入
        "resource",         # 无限制循环、全表查询
    ]
    severity: Literal["high", "medium", "low"]
    reason: str
    code_range: CodeRange
    confirmed: bool = False     # 用户是否已确认
```

### StepTree

```python
@dataclass
class StepTree:
    language: str
    root_id: str
    steps: dict[str, StepNode]
    flow_edges: list[FlowEdge]
    source_hash: str            # 源码哈希，校验一致性

    def walk(self) -> Iterator[StepNode]: ...
    def context_for(self, step_id: str) -> StepContext: ...
```

**source_hash 用途**：前端回传 tree 时校验与当前代码是否一致，不一致则强制重新解析，防止讲解对应到旧代码。

### FlowEdge

```python
@dataclass
class FlowEdge:
    from_id: str
    to_id: str
    label: str    # next / true / false / loop / return
```

转 Mermaid：

```
flowchart TD
  step_001["导入模块"] --> step_002["定义 main()"]
  step_002 -->|true| step_003["调用 foo()"]
  step_002 -->|false| step_004["返回"]
```

节点标签优先用 summary 短版（≤12 字），无 summary 用类型中文名。超过 30 节点默认折叠子流程。

---

## 3. 优化相关

### Issue

```python
@dataclass
class Issue:
    id: str
    rule_id: str
    severity: Literal["high", "medium", "low"]
    confidence: Literal["high", "low"]   # 规则确定 / 启发式
    step_ids: list[str]
    code_range: CodeRange
    title: str
    detail: str
    suggestion: str
    auto_fixable: bool
```

`confidence` 与 `severity` 分开：死代码是 high confidence + low severity；「函数过长」是 low confidence + medium severity。前端据此决定是否默认勾选。

### Patch / DiffEntry

```python
@dataclass
class Patch:
    issue_id: str
    code_range: CodeRange
    new_code: str
    reason: str
    risk: Literal["high", "medium", "low"]

@dataclass
class DiffEntry:
    op: Literal["add", "remove", "replace"]
    start_line: int
    end_line: int
    old: str
    new: str
```

**Patch 应用规则**：
1. 按 `start_line` 倒序应用，避免行号偏移
2. 区间重叠则拒绝并返回冲突
3. 应用后重新解析新代码确认语法有效——语法无效的结果不返回

---

## 4. LLM 上下文

### StepContext

喂给模型的**最小上下文**，控制 token。

```python
@dataclass
class StepContext:
    current_code: str
    parent_signature: str       # 所在函数/类签名
    dep_summaries: list[str]    # 直接依赖步骤的摘要
    vars_in: list[str]
    vars_out: list[str]
    side_effects: list[str]
```

绝不把全文塞进每一步的提示词。

### StepExplain

```python
@dataclass
class StepExplain:
    step_id: str
    text: str
    code_range: CodeRange
    risk_flags: list[RiskFlag]
```

---

## 5. 前端状态

前端是原生 JS，状态就是一个全局对象：

```javascript
const state = {
  code: '',
  language: 'python',
  view: 'read',              // read | optimize | write
  tree: null,
  explains: {},              // stepId -> StepExplain
  issues: [],
  selectedIssues: [],
  patches: [],
  diff: [],
  activeStepId: null,
  streaming: false,
  llmConfig: { backend: 'local', model: 'qwen3-coder:30b-a3b' },
};
```

配合几个渲染函数（`renderSteps()`、`renderFlow()`、`renderDiff()`），状态变了手动调对应渲染。不引入响应式框架。

---

## 6. 持久化

**不用数据库**。单用户本地工具，无并发无共享需求。

- 浏览器 localStorage 存最近 5 份脚本与设置
- 导出写 Markdown / 代码文件

---

## 7. 演进

| 阶段 | 变化 |
|---|---|
| M0-M2 | 上述结构落地 |
| M3 | StepType 增加 shell/sql 类型，SideEffect 扩展 |
| M4 | 增加 Session（多轮对话上下文） |
| P2 | 增加 VerifyReport（可选沙箱验证） |

新增字段一律可选，保证向后兼容。
