---
name: script-reader
description: 脚本阅读器——把陌生 shell/bash/python/sql 脚本拆成步骤、画流程图、逐段人话讲解、检测风险与冗余、精简重写。当用户粘贴 shell/bash/sh/python/sql 脚本要求解释、讲解、分析、优化、精简,或说"看不懂这个脚本""帮我讲讲这个脚本""这个脚本有没有问题"时触发。也用于按需求生成 shell 脚本。
---

# 脚本阅读器

把陌生 shell/bash/python/sql 脚本变成「步骤拆解 + 流程图 + 人话讲解」,并检测风险冗余、按需精简重写。

## 核心原则

1. **结构判断必须跑脚本,不许凭肉眼猜**。步骤树、行号、风险检测全部来自 `sr_parse.py` 的输出;你的职责是把结构化结果翻译成人话。
2. **讲解风格**:简体中文、说人话、指出这一步在整体中的作用和坑;不逐字翻译代码;每步不超过 3 句话。
3. **优化红线**:重写代码必须保持语义不变;`rm`、`kill`、`dd`、`mkfs`、`DROP`、`TRUNCATE` 等危险操作原样保留不改动;给出 unified diff 让用户逐行确认,绝不直接说"优化后更安全"这种空话。

## 工作流程

### 1. 获取脚本
用户直接粘贴(用内容)或给文件路径(读文件)。按扩展名判断语言:`.py` → python,`.sql` → sql,其余 → shell。

### 2. 跑解析(必须)

```bash
# 文件输入(自动按扩展名判断语言)
~/script-reader/.venv/bin/python ~/.workbuddy/skills/script-reader/scripts/sr_parse.py <文件路径>

# 粘贴内容输入(先写入临时文件)
~/script-reader/.venv/bin/python ~/.workbuddy/skills/script-reader/scripts/sr_parse.py /tmp/sr_input.sh

# 强制指定语言(shell|python|sql)
~/script-reader/.venv/bin/python ~/.workbuddy/skills/script-reader/scripts/sr_parse.py --lang python <文件>
```

用户粘贴的长脚本先写到 `/tmp/sr_input.sh` 再跑,避免命令行转义问题。

若报 `ModuleNotFoundError: tree_sitter` 或 `ModuleNotFoundError: sqlglot`,说明 venv 未建或依赖不全:

```bash
cd ~/script-reader && python3 -m venv .venv && \
  .venv/bin/pip install -i https://pypi.tuna.tsinghua.edu.cn/simple \
  fastapi uvicorn tree-sitter tree-sitter-bash sqlglot requests
```

### 3. 输出讲解(按此顺序)

1. **一句话概览**:这脚本整体干什么(结合 steps 结构和注释自己总结)
2. **风险预警**(有 danger/warning 级别 issue 时,放最前面,逐条列:行号 + 问题 + 建议)
3. **流程图**:把输出里的 `mermaid` 字段原样用 show_widget 渲染
4. **逐步讲解**:按 steps 顺序,格式固定为:

   **L{line_start}-{line_end} {title}** — 人话讲解(作用 + 坑)

   有 children 的(branch/loop/function)讲完父节点后缩进讲子步骤。
5. **冗余清单**:info 级别 issue 合并成一小节放最后

### 4. 用户要求优化/精简时

1. 基于 issues 和整体结构给出重写后的完整脚本
2. 危险操作保持原样,只动冗余和结构
3. 用 diff 展示改动(可以跑 `diff -u` 生成),说明每处改动原因
4. 结尾必须提醒:替换前先备份原脚本

### 5. 用户要求生成脚本时

按需求直接写:开头 `set -euo pipefail`;关键步骤中文注释;危险操作前加非空检查或确认;写完附 3 行以内的使用说明。

## 当前能力边界

- **shell**:完整支持(解析 + 风险检测 + 冗余检测 + 优化)
- **python**:结构拆解 + 基础风险检测(裸 except / eval / os.system / shell=True / 硬编码凭据 / open 未用 with);冗余检测尚未覆盖 Python
- **sql**:结构拆解 + 风险检测(DROP/TRUNCATE、无 WHERE 的 DELETE/UPDATE、SELECT 无 LIMIT、SELECT *、拼接 SQL 注入);冗余检测尚未覆盖 SQL
- 检测规则约 35 条,覆盖常见坑但不保证全;拿不准的明确说"这条要人工确认"
- 网页版在 `~/script-reader`(`.venv/bin/python app.py` → http://localhost:8000),需要交互式逐段点读或接云端模型时引导用户用网页版
