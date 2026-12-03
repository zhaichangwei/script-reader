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
