"""FastAPI 后端:单文件服务。

启动: .venv/bin/python app.py   或   .venv/bin/uvicorn app:app --port 8000
打开: http://localhost:8000

接口:
  GET  /api/health     服务与模型状态
  POST /api/parse      解析脚本 → 步骤树 + mermaid + issues
  POST /api/explain    SSE 流式:整体概览 / 单步讲解
  POST /api/optimize   SSE 流式:按选中问题重写 → 新代码 + unified diff
  POST /api/generate   SSE 流式:按需求生成脚本
  POST /api/config     切换模型后端配置
"""
from __future__ import annotations

import difflib
import json
import os

from fastapi import FastAPI
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import llm
from parser import parse_python, parse_shell, parse_sql
from rules import analyze_any

app = FastAPI(title="脚本阅读器", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                   allow_headers=["*"])

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MAX_CODE_LEN = 50_000  # 个人工具,限制输入大小防止误贴超大文件


class ParseReq(BaseModel):
    code: str
    language: str = "shell"


class ExplainReq(BaseModel):
    code: str
    mode: str = "overview"          # overview | step
    step_title: str = ""
    step_code: str = ""


class OptimizeReq(BaseModel):
    code: str
    issues: list[dict] = []


class GenerateReq(BaseModel):
    requirement: str
    language: str = "shell"


class ConfigReq(BaseModel):
    backend: str | None = None
    ollama_url: str | None = None
    ollama_model: str | None = None
    openai_base_url: str | None = None
    openai_api_key: str | None = None
    openai_model: str | None = None


def _sse(generator, extra: dict | None = None):
    """把文本 generator 包成 SSE;结尾发 done 事件附带 extra 数据。"""
    def event_stream():
        try:
            buf = []
            for chunk in generator:
                buf.append(chunk)
                yield f"data: {json.dumps({'text': chunk}, ensure_ascii=False)}\n\n"
            full = "".join(buf)
            payload = {"done": True}
            if extra:
                payload.update(extra(full))
            yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)}, ensure_ascii=False)}\n\n"
    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.get("/")
def index():
    return FileResponse(os.path.join(BASE_DIR, "index.html"))


@app.get("/api/health")
def health():
    return {"status": "ok", "version": "0.1.0", "llm": llm.health()}


@app.post("/api/config")
def config(req: ConfigReq):
    llm.set_config(**req.model_dump(exclude_none=True))
    return {"ok": True, "llm": llm.health()}


@app.post("/api/parse")
def parse(req: ParseReq):
    code = req.code[:MAX_CODE_LEN]
    if req.language == "python":
        result = parse_python(code)
    elif req.language == "shell":
        result = parse_shell(code)
    elif req.language == "sql":
        result = parse_sql(code)
    else:
        return {"error": f"暂不支持 {req.language},当前支持 shell / python / sql"}
    result["issues"] = analyze_any(code, req.language)
    return result


@app.post("/api/explain")
def explain(req: ExplainReq):
    if req.mode == "step":
        prompt = llm.build_explain_prompt(req.step_title, req.step_code, req.code)
    else:
        prompt = llm.build_overview_prompt(req.code[:MAX_CODE_LEN])
    return _sse(llm.stream(prompt, llm.SYS_EXPLAIN))


@app.post("/api/optimize")
def optimize(req: OptimizeReq):
    code = req.code[:MAX_CODE_LEN]
    prompt = llm.build_optimize_prompt(code, req.issues)

    def extra(full: str) -> dict:
        new_code = llm.strip_code_fence(full)
        diff = list(difflib.unified_diff(
            code.splitlines(), new_code.splitlines(),
            fromfile="原脚本", tofile="优化后", lineterm=""))
        return {"new_code": new_code, "diff": diff}

    return _sse(llm.stream(prompt, llm.SYS_OPTIMIZE), extra)


@app.post("/api/generate")
def generate(req: GenerateReq):
    prompt = llm.build_generate_prompt(req.requirement)

    def extra(full: str) -> dict:
        return {"new_code": llm.strip_code_fence(full)}

    return _sse(llm.stream(prompt, llm.SYS_GENERATE), extra)


if __name__ == "__main__":
    import uvicorn
    print("脚本阅读器已启动: http://localhost:8000")
    uvicorn.run(app, host="127.0.0.1", port=8000)
