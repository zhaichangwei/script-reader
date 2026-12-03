# 架构与模块

> 原则：能跑通的最简结构优先，不过度抽象。复杂了再拆，不预先分层。

---

## 1. 架构总览

```
┌─────────────────────────────────────────────┐
│ 前端 React + Vite                            │
│  ├─ EditorPanel   Monaco 代码编辑器          │
│  ├─ FlowPanel     Mermaid 流程图             │
│  ├─ StepPanel     讲解卡片 / 问题清单 / diff │
│  └─ TopBar        语言 / 模型 / 操作入口     │
└────────────────────┬────────────────────────┘
                     │ HTTP + SSE（流式讲解）
┌────────────────────▼────────────────────────┐
│ 后端 FastAPI（单进程）                       │
│  ├─ parser.py    解析 → 步骤树               │
│  ├─ rules.py     冗余检测 + 风险扫描         │
│  ├─ llm.py       模型调用 / 提示词 / 流式    │
│  └─ main.py      路由与编排                  │
└─────────────────────────────────────────────┘
```

**只有三块核心逻辑**：解析、规则、LLM。路由层做编排，不放业务。

---

## 2. 模块职责

### parser.py — 解析

输入源码和语言，输出步骤树（见 [数据模型](data-model.md)）。

```python
class BaseParser(ABC):
    @abstractmethod
    def parse(self, code: str) -> StepTree: ...
```

按语言路由：

| 语言 | 实现 | 阶段 |
|---|---|---|
| Python | `ast` + `asttokens` | 首发（若选 Python） |
| Shell | `tree-sitter` + `tree-sitter-bash` | M3 |
| SQL | `sqlglot` | M3 |

**必须提取**：节点类型、精确行列范围、变量读写集、副作用、控制流边。

**解析失败**：返回明确错误行号。**禁止**解析失败后静默降级成「把全文丢给 LLM 猜」——那会让讲解失去代码行对应能力。

### rules.py — 规则检测

确定性分析，**不调 LLM**。

```python
def detect(code: str, tree: StepTree) -> list[Issue]: ...
def scan_risks(code: str, tree: StepTree) -> list[RiskFlag]: ...
```

首发规则集（Python 示例）：

| 规则 | 检测内容 |
|---|---|
| 重复代码块 | 标准化后比对的重复语句块 |
| 未使用导入 | import 后全文未引用 |
| 未使用变量 | 赋值后未读取 |
| 死代码 | return/raise 之后不可达 |
| 条件简化 | 恒真/恒假、重复条件 |

风险扫描规则见 [优化安全策略](optimization-safety.md)。

### llm.py — 模型调用

```python
def stream_explain(step: StepNode, ctx: StepContext) -> Iterator[str]: ...
def generate_patch(issue: Issue, ctx: StepContext) -> str: ...
def generate_script(requirement: str, lang: str) -> Iterator[str]: ...
```

要求：
- 提示词集中在本模块，不散落业务代码
- 记录每次调用的 token 数与耗时
- 支持超时、重试、中途停止
- 后端可切换 Ollama / OpenAI 兼容接口

详见 [LLM 策略与提示词](llm-strategy.md)。

### main.py — 路由与编排

只做：参数校验 → 调模块 → 组装响应。不写业务逻辑。

---

## 3. 目录结构

```
script-reader/
├── README.md
├── docs/                      # 设计文档
├── frontend/
│   ├── src/
│   │   ├── components/
│   │   │   ├── EditorPanel.tsx
│   │   │   ├── FlowPanel.tsx
│   │   │   ├── StepPanel.tsx
│   │   │   └── DiffView.tsx
│   │   ├── hooks/useSSE.ts
│   │   ├── api.ts
│   │   └── App.tsx
│   ├── package.json
│   └── vite.config.ts
├── backend/
│   ├── main.py                # 路由
│   ├── parser.py              # 解析（多语言）
│   ├── rules.py               # 冗余检测 + 风险扫描
│   ├── llm.py                 # 模型调用与提示词
│   ├── models.py              # 数据结构
│   └── requirements.txt
├── samples/                   # 测试样例脚本
│   ├── python/
│   ├── shell/
│   └── sql/
└── tests/
```

**刻意保持扁平**。等某个模块超过 500 行再考虑拆包。

---

## 4. 扩展方式

| 需求 | 怎么做 |
|---|---|
| 加语言 | 实现 `BaseParser` 子类，注册到路由表。不动其他模块 |
| 换模型 | 改 `llm.py` 的配置，不动业务代码 |
| 加检测规则 | 在 `rules.py` 加函数，输出统一 `Issue` |
| 换前端 | API 契约稳定即可整体替换 |

---

## 5. 依赖

| 依赖 | 用途 |
|---|---|
| Python ≥ 3.11 | 后端 |
| FastAPI + uvicorn | API 服务 |
| asttokens | Python 精确行列号 |
| tree-sitter + tree-sitter-bash | Shell 解析（M3） |
| sqlglot | SQL 解析（M3） |
| ollama | 本地模型 |
| React ≥ 18 / Vite | 前端 |
| Monaco Editor | 代码编辑 |
| Mermaid | 流程图 |

---

## 6. 明确的取舍

| 取舍 | 选择 | 代价 |
|---|---|---|
| 后端 Python | 解析生态最全 | 前后端跨语言 |
| 单进程不分层 | 开发快、好维护 | 规模大了要重构 |
| 本地 Web 非桌面 | 零安装、调试快 | 需启动服务 |
| 不做数据库 | 单用户本地工具无此需求 | 历史记录只存浏览器 |
