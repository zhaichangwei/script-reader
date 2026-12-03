# 测试策略

> 样例即验收标准。优先保确定性逻辑（解析、规则、风险扫描），模型输出用人工抽检。

---

## 1. 测试分层

| 层 | 对象 | 工具 | 优先级 |
|---|---|---|---|
| 单元测试 | 解析器、规则检测、风险扫描、Patch 应用 | pytest | 高 |
| 集成测试 | API 端到端 | pytest + httpx | 高 |
| 前端交互 | 卡片定位、diff 操作、流式渲染 | 手动测试为主 | 中 |
| 模型输出评测 | 讲解质量、重写质量 | 样例集人工抽检 | 中 |
| 沙箱验证测试 | 输出比对、级别判定 | pytest | P2 |

成本有限时保前两项。

---

## 2. 解析器测试

每类至少 2 个样例，覆盖正常与边界。

| 用例 | 代码特征 | 期望 |
|---|---|---|
| 简单脚本 | 赋值 + 打印 | 正确的步骤类型 |
| 函数定义 | 带参数、return | function 节点 + 子步骤 |
| 条件分支 | if/elif/else | branch 节点 + true/false 边 |
| 循环 | for + break/continue | loop 节点 + 子步骤 |
| 嵌套 | 函数内循环内条件 | 正确 children_ids 层级 |
| 异常处理 | try/except/finally | try 节点 + 分支 |
| 副作用 | open() / requests.get() | side_effects 正确标注 |
| 行列号 | 多行嵌套 | code_range 与源码一致 |
| 语法错误 | 缺冒号 | PARSE_ERROR + 行号 |

Shell / SQL 接入时各自补齐同类用例。

---

## 3. 规则检测测试

| 规则 | 正例（应检出） | 反例（不应检出） |
|---|---|---|
| 重复块 | 两段相同语句块 | 结构不同的相似代码 |
| 未用导入 | import 后全文未用 | import 后用于属性访问 |
| 未用变量 | 赋值后未读取 | 赋值后被使用 |
| 死代码 | return 后的语句 | 条件分支内的 return |
| 条件简化 | `if True:` / `if x == x` | `if x > 0` |

**重点测反例**——误报比漏报更毁体验。

---

## 4. 风险扫描测试

| 代码 | 期望 |
|---|---|
| `rm -rf $VAR` | high / irreversible |
| `os.system("ping " + host)` | high / injection |
| 无 WHERE 的 UPDATE | high / irreversible |
| `except:` | medium |
| `def f(x=[])` | medium |
| 正常文件读取 | 不误报 |

---

## 5. Patch 应用测试

| 场景 | 期望 |
|---|---|
| 单个 patch | 正确替换 |
| 多个不重叠 patch | 倒序应用后全部正确 |
| 区间重叠 | 返回冲突，不静默应用 |
| 生成代码语法无效 | 丢弃并提示 |
| 应用后重解析 | 语法有效才返回 |

---

## 6. 模型输出评测

不追求自动化，用样例集人工抽检。

| 维度 | 标准 |
|---|---|
| 讲解准确性 | 说对代码在做什么（对照解析结果） |
| 副作用覆盖 | 有副作用时提到 |
| 风险提醒 | 有风险标记时提醒 |
| 简洁度 | 3-5 句，无废话 |
| 重写正确性 | 语法有效、语义未漂移 |
| 改动范围 | 只改指定问题 |

**抽检节奏**：M1 抽检 10 个步骤讲解；M2 抽检 10 个优化 patch。不合格调提示词，并记录到 [LLM 策略 §8](llm-strategy.md)。

---

## 7. 样例集

### Python（10 个）

| 文件 | 特征 |
|---|---|
| `01_simple.py` | 变量 + 打印 |
| `02_function.py` | 多函数 + 参数 + return |
| `03_branch.py` | 多层 if/elif/else |
| `04_loop.py` | for/while + break |
| `05_nested.py` | 三层嵌套 |
| `06_exception.py` | try/except/finally |
| `07_io.py` | open/read/write |
| `08_dup.py` | 明显重复代码块 |
| `09_dead.py` | 死代码 + 未用变量 + 未用导入 |
| `10_risky.py` | eval + os.system + 可变默认参数 |

### Shell（10 个，M3）

管道、重定向、条件、循环、函数、变量展开、`rm -rf $VAR`、`curl | sh`、sudo、后台任务。

### SQL（10 个，M3）

单表查询、多表 JOIN、子查询、聚合、UNION、CASE WHEN、窗口函数、`SELECT *`、无 WHERE UPDATE、拼接注入。

---

## 8. 回归测试

```bash
pytest tests -q                    # 单元
pytest tests/integration -q        # 集成（需启动服务）
```

**红线**：风险扫描和 Patch 应用的测试有失败项，禁止发布——这两项出错会直接伤害用户。

---

## 9. 测试数据原则

1. 样例只用虚构的文件名、内网地址、表名，不用真实业务数据
2. 危险样例（如 `rm -rf`）只在字符串层面测试，不实际执行
3. 每个线上发现的问题都补一个回归用例
