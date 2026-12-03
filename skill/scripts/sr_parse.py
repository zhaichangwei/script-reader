"""脚本阅读器 Skill 命令行入口:解析 + 检测,输出 JSON。

用法:
  python sr_parse.py <脚本文件路径>          # 按扩展名自动判断语言
  python sr_parse.py --lang sql <file>       # 强制指定 shell|python|sql
  cat xxx.sh | python sr_parse.py            # 从标准输入读(默认 shell)
  python sr_parse.py --issues-only <file>    # 只要检测结果

依赖仓库代码(parser.py/rules.py),通过 SR_REPO 或默认 ~/script-reader 定位。
需要 tree-sitter:优先用 ~/script-reader/.venv/bin/python 运行本脚本。
"""
import json
import os
import sys

REPO = os.environ.get("SR_REPO", os.path.expanduser("~/script-reader"))
sys.path.insert(0, REPO)

from parser import parse_python, parse_shell, parse_sql  # noqa: E402
from rules import analyze_any             # noqa: E402


def detect_language(path: str | None) -> str:
    if path and path.lower().endswith(".py"):
        return "python"
    if path and path.lower().endswith(".sql"):
        return "sql"
    return "shell"


def main():
    argv = sys.argv[1:]
    issues_only = "--issues-only" in argv
    lang = None
    if "--lang" in argv:
        i = argv.index("--lang")
        lang = argv[i + 1]
        argv = argv[:i] + argv[i + 2:]
    files = [a for a in argv if not a.startswith("--")]

    path = files[0] if files else None
    if path:
        with open(path, encoding="utf-8") as f:
            code = f.read()
    else:
        code = sys.stdin.read()

    language = lang or detect_language(path)
    if not code.strip():
        print(json.dumps({"error": "输入为空"}, ensure_ascii=False))
        sys.exit(1)

    if language == "python":
        result = parse_python(code)
    elif language == "sql":
        result = parse_sql(code)
    else:
        result = parse_shell(code)
    result["issues"] = analyze_any(code, language)
    if issues_only:
        result = {"issues": result["issues"]}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
