"""LLM 模块:默认 Ollama 本地,可切任意 OpenAI 兼容接口。

配置通过环境变量或 /api/config 传入:
  SR_LLM_BACKEND   ollama(默认) | openai
  SR_OLLAMA_URL    默认 http://localhost:11434
  SR_OLLAMA_MODEL  默认 qwen3-coder:30b-a3b(本机没装会报 available=false)
  SR_OPENAI_BASE_URL / SR_OPENAI_API_KEY / SR_OPENAI_MODEL

所有生成函数都是流式 generator,yield 文本片段。
"""
from __future__ import annotations

import json
import os
from typing import Generator, Optional

import requests

CFG = {
    "backend": os.environ.get("SR_LLM_BACKEND", "ollama"),
    "ollama_url": os.environ.get("SR_OLLAMA_URL", "http://localhost:11434"),
    "ollama_model": os.environ.get("SR_OLLAMA_MODEL", "qwen3-coder:30b-a3b"),
    "openai_base_url": os.environ.get("SR_OPENAI_BASE_URL", ""),
    "openai_api_key": os.environ.get("SR_OPENAI_API_KEY", ""),
    "openai_model": os.environ.get("SR_OPENAI_MODEL", ""),
}

TIMEOUT = (5, 300)  # (连接, 读取)


def set_config(**kw):
    for k, v in kw.items():
        if k in CFG and v is not None:
            CFG[k] = v


def health() -> dict:
    if CFG["backend"] == "ollama":
        try:
            r = requests.get(f"{CFG['ollama_url']}/api/tags", timeout=3)
            models = [m["name"] for m in r.json().get("models", [])]
            installed = any(CFG["ollama_model"] in m or m in CFG["ollama_model"]
                            for m in models)
            return {
                "backend": "ollama", "model": CFG["ollama_model"],
                "available": installed,
                "hint": "" if installed else
                        f"Ollama 已运行但未找到 {CFG['ollama_model']},可用: {', '.join(models) or '无'}",
            }
        except Exception:
            return {"backend": "ollama", "model": CFG["ollama_model"],
                    "available": False,
                    "hint": "Ollama 未运行,请先启动: ollama serve"}
    return {
        "backend": "openai", "model": CFG["openai_model"],
        "available": bool(CFG["openai_base_url"] and CFG["openai_api_key"]),
        "hint": "" if CFG["openai_api_key"] else "未配置云端 API Key",
    }


def _stream_ollama(prompt: str, system: str = "") -> Generator[str, None, None]:
    payload = {
        "model": CFG["ollama_model"],
        "prompt": prompt,
        "system": system,
        "stream": True,
        "options": {"temperature": 0.3, "num_ctx": 8192},
    }
    with requests.post(f"{CFG['ollama_url']}/api/generate", json=payload,
                       stream=True, timeout=TIMEOUT) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line:
                continue
            chunk = json.loads(line)
            if chunk.get("response"):
                yield chunk["response"]
            if chunk.get("done"):
                break


def _stream_openai(prompt: str, system: str = "") -> Generator[str, None, None]:
    headers = {"Authorization": f"Bearer {CFG['openai_api_key']}"}
    payload = {
        "model": CFG["openai_model"],
        "messages": ([{"role": "system", "content": system}] if system else [])
                    + [{"role": "user", "content": prompt}],
        "stream": True, "temperature": 0.3,
    }
    url = CFG["openai_base_url"].rstrip("/") + "/chat/completions"
    with requests.post(url, json=payload, headers=headers,
                       stream=True, timeout=TIMEOUT) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line or not line.startswith(b"data:"):
                continue
            data = line[5:].strip()
            if data == b"[DONE]":
                break
            delta = json.loads(data)["choices"][0].get("delta", {})
            if delta.get("content"):
                yield delta["content"]


def stream(prompt: str, system: str = "") -> Generator[str, None, None]:
    if CFG["backend"] == "ollama":
        yield from _stream_ollama(prompt, system)
    else:
        yield from _stream_openai(prompt, system)


# ---- 提示词 ----

SYS_EXPLAIN = (
    "你是资深运维工程师,用简体中文向同事讲解脚本。"
    "要求:说人话、简洁、指出这段在整体中的作用和要注意的坑;不要逐字翻译代码;不超过 150 字。"
)

SYS_OPTIMIZE = (
    "你是资深运维工程师,负责精简重写 shell 脚本。"
    "硬性要求:1) 只输出完整的新脚本代码,不要解释;2) 保持功能语义不变;"
    "3) 去掉重复和死代码,合并冗余步骤;4) 危险操作(rm/kill 等)保留原样,不改写;"
    "5) 保持原有注释中的有效信息。"
)

SYS_GENERATE = (
    "你是资深运维工程师,根据需求写 shell 脚本。"
    "硬性要求:1) 只输出脚本代码;2) 开头 set -euo pipefail;3) 关键步骤写中文注释;"
    "4) 危险操作前加确认或保护性检查。"
)


def build_explain_prompt(step_title: str, step_code: str, full_code: str) -> str:
    return (
        f"下面是完整脚本(仅供参考上下文):\n```bash\n{full_code[:3000]}\n```\n\n"
        f"请讲解其中这一步「{step_title}」:\n```bash\n{step_code}\n```"
    )


def build_overview_prompt(full_code: str) -> str:
    return (
        f"用 3-5 句话概括这个脚本整体做什么、执行流程是什么、最需要注意什么:\n"
        f"```bash\n{full_code[:4000]}\n```"
    )


def build_optimize_prompt(full_code: str, issues: list[dict]) -> str:
    issue_text = "\n".join(f"- [{i['severity']}] {i['message']} → {i['suggestion']}"
                           for i in issues) or "未检测到明显问题,请做通用精简。"
    return (
        f"已检测到以下问题:\n{issue_text}\n\n"
        f"请重写下面的脚本,修复上述问题并保持功能不变。只输出新脚本代码:\n"
        f"```bash\n{full_code}\n```"
    )


def build_generate_prompt(requirement: str) -> str:
    return f"需求:{requirement}\n\n请写出完整可直接使用的 shell 脚本,只输出代码。"


def strip_code_fence(text: str) -> str:
    """去掉模型输出可能带的 ``` 围栏。"""
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t[3:]
        if t.rstrip().endswith("```"):
            t = t.rstrip()[:-3]
    return t.strip()
