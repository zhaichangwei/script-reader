"""规则检测:风险扫描 + 冗余检测。纯规则,不用模型。

输出 Issue 列表:
{id, severity: danger|warning|info, kind, message, line_start, line_end, suggestion}
"""
from __future__ import annotations

import re
from collections import Counter

# ---- 风险规则 (正则, 级别, 说明, 建议) ----
RISK_RULES = [
    (r"\brm\s+(-[a-zA-Z]*[rf][a-zA-Z]*\s+).*(/|\$[A-Za-z_]+\s*(/|\s|$)|\*)", "danger",
     "递归强制删除", "rm -rf 配合根路径/未加引号变量/通配符极其危险,变量为空时可能删根"),
    (r"\bchmod\s+(-R\s+)?777\b", "warning",
     "权限过宽", "777 给所有人读写执行权限,按需用 755/644"),
    (r"\b(curl|wget)\b[^|]*\|\s*(sudo\s+)?(ba)?sh\b", "danger",
     "下载后直接执行远程脚本", "先下载审计再执行;确认来源可信并使用 https"),
    (r"\bdd\b.*\bof=/dev/", "danger",
     "dd 直写块设备", "写错设备名会毁掉整块磁盘"),
    (r"\bmkfs\b", "danger", "格式化操作", "确认目标设备"),
    (r">\s*/dev/sd[a-z]", "danger", "重定向覆盖块设备", "确认目标设备"),
    (r"\bkill\s+-9\b", "warning",
     "强制杀进程", "kill -9 不给进程清理机会,先试 kill -15"),
    (r"\beval\b", "warning",
     "eval 动态执行", "eval 易引入注入风险,确认输入来源可信"),
    (r"\b(sh|bash)\s+[^|]*\$", "info",
     "动态拼接执行", "注意变量内容是否可控"),
    (r"\$\{?[A-Za-z_][A-Za-z0-9_]*\}?/[A-Za-z*]", "info",
     "变量拼接路径", "给变量加引号并做好非空检查,防止空变量导致路径变成 /"),
]

SHELLCHECK_HINTS = [
    (r"^\s*cd\s+\S+\s*$", "warning", "cd 未检查失败",
     "cd 失败后后续命令会在错误目录执行,用 cd xxx || exit 1"),
]


def _match_risks(source: str) -> list[dict]:
    issues = []
    lines = source.splitlines()
    has_set_e = any(re.match(r"^\s*set\s+-[a-zA-Z]*e", l) for l in lines)
    for i, line in enumerate(lines, 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        for pattern, sev, kind, suggestion in RISK_RULES:
            if re.search(pattern, line):
                issues.append({
                    "id": f"risk-{i}-{len(issues)}",
                    "severity": sev, "kind": kind,
                    "message": f"第 {i} 行: {kind} — {stripped[:60]}",
                    "line_start": i, "line_end": i,
                    "suggestion": suggestion,
                })
        for pattern, sev, kind, suggestion in SHELLCHECK_HINTS:
            if re.match(pattern, line):
                issues.append({
                    "id": f"hint-{i}-{len(issues)}",
                    "severity": sev, "kind": kind,
                    "message": f"第 {i} 行: {kind} — {stripped[:60]}",
                    "line_start": i, "line_end": i,
                    "suggestion": suggestion,
                })
    if not has_set_e and len([l for l in lines if l.strip() and not l.strip().startswith("#")]) > 5:
        issues.append({
            "id": "risk-set-e", "severity": "info", "kind": "缺少错误中止",
            "message": "脚本未设置 set -e,某步失败后仍会继续执行",
            "line_start": 1, "line_end": 1,
            "suggestion": "脚本开头加 set -euo pipefail,失败即停",
        })
    return issues


def _match_redundancy(source: str) -> list[dict]:
    issues = []
    lines = [l for l in source.splitlines()]
    # 规范化的非空非注释行
    norm = [(i + 1, re.sub(r"\s+", " ", l.strip())) for i, l in enumerate(lines)
            if l.strip() and not l.strip().startswith("#")]
    # 1) 相邻重复行
    for (la, a), (lb, b) in zip(norm, norm[1:]):
        if a == b and len(a) > 3:
            issues.append({
                "id": f"dup-{lb}", "severity": "info", "kind": "相邻重复命令",
                "message": f"第 {la}/{lb} 行重复: {a[:60]}",
                "line_start": la, "line_end": lb,
                "suggestion": "删除重复行",
            })
    # 2) 整体重复命令(出现 3 次以上的相同命令)
    counter = Counter(n for _, n in norm)
    for cmd, cnt in counter.items():
        if cnt >= 3 and len(cmd) > 5 and not cmd.startswith(("fi", "done", "echo")):
            ln = [i for i, n in norm if n == cmd]
            issues.append({
                "id": f"rep-{ln[0]}", "severity": "info", "kind": "高频重复命令",
                "message": f"命令出现 {cnt} 次(第 {', '.join(map(str, ln))} 行): {cmd[:50]}",
                "line_start": ln[0], "line_end": ln[-1],
                "suggestion": "考虑提取为函数或循环",
            })
    # 3) 赋值后从未使用的变量
    assigned = re.findall(r"^\s*([A-Za-z_][A-Za-z0-9_]*)=", source, re.M)
    for var in set(assigned):
        # 出现次数 = 赋值 + 引用;引用应至少 1 次
        refs = len(re.findall(rf"\$\{{?{var}\}}?", source))
        if refs == 0:
            line_no = next(i + 1 for i, l in enumerate(lines)
                           if re.match(rf"^\s*{var}=", l))
            issues.append({
                "id": f"unused-{var}", "severity": "info", "kind": "未使用的变量",
                "message": f"第 {line_no} 行: 变量 {var} 赋值后从未使用",
                "line_start": line_no, "line_end": line_no,
                "suggestion": "删除该赋值,或确认是否漏了引用",
            })
    # 4) cat file | xxx 无效用法
    for i, line in enumerate(lines, 1):
        m = re.search(r"\bcat\s+(\S+)\s*\|\s*(grep|awk|sed|head|tail|wc)\b", line)
        if m:
            issues.append({
                "id": f"cat-{i}", "severity": "info", "kind": "多余的 cat",
                "message": f"第 {i} 行: cat {m.group(1)} | {m.group(2)} 可以合并",
                "line_start": i, "line_end": i,
                "suggestion": f"直接 {m.group(2)} ... {m.group(1)},省一个进程",
            })
    return issues


def analyze(source: str) -> list[dict]:
    return _match_risks(source) + _match_redundancy(source)


# ---- Python 检测(基于 ast,比正则准) ----

def analyze_python(source: str) -> list[dict]:
    import ast
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []  # 语法错误由 parser 报,这里不重复

    issues = []

    def add(node, sev, kind, msg, sug):
        issues.append({
            "id": f"py-{getattr(node, 'lineno', 0)}-{len(issues)}",
            "severity": sev, "kind": kind,
            "message": f"第 {getattr(node, 'lineno', '?')} 行: {kind} — {msg}",
            "line_start": getattr(node, "lineno", 0),
            "line_end": getattr(node, "end_lineno", getattr(node, "lineno", 0)),
            "suggestion": sug,
        })

    for node in ast.walk(tree):
        # 裸 except 吞异常
        if isinstance(node, ast.ExceptHandler) and node.type is None:
            add(node, "warning", "裸 except 吞异常",
                "捕获所有异常且不区分类型,出错时静默继续",
                "指明异常类型,如 except (ValueError, OSError) as e")
        # eval / exec
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id in ("eval", "exec"):
            add(node, "warning", f"{node.func.id} 动态执行",
                "eval/exec 执行任意代码,输入不可控时是注入漏洞",
                "改用 ast.literal_eval 或显式解析")
        # os.system
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == "system" \
                and isinstance(node.func.value, ast.Name) \
                and node.func.value.id == "os":
            add(node, "warning", "os.system 调用",
                "通过 shell 执行,参数拼接有注入风险且拿不到返回码细节",
                "改用 subprocess.run(..., check=True)")
        # subprocess shell=True
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == "shell" and isinstance(kw.value, ast.Constant) \
                        and kw.value.value is True:
                    add(node, "danger", "subprocess shell=True",
                        "shell=True 时命令由 shell 解析,参数含用户输入会被注入",
                        "传列表参数并去掉 shell=True")
                if kw.arg == "verify" and isinstance(kw.value, ast.Constant) \
                        and kw.value.value is False:
                    add(node, "warning", "关闭 TLS 校验",
                        "verify=False 让 HTTPS 退化为明文风险",
                        "指向内部 CA 证书路径而不是关闭校验")
        # 硬编码凭据
        if isinstance(node, ast.Assign):
            for t in node.targets:
                if isinstance(t, ast.Name) and re.search(
                        r"(?i)password|passwd|secret|api_key|token", t.id) \
                        and isinstance(node.value, ast.Constant) \
                        and isinstance(node.value.value, str) \
                        and len(node.value.value) >= 4:
                    add(node, "danger", "疑似硬编码凭据",
                        f"变量 {t.id} 直接写了明文",
                        "改从环境变量或配置文件读取")
        # 打开文件未用 with(粗判:调 open() 且不在 with 里)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                and node.func.id == "open":
            add(node, "info", "open() 未用 with",
                "异常时文件句柄可能不释放",
                "用 with open(...) as f: 写法")
    return issues


# ---- SQL 检测(基于 sqlglot AST,比正则准) ----

def analyze_sql(source: str) -> list[dict]:
    try:
        import sqlglot
        from sqlglot import exp as sql_exp
    except ImportError:
        return []

    def add(line: int, sev: str, kind: str, msg: str, sug: str, end: int | None = None):
        issues.append({
            "id": f"sql-{line}-{len(issues)}",
            "severity": sev, "kind": kind,
            "message": f"第 {line} 行: {kind} — {msg}",
            "line_start": line,
            "line_end": end if end else line,
            "suggestion": sug,
        })

    # 按分号切分 token,拿到每条语句的起止行与原文,再逐条 parse。
    # sqlglot 的 tokenize 是模块级函数(内部用默认 Dialect),不能调 Dialect.tokenize。
    try:
        toks = sqlglot.tokenize(source)
    except Exception:
        toks = []
    segments = []  # (start_line, end_line, sql_text, tokens)
    cur = []
    for t in toks:
        cur.append(t)
        if t.token_type == sqlglot.TokenType.SEMICOLON:
            segments.append(cur)
            cur = []
    if cur:
        segments.append(cur)

    issues = []

    for seg in segments:
        text = " ".join(tok.text for tok in seg).strip()
        if not text:
            continue
        lo = min(tok.line for tok in seg)
        hi = max(tok.line for tok in seg)
        try:
            node = sqlglot.parse_one(text, read=None)
        except Exception:
            # 解析不了的不误报,单条失败不影响整体
            continue

        t = type(node).__name__

        # 1) DROP 危险操作
        if t == "Drop":
            kind = node.args.get("kind")
            add(lo, "danger", "DROP 删除对象",
                f"DROP {kind.upper() if kind else 'OBJECT'} 会直接删除,不可逆",
                "确认对象名与备份;生产环境加 IF EXISTS 前先人工确认")

        # 2) TRUNCATE 清空表
        if t == "TruncateTable":
            add(lo, "danger", "TRUNCATE 清空表",
                "清空整表数据且无法回滚",
                "确认表名;如只需删部分数据改用 DELETE ... WHERE")

        # 3) 无 WHERE 的 DELETE / UPDATE(全表范围)
        if t in ("Delete", "Update") and not node.args.get("where"):
            verb = "删除" if t == "Delete" else "更新"
            add(lo, "warning", f"{verb}未加 WHERE",
                f"{verb}语句没有 WHERE 条件,会作用于整张表",
                f"确认是否真的要对全表 {verb};补上 WHERE 条件")

        # 4) SELECT 无 LIMIT 的大查询
        if t == "Select":
            from_ok = bool(node.args.get("from_") or node.args.get("from"))
            limit = bool(node.args.get("limit"))
            if from_ok and not limit:
                add(lo, "info", "SELECT 无 LIMIT",
                    "未加 LIMIT,大表可能全量扫回",
                    "按需加 LIMIT,或确认分页/聚合")
            # 6) SELECT *
            for star in node.find_all(sql_exp.Star):
                if not isinstance(star.parent, sql_exp.Count):
                    add(lo, "info", "SELECT *",
                        "SELECT * 拉全列,列变更时结果易受影响",
                        "显式列出需要的列,减少不必要的数据传输")
                    break

    # 7) 拼接 SQL(字符串拼接 + 关键字,启发式) —— 正则兜底
    for i, line in enumerate(source.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("--"):
            continue
        if re.search(r"(\+|\|\||%)\s*['\"]", line) or \
                re.search(r"f['\"].*\b(SELECT|INSERT|UPDATE|DELETE|WHERE)\b", line, re.I):
            add(i, "danger", "拼接 SQL",
                "用字符串拼接构造 SQL,存在注入风险",
                "改用参数化查询(占位符 ? / %s / :name)")

    # 8) 恒真条件注入(OR 1=1 / '1'='1' 等) —— 典型注入指纹
    for i, line in enumerate(source.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("--"):
            continue
        if re.search(r"\bOR\s+'?1'?\s*=\s*'?1'?", line, re.I) or \
                re.search(r"['\"]\s+OR\s+['\"][^'\"]*['\"]\s*=\s*['\"]", line, re.I):
            add(i, "danger", "疑似 SQL 注入",
                "WHERE 条件出现恒真式(OR 1=1 / '1'='1'),疑似注入",
                "条件来自用户输入时必须用参数化查询;审查该条件的来源")

    return issues


def analyze_any(source: str, language: str) -> list[dict]:
    if language == "python":
        return analyze_python(source)
    if language == "sql":
        return analyze_sql(source)
    return analyze(source)

