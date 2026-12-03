"""脚本阅读器 Skill 命令行入口:解析 + 检测,输出 JSON。

用法:
  python sr_parse.py <脚本文件路径>
  cat xxx.sh | python sr_parse.py          # 从标准输入读
  python sr_parse.py --issues-only <file>  # 只要检测结果

依赖仓库代码(parser.py/rules.py),通过 SR_REPO 或默认 ~/script-reader 定位。
需要 tree-sitter:优先用 ~/script-reader/.venv/bin/python 运行本脚本。
"""
import json
import os
import sys

REPO = os.environ.get("SR_REPO", os.path.expanduser("~/script-reader"))
sys.path.insert(0, REPO)

from parser import parse_shell  # noqa: E402
from rules import analyze       # noqa: E402


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    issues_only = "--issues-only" in sys.argv

    if args:
        with open(args[0], encoding="utf-8") as f:
            code = f.read()
    else:
        code = sys.stdin.read()

    if not code.strip():
        print(json.dumps({"error": "输入为空"}, ensure_ascii=False))
        sys.exit(1)

    result = parse_shell(code)
    result["issues"] = analyze(code)
    if issues_only:
        result = {"issues": result["issues"]}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
