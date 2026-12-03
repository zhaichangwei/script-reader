# 接口设计

> 前后端契约骨架。细节随实现迭代，此处定主要端点与约定。

---

## 1. 端点总览

| 方法 | 路径 | 用途 | 返回 |
|---|---|---|---|
| POST | `/api/parse` | 解析为步骤树 | StepTree |
| POST | `/api/explain` | 逐步讲解 | SSE 流 |
| POST | `/api/detect` | 冗余检测 + 风险扫描 | Issue[] + RiskFlag[] |
| POST | `/api/optimize` | 生成优化 patch | Patch[] + DiffEntry[] |
| POST | `/api/generate` | 按需求生成脚本（P1） | SSE 流 |
| GET | `/api/health` | 健康检查与能力探测 | ServerInfo |

---

## 2. 通用约定

### 语言标识

`python` / `shell` / `sql` / `auto`。`auto` 时后端推断，响应中给出确定语言。

### 错误响应

```json
{
  "error": {
    "code": "PARSE_ERROR",
    "message": "第 12 行语法错误",
    "details": { "line": 12, "column": 5 }
  }
}
```

| code | HTTP | 含义 |
|---|---|---|
| `PARSE_ERROR` | 400 | 语法解析失败 |
| `UNSUPPORTED_LANG` | 400 | 不支持的语言 |
| `INVALID_REQUEST` | 400 | 参数校验失败 |
| `PATCH_CONFLICT` | 409 | 改动区间冲突 |
| `LLM_UNAVAILABLE` | 503 | 模型服务不可用 |
| `INTERNAL_ERROR` | 500 | 未预期错误 |

---

## 3. 端点说明

### POST /api/parse

```json
// 请求
{ "code": "...", "language": "python" }

// 响应
{
  "language": "python",
  "line_count": 42,
  "tree": { "root_id": "step_000", "steps": [...], "flow_edges": [...] }
}
```

解析失败返回 400，details 带行列号。

### POST /api/explain（SSE）

```json
{
  "code": "...",
  "language": "python",
  "tree": { "...": "可选，前端已有则复用" },
  "detail_level": "standard",
  "step_ids": ["step_001"]
}
```

`detail_level`：`brief` / `standard` / `deep`

### POST /api/detect

```json
{ "code": "...", "language": "python", "tree": { "...": "可选" } }
```

返回问题列表与风险标记，每项带 `code_range`、`severity`、`confidence`、`suggestion`。

### POST /api/optimize

```json
{
  "code": "...",
  "language": "python",
  "tree": { "...": "可选" },
  "issue_ids": ["iss_001"]
}
```

不传 `issue_ids` 时默认处理全部 `auto_fixable` 且 severity ≤ medium 的问题。

返回 `new_code`、`diff`、`patches`（含每处改动理由）。patch 区间冲突返回 409。

### POST /api/generate（P1）

```json
{ "requirement": "遍历目录删除 7 天前的日志", "language": "python" }
```

SSE 返回代码与讲解。生成代码同样过风险扫描。

### GET /api/health

```json
{
  "status": "ok",
  "languages": ["python"],
  "llm": { "backend": "ollama", "model": "qwen3-coder:30b-a3b", "available": true }
}
```

前端启动时调用，据此禁用未实现的功能入口。

---

## 4. SSE 事件

| 事件 | 时机 | data |
|---|---|---|
| `step_start` | 步骤开始 | `{step_id, code_range}` |
| `token` | 增量文本 | `{step_id, text}` |
| `step_done` | 步骤完成 | `{step_id, summary, risk_flags}` |
| `warning` | 中途告警 | `{level, message}` |
| `done` | 全部完成 | `{total_steps, tokens_used, elapsed_ms}` |
| `error` | 失败 | 错误对象 |

前端用原生 `EventSource` 接收，自行处理最多 2 次重连与 50ms 节流渲染（避免每个 token 都操作 DOM）。

---

## 5. 版本策略

- 目前未版本化，MVP 阶段允许破坏性变更
- 对外发布后引入 `/api/v1` 前缀，新增字段保持向后兼容
