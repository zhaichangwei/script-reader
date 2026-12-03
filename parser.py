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

from dataclasses import dataclass, field, asdict
from typing import Optional

try:
    import tree_sitter_bash
    from tree_sitter import Language, Parser
    _PARSER = Parser(Language(tree_sitter_bash.language()))
    HAS_TS = True
except Exception:  # pragma: no cover - 环境缺 tree-sitter 时降级
    HAS_TS = False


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
