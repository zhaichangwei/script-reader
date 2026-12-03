"""Shell 脚本解析器:tree-sitter-bash 解析为步骤树。

输出 StepTree 结构:
{
  "language": "shell",
  "steps": [StepNode...],
  "mermaid": "flowchart TD ...",
  "stats": {"lines": N, "commands": N, "functions": N}
}

StepNode: {id, type, title, detail, line_start, line_end, code, children}
type: command | pipeline | redirect | branch | loop | function | assign | block
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, field, asdict
from typing import Optional

try:
    import tree_sitter_bash
    from tree_sitter import Language, Parser
    _PARSER = Parser(Language(tree_sitter_bash.language()))
    HAS_TS = True
except Exception:  # pragma: no cover - 环境缺 tree-sitter 时降级
    HAS_TS = False

try:
    import sqlglot
    from sqlglot import exp as _sql_exp
    HAS_SQLGLOT = True
except Exception:  # pragma: no cover - 环境缺 sqlglot 时降级
    HAS_SQLGLOT = False
    _sql_exp = None


@dataclass
class StepNode:
    id: str
    type: str
    title: str
    detail: str = ""
    line_start: int = 0
    line_end: int = 0
    code: str = ""
    children: list = field(default_factory=list)

    def to_dict(self):
        d = asdict(self)
        d["children"] = [c.to_dict() if isinstance(c, StepNode) else c for c in self.children]
        return d


def _text(code: bytes, node) -> str:
    return code[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _snippet(code: bytes, node, limit: int = 80) -> str:
    t = _text(code, node).strip().replace("\n", " ")
    return t if len(t) <= limit else t[:limit] + " …"


def _node_range(node) -> tuple[int, int]:
    # tree-sitter 行号 0-based,对外统一 1-based
    return node.start_point[0] + 1, node.end_point[0] + 1


class ShellParser:
    """把 shell 脚本转成步骤树。"""

    def __init__(self, source: str):
        self.source = source
        self.code = source.encode("utf-8")
        self._counter = 0

    def _next_id(self) -> str:
        self._counter += 1
        return f"s{self._counter}"

    # 收集紧跟语句上方的注释,作为讲解线索
    def _leading_comment(self, node) -> str:
        prev = node.prev_named_sibling
        comments = []
        while prev is not None and prev.type == "comment":
            comments.append(_text(self.code, prev).lstrip("#").strip())
            prev = prev.prev_named_sibling
        return " / ".join(reversed(comments))

    def parse(self) -> dict:
        if not HAS_TS:
            return self._fallback_parse()
        tree = _PARSER.parse(self.code)
        root = tree.root_node
        steps = self._walk_block(root)
        return {
            "language": "shell",
            "parser": "tree-sitter-bash",
            "steps": [s.to_dict() for s in steps],
            "mermaid": to_mermaid(steps),
            "stats": {
                "lines": self.source.count("\n") + 1,
                "steps": self._count(steps),
            },
        }

    def _count(self, steps) -> int:
        return sum(1 + self._count(s.children) for s in steps)

    def _walk_block(self, node) -> list[StepNode]:
        steps = []
        for child in node.named_children:
            s = self._walk_node(child)
            if s is None:
                continue
            if isinstance(s, list):
                steps.extend(s)
            else:
                steps.append(s)
        return steps

    def _walk_node(self, node) -> Optional[StepNode | list]:
        t = node.type
        if t == "comment":
            return None
        handler = {
            "command": self._command,
            "declaration_command": self._command,
            "pipeline": self._pipeline,
            "list": self._list,
            "redirected_statement": self._redirect,
            "if_statement": self._if,
            "for_statement": self._for,
            "while_statement": self._while,
            "case_statement": self._case,
            "function_definition": self._function,
            "variable_assignment": self._assign,
            "compound_statement": self._compound,
            "subshell": self._compound,
            "negated_command": self._compound,
            "test_command": self._command,
        }.get(t)
        if handler:
            return handler(node)
        # 未知节点:尽量下钻,否则记为普通命令
        if node.named_children:
            return self._walk_block(node)
        ls, le = _node_range(node)
        return StepNode(self._next_id(), "command", _snippet(self.code, node, 60),
                        line_start=ls, line_end=le, code=_text(self.code, node))

    # ---- 各类节点 ----

    def _command(self, node) -> StepNode:
        name_node = node.child_by_field_name("name")
        name = _text(self.code, name_node) if name_node else node.type
        ls, le = _node_range(node)
        comment = self._leading_comment(node)
        return StepNode(
            id=self._next_id(), type="command",
            title=name,
            detail=comment or _snippet(self.code, node),
            line_start=ls, line_end=le, code=_text(self.code, node),
        )

    def _pipeline(self, node) -> StepNode:
        ls, le = _node_range(node)
        cmds = [c for c in node.named_children if c.type in ("command",)]
        names = []
        children = []
        for c in cmds:
            sub = self._command(c)
            n = c.child_by_field_name("name")
            names.append(_text(self.code, n) if n else "?")
            children.append(sub)
        return StepNode(
            id=self._next_id(), type="pipeline",
            title="管道: " + " | ".join(names),
            detail=self._leading_comment(node),
            line_start=ls, line_end=le, code=_text(self.code, node),
            children=children,
        )

    def _list(self, node) -> StepNode:
        ls, le = _node_range(node)
        ops = " && " if "&&" in _text(self.code, node) else " || "
        children = [self._walk_node(c) for c in node.named_children]
        children = [c for c in children if isinstance(c, StepNode)]
        return StepNode(
            id=self._next_id(), type="pipeline",
            title=f"串联执行({ops.strip()})",
            detail=self._leading_comment(node),
            line_start=ls, line_end=le, code=_text(self.code, node),
            children=children,
        )

    def _redirect(self, node) -> StepNode:
        ls, le = _node_range(node)
        inner = None
        redirects = []
        for c in node.named_children:
            if c.type in ("file_redirect", "heredoc_redirect", "herestring_redirect"):
                redirects.append(_snippet(self.code, c, 40))
            elif inner is None:
                r = self._walk_node(c)
                inner = r if isinstance(r, StepNode) else None
        base = inner or StepNode(self._next_id(), "command",
                                 _snippet(self.code, node, 60),
                                 line_start=ls, line_end=le)
        base.type = "redirect"
        base.detail = (base.detail + " " if base.detail else "") + "重定向: " + ", ".join(redirects)
        base.line_start, base.line_end = ls, le
        base.code = _text(self.code, node)
        return base

    def _if(self, node) -> StepNode:
        ls, le = _node_range(node)
        cond = node.child_by_field_name("condition")
        cond_text = _snippet(self.code, cond, 60) if cond else "?"
        cond_id = cond.id if cond else None
        children = []
        for c in node.named_children:
            if cond_id is not None and c.id == cond_id:
                continue
            r = self._walk_node(c)
            if isinstance(r, StepNode):
                children.append(r)
            elif isinstance(r, list):
                children.extend(r)
        return StepNode(
            id=self._next_id(), type="branch",
            title=f"如果 {cond_text}",
            detail=self._leading_comment(node),
            line_start=ls, line_end=le, code=_text(self.code, node),
            children=children,
        )

    def _for(self, node) -> StepNode:
        ls, le = _node_range(node)
        var = node.child_by_field_name("variable")
        val = node.child_by_field_name("value")
        title = f"循环 {_text(self.code, var) if var else ''} in {_snippet(self.code, val, 40) if val else '...'}"
        children = self._child_body(node)
        return StepNode(self._next_id(), "loop", title.strip(),
                        detail=self._leading_comment(node),
                        line_start=ls, line_end=le,
                        code=_text(self.code, node), children=children)

    def _while(self, node) -> StepNode:
        ls, le = _node_range(node)
        cond = node.child_by_field_name("condition")
        children = self._child_body(node)
        return StepNode(self._next_id(), "loop",
                        f"当 {_snippet(self.code, cond, 50) if cond else '...'} 时循环",
                        detail=self._leading_comment(node),
                        line_start=ls, line_end=le,
                        code=_text(self.code, node), children=children)

    def _case(self, node) -> StepNode:
        ls, le = _node_range(node)
        val = node.child_by_field_name("value")
        children = self._child_body(node)
        return StepNode(self._next_id(), "branch",
                        f"分支匹配 {_snippet(self.code, val, 40) if val else '?'}",
                        detail=self._leading_comment(node),
                        line_start=ls, line_end=le,
                        code=_text(self.code, node), children=children)

    def _function(self, node) -> StepNode:
        ls, le = _node_range(node)
        name = node.child_by_field_name("name")
        body = node.child_by_field_name("body")
        children = self._walk_block(body) if body else []
        return StepNode(self._next_id(), "function",
                        f"函数 {_text(self.code, name) if name else '?'}()",
                        detail=self._leading_comment(node),
                        line_start=ls, line_end=le,
                        code=_text(self.code, node), children=children)

    def _assign(self, node) -> StepNode:
        ls, le = _node_range(node)
        name = node.child_by_field_name("name")
        return StepNode(self._next_id(), "assign",
                        f"设置变量 {_text(self.code, name) if name else '?'}",
                        detail=_snippet(self.code, node),
                        line_start=ls, line_end=le, code=_text(self.code, node))

    def _compound(self, node) -> list[StepNode]:
        return self._walk_block(node)

    def _child_body(self, node) -> list[StepNode]:
        """取 do/then 块体:遍历子节点,跳过 condition/value 字段。"""
        skip_ids = set()
        for fname in ("condition", "value", "variable"):
            f = node.child_by_field_name(fname)
            if f:
                skip_ids.add(f.id)
        children = []
        for c in node.named_children:
            if c.id in skip_ids:
                continue
            r = self._walk_node(c)
            if isinstance(r, StepNode):
                children.append(r)
            elif isinstance(r, list):
                children.extend(r)
        return children

    # ---- 降级解析:无 tree-sitter 时按行规则解析 ----

    def _fallback_parse(self) -> dict:
        steps = []
        for i, line in enumerate(self.source.splitlines(), 1):
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            ntype = "command"
            title = s[:60]
            if s.startswith(("if ", "elif ", "case ")):
                ntype = "branch"
            elif s.startswith(("for ", "while ", "until ")):
                ntype = "loop"
            elif s.endswith("()") or s.startswith("function "):
                ntype = "function"
            elif "|" in s:
                ntype = "pipeline"
                title = "管道: " + s[:50]
            elif "=" in s and not s.startswith(("echo", "if", "[")):
                ntype = "assign"
            steps.append(StepNode(self._next_id(), ntype, title,
                                  line_start=i, line_end=i, code=line))
        return {
            "language": "shell",
            "parser": "fallback-line",
            "steps": [s.to_dict() for s in steps],
            "mermaid": to_mermaid(steps),
            "stats": {"lines": self.source.count("\n") + 1, "steps": len(steps)},
        }


# ---- Mermaid 流程图生成 ----

def _mmd_escape(text: str) -> str:
    return (text.replace('"', "'").replace("[", "(").replace("]", ")")
            .replace("{", "(").replace("}", ")").replace("|", "¦"))[:40]


def to_mermaid(steps: list[StepNode]) -> str:
    lines = ["flowchart TD"]
    counter = [0]

    def emit(node: StepNode, prev: Optional[str]) -> str:
        counter[0] += 1
        nid = f"n{counter[0]}"
        label = _mmd_escape(node.title)
        if node.type == "branch":
            lines.append(f'    {nid}{{"{label}"}}')
        elif node.type == "loop":
            lines.append(f'    {nid}[["{_mmd_escape(node.title)}"]]')
        elif node.type == "function":
            lines.append(f'    {nid}[/"{label}"/]')
        else:
            lines.append(f'    {nid}["{label}"]')
        if prev:
            lines.append(f"    {prev} --> {nid}")
        last = nid
        for c in node.children:
            last = emit(c, nid if node.type in ("branch", "loop", "function") else last)
        return last if node.type in ("branch", "loop", "function") and node.children else nid

    prev = None
    for s in steps:
        prev = emit(s, prev)
    if len(lines) == 1:
        lines.append('    empty["(空脚本)"]')
    return "\n".join(lines)


def parse_shell(source: str) -> dict:
    return ShellParser(source).parse()


# ======== Python 解析(标准库 ast,确定性) ========

class PyWalker:
    """把 Python AST 转成步骤树。只做结构和行号,不做语义猜测。"""

    def __init__(self, source: str):
        self.source = source
        self._c = 0

    def _id(self) -> str:
        self._c += 1
        return f"p{self._c}"

    def _seg(self, node) -> str:
        return (ast.get_source_segment(self.source, node) or "").strip()

    def _u(self, node) -> str:
        try:
            return ast.unparse(node)
        except Exception:
            return "?"

    def _mk(self, node, ntype: str, title: str, detail: str = "",
            children: Optional[list] = None) -> StepNode:
        return StepNode(
            id=self._id(), type=ntype, title=title, detail=detail,
            line_start=getattr(node, "lineno", 0),
            line_end=getattr(node, "end_lineno", getattr(node, "lineno", 0)),
            code=self._seg(node), children=children or [],
        )

    def body(self, nodes: list) -> list[StepNode]:
        out = []
        for n in nodes:
            r = self.node(n)
            if isinstance(r, StepNode):
                out.append(r)
            elif isinstance(r, list):
                out.extend(r)
        return out

    def node(self, n):
        t = type(n).__name__
        # 跳过纯 docstring
        if t == "Expr" and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str):
            return None

        if t in ("FunctionDef", "AsyncFunctionDef"):
            args = ", ".join(a.arg for a in n.args.args)
            prefix = "async 函数" if t == "AsyncFunctionDef" else "函数"
            doc = ast.get_docstring(n)
            return self._mk(n, "function", f"{prefix} {n.name}({args})",
                            doc.splitlines()[0] if doc else "",
                            self.body(n.body))

        if t == "ClassDef":
            doc = ast.get_docstring(n)
            children = self.body([b for b in n.body if not isinstance(b, ast.Pass)])
            return self._mk(n, "function", f"类 {n.name}",
                            doc.splitlines()[0] if doc else "", children)

        if t == "Assign":
            targets = ", ".join(self._u(x) for x in n.targets)
            if isinstance(n.value, ast.Call):
                return self._mk(n, "assign",
                                f"{targets} ← {self._u(n.value.func)}()")
            return self._mk(n, "assign", f"赋值 {targets}", self._u(n.value)[:60])

        if t in ("AnnAssign", "AugAssign"):
            return self._mk(n, "assign", f"更新 {self._u(n.target)}",
                            self._u(n)[:60])

        if t == "If":
            children = self.body(n.body)
            if n.orelse:
                children.append(self._mk(n, "branch", "否则",
                                         children=self.body(n.orelse)))
            return self._mk(n, "branch", f"如果 {self._u(n.test)[:50]}",
                            children=children)

        if t == "For":
            return self._mk(n, "loop",
                            f"遍历 {self._u(n.target)} in {self._u(n.iter)[:40]}",
                            children=self.body(n.body))

        if t == "While":
            return self._mk(n, "loop", f"当 {self._u(n.test)[:40]}",
                            children=self.body(n.body))

        if t == "Try":
            children = self.body(n.body)
            for h in n.handlers:
                label = f"捕获 {self._u(h.type)}" if h.type else "捕获所有异常"
                children.append(self._mk(h, "branch", label,
                                         children=self.body(h.body)))
            if n.finalbody:
                children.append(self._mk(n, "branch", "最终执行 finally",
                                         children=self.body(n.finalbody)))
            return self._mk(n, "branch", "尝试执行(try)", children=children)

        if t in ("With", "AsyncWith"):
            item = self._u(n.items[0].context_expr) if n.items else "?"
            return self._mk(n, "block", f"用时打开 {item[:40]}",
                            children=self.body(n.body))

        if t in ("Import", "ImportFrom"):
            if t == "Import":
                names = ", ".join(a.name for a in n.names)
                return self._mk(n, "command", f"导入 {names}")
            return self._mk(n, "command",
                            f"从 {n.module} 导入 "
                            + ", ".join(a.name for a in n.names))

        if t == "Expr" and isinstance(n.value, ast.Call):
            return self._mk(n, "command", f"调用 {self._u(n.value.func)}()",
                            self._seg(n)[:70])

        if t == "Return":
            return self._mk(n, "command",
                            "返回" + (f" {self._u(n.value)[:40]}" if n.value else ""))

        if t == "Raise":
            return self._mk(n, "command", "抛出异常")

        if t == "Match":
            children = [self._mk(c, "branch", f"匹配 {self._u(c.pattern)[:30]}",
                                 children=self.body(c.body)) for c in n.cases]
            return self._mk(n, "branch", f"match {self._u(n.subject)[:30]}",
                            children=children)

        if t in ("Pass", "Global", "Nonlocal", "Break", "Continue"):
            return None

        if t == "Assert":
            return self._mk(n, "command", f"断言 {self._u(n.test)[:40]}")

        # 兜底:一句代码
        return self._mk(n, "command", self._u(n)[:50])


def parse_python(source: str) -> dict:
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        return {
            "language": "python", "parser": "ast", "steps": [],
            "mermaid": "", "error": f"语法错误: 第 {e.lineno} 行 {e.msg}",
            "stats": {"lines": source.count("\n") + 1, "steps": 0},
        }
    w = PyWalker(source)
    steps = w.body(tree.body)
    return {
        "language": "python",
        "parser": "ast",
        "steps": [s.to_dict() for s in steps],
        "mermaid": to_mermaid(steps),
        "stats": {"lines": source.count("\n") + 1,
                  "steps": sum(1 + len(s.children) for s in steps)},
    }


# ======== SQL 解析(sqlglot) ========

def _sql_dialect(language: str) -> str | None:
    """把 language 转成 sqlglot 方言。默认 None(通用方言),尽量兼容各种方言。"""
    mapping = {
        "mysql": "mysql", "mariadb": "mysql", "postgres": "postgres",
        "postgresql": "postgres", "sqlite": "sqlite", "tsql": "tsql",
        "mssql": "tsql", "bigquery": "bigquery", "snowflake": "snowflake",
        "oracle": "oracle", "spark": "spark", "hive": "hive",
    }
    return mapping.get(language.lower(), None)


def _sql_table_name(node) -> str:
    """从 sqlglot 表达式节点里安全取表名,可能是 str 或嵌套表达式。"""
    if node is None:
        return "?"
    if isinstance(node, str):
        return node
    if isinstance(node, _sql_exp.Expression) and node.name:
        return node.name
    return node.sql()


def _sql_verb_title(t: str) -> str:
    """把 sqlglot 语句类名转成中文标题。"""
    mapping = {
        "Select": "查询", "Insert": "插入", "Update": "更新", "Delete": "删除",
        "Create": "建表", "Alter": "修改表结构", "Drop": "删除对象",
        "TruncateTable": "清空表", "Merge": "合并写入", "Transaction": "开始事务",
        "Commit": "提交事务", "Rollback": "回滚事务", "Set": "设置会话变量",
        "Use": "切换数据库", "Grant": "授权", "Revoke": "回收权限",
        "Command": "执行命令", "Comment": "注释", "Lock": "加锁", "Unlock": "解锁",
        "Copy": "批量导入", "Pivot": "透视", "Unpivot": "逆透视",
        "Cache": "缓存", "Uncache": "清除缓存", "Explain": "查看执行计划",
    }
    return mapping.get(t, t)


def _sql_from_clause(node) -> str:
    """提取 SELECT 的 FROM/多表名,用于标题展示。"""
    if node is None or not isinstance(node, _sql_exp.Select):
        return ""
    try:
        tables = list(node.find_all(_sql_exp.Table))
        names = []
        for t in tables:
            n = _sql_table_name(t)
            if n and n not in names:
                names.append(n)
        return ", ".join(names)
    except Exception:
        return ""


class SQLParser:
    """把 SQL 拆成步骤树(逐语句),行号来自 sqlglot tokenizer 的 token。"""

    def __init__(self, source: str, dialect: str | None = None):
        self.source = source
        # None = 让 sqlglot 自动检测方言(无 "generic" 这个方言名)
        self.dialect = dialect
        self._counter = 0
        # 多语句(可能无分号,按换行分隔)需要显式分句:先预拆再逐句 parse。
        self._segments = self._split()

    def _next_id(self) -> str:
        self._counter += 1
        return f"q{self._counter}"

    def _split(self) -> list[tuple[int, int, str]]:
        """把源码切成语句片段,返回 (start_line, end_line, sql_text)。
        只在顶层分号处切,字符串/注释内的分号不误切。"""
        if not HAS_SQLGLOT:
            # 降级:按分号/换行粗切,保证仍能输出步骤。
            return [(i, i, l) for i, l in enumerate(self.source.splitlines(), 1)
                    if l.strip() and not l.strip().startswith("--")]
        try:
            if self.dialect:
                toks = sqlglot.tokenize(self.source, read=self.dialect)
            else:
                toks = sqlglot.tokenize(self.source)
        except Exception:
            return [(i, i, l) for i, l in enumerate(self.source.splitlines(), 1)
                    if l.strip()]
        segs = []
        cur = []
        for t in toks:
            cur.append(t)
            if t.token_type == sqlglot.TokenType.SEMICOLON:
                segs.append(cur)
                cur = []
        if cur:
            segs.append(cur)
        out = []
        for seg in segs:
            # 用 token 的字符偏移从原始源码切片,保留原始格式(注释/字符串内分号已由 tokenizer 处理)
            first, last = seg[0], seg[-1]
            text = self.source[first.start:last.end + 1].strip()
            if not text or text.lstrip().startswith("--"):
                continue
            lo = min(tok.line for tok in seg)
            hi = max(tok.line for tok in seg)
            out.append((lo, hi, text))
        return out

    def parse(self) -> dict:
        if not HAS_SQLGLOT:
            return self._fallback_parse()
        steps = []
        errors = []
        for lo, hi, sql in self._segments:
            try:
                node = sqlglot.parse_one(sql, read=self.dialect)
                if node is None:
                    continue
                steps.append(self._statement(node, lo, hi, sql))
            except Exception as e:
                # 单条失败不影响其它语句,记一条 error 步骤。
                steps.append(StepNode(
                    self._next_id(), "command", f"无法解析 {sql[:50]}",
                    detail=f"解析错误: {e}", line_start=lo, line_end=hi, code=sql,
                ))
                errors.append(f"第 {lo} 行: {e}")
        result = {
            "language": "sql",
            "parser": "sqlglot",
            "steps": [s.to_dict() for s in steps],
            "mermaid": to_mermaid(steps),
            "stats": {
                "lines": self.source.count("\n") + 1,
                "statements": len(steps),
                "steps": len(steps),
            },
        }
        if errors:
            result["error"] = "; ".join(errors[:3]) + (
                f" (共 {len(errors)} 条)" if len(errors) > 3 else "")
        return result

    def _statement(self, node, lo: int, hi: int, sql: str) -> StepNode:
        t = type(node).__name__
        title = _sql_verb_title(t)
        detail = ""
        if t == "Select":
            frm = _sql_from_clause(node)
            tables = frm or "子查询/常量"
            if node.args.get("where"):
                tables += " WHERE 过滤"
            if node.args.get("limit"):
                tables += " LIMIT 限制"
            title = f"查询 {tables}"
        elif t == "Insert":
            title = f"插入 {_sql_table_name(node.args.get('this'))}"
        elif t == "Update":
            title = f"更新 {_sql_table_name(node.args.get('this'))}"
        elif t == "Delete":
            title = f"删除 {_sql_table_name(node.args.get('this'))}"
        elif t == "Create":
            kind = node.args.get("kind")
            title = f"建 {kind.upper() if kind else '对象'} {_sql_table_name(node.args.get('this'))}"
        elif t == "Drop":
            kind = node.args.get("kind")
            tables = [x.name for x in node.find_all(_sql_exp.Table) if x.name]
            target = ", ".join(tables) if tables else _sql_table_name(node.args.get("this"))
            title = f"删除 {kind.upper() if kind else '对象'} {target}"
        elif t == "TruncateTable":
            tables = [x.name for x in node.find_all(_sql_exp.Table) if x.name]
            title = f"清空表 {', '.join(tables) if tables else _sql_table_name(node.args.get('this'))}"
        elif t == "Alter":
            title = f"修改 {_sql_table_name(node.args.get('this'))}"
        # 截断超长标题(建表语句会把列定义都带进来)
        if len(title) > 80:
            title = title[:80] + " …"
        if len(sql) > 200:
            detail = sql[:200] + " …"
        return StepNode(
            self._next_id(), "command", title, detail=detail,
            line_start=lo, line_end=hi, code=sql,
        )

    def _fallback_parse(self) -> dict:
        steps = []
        for lo, hi, sql in self._segments:
            title = sql[:60]
            steps.append(StepNode(self._next_id(), "command", title,
                                  line_start=lo, line_end=hi, code=sql))
        return {
            "language": "sql", "parser": "sqlglot", "steps": [s.to_dict() for s in steps],
            "mermaid": to_mermaid(steps),
            "stats": {"lines": self.source.count("\n") + 1,
                      "statements": len(steps), "steps": len(steps)},
        }


def parse_sql(source: str, dialect: str | None = None) -> dict:
    return SQLParser(source, dialect).parse()

