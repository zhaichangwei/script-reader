# 架构与模块

> 原则：能跑通的最简结构优先，不过度抽象。复杂了再拆，不预先分层。

---

## 1. 架构总览

```
┌─────────────────────────────────────────────┐
│ 前端：单个 index.html + 原生 JS              │
│  （无框架、无构建步骤，CDN 引入库）           │
│  ├─ CodeMirror   代码高亮与编辑（CDN）        │
│  ├─ Mermaid      流程图（CDN）               │
│  └─ 原生 JS      卡片渲染 / 事件 / fetch     │
└────────────────────┬────────────────────────┘
                     │ HTTP + SSE（流式讲解）
┌────────────────────▼────────────────────────┐
│ 后端 FastAPI（单进程）                       │
│  ├─ parser.py    解析 → 步骤树               │
│  ├─ rules.py     冗余检测 + 风险扫描         │
│  ├─ llm.py       模型调用 / 提示词 / 流式    │
│  └─ app.py       路由 + 托管 index.html      │
└─────────────────────────────────────────────┘
```

**只有三块核心逻辑**：解析、规则、LLM。路由层做编排，不放业务。

**个人工具原则**：不引入前端框架、不需要 Node.js、不需要构建。后端启动后直接服务那个 HTML 文件，浏览器打开即用。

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
├── docs/                  # 设计文档
├── app.py                 # FastAPI 路由 + 托管 index.html
├── parser.py              # 解析（多语言）
├── rules.py               # 冗余检测 + 风险扫描
├── llm.py                 # 模型调用与提示词
├── models.py              # 数据结构
├── requirements.txt
├── static/
│   └── index.html         # 全部前端（HTML + CSS + 原生 JS）
├── samples/               # 测试样例脚本
│   ├── python/
│   ├── shell/
│   └── sql/
└── tests/
```

**总共 4 个 Python 文件 + 1 个 HTML 文件**。等某个模块超过 500 行再考虑拆。

**启动方式**：`pip install -r requirements.txt` → `python app.py` → 浏览器打开 `http://localhost:8000`。不需要 npm、不需要构建。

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

### Python（pip 安装）

| 依赖 | 用途 |
|---|---|
| Python ≥ 3.11 | 运行环境 |
| FastAPI + uvicorn | API 服务 + 托管前端 |
| asttokens | Python 精确行列号 |
| tree-sitter + tree-sitter-bash | Shell 解析（M3） |
| sqlglot | SQL 解析（M3） |
| requests / httpx | 调 Ollama 与云端接口 |

标准库直接用：`ast`（解析）、`difflib`（diff）、`json`、`re`。

### 前端（CDN 引入，无需安装）

| 库 | 用途 |
|---|---|
| CodeMirror | 代码高亮与编辑 |
| Mermaid | 流程图渲染 |

**不需要**：Node.js、npm、React、Vite、TypeScript、构建工具、数据库。

**外部依赖**：Ollama（本地模型运行时，需单独安装并拉取模型）。

---

## 6. 明确的取舍

| 取舍 | 选择 | 代价 |
|---|---|---|
| 主语言 Python | 解析生态最全，标准库覆盖 ast/difflib | 前端要用 JS（但量很小） |
| 前端不用框架 | 零构建、零依赖管理、维护成本最低 | 界面复杂后需手写 DOM 操作 |
| 单进程不分层 | 开发快、好维护 | 规模大了要重构 |
| 本地 Web 非桌面 | 零安装、调试快 | 需启动服务 |
| 不做数据库 | 个人工具无此需求 | 历史记录只存浏览器 |

**如果以后界面真的复杂了**（比如加多标签、项目管理），再考虑前端框架。现在不提前付这个成本。
