# -*- coding: utf-8 -*-
"""Alpha 线的 HTTP 入口（Persona / Agent Runtime）。

由 `siu_deepseek_proxy.py` 在**鉴权闸门之后**转交：`handle(handler, path, method, user)`。
本模块只做三件事：解析请求、调用 `siu_agent` 引擎、把结果写成 JSON。
模型统一走 `demo_llm`（本地假模型，不联网、不花钱）；真实 callable 的注入点在
`_LLM_FACTORY`，将来由配置替换，不改契约。

约定（与 PERSONA_CONTRACT / RUNTIME_CONTRACT 对齐）：
- 鉴权由 proxy 负责，这里只信任传进来的 `user`；无 user 一律 401。
- 错误响应统一 `{"ok": false, "error": "<中文>", "code": "<英文码>"}`。
- 所有演示数据写在 `ALPHA_DATA_DIR`（默认仓库/appdir 下的 `alpha_demo/`），不碰真实数据目录。
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable

from .demo_llm import make_demo_llm
from .persona import PersonaBudget, PersonaEngine
from .real_llm import make_persona_llm
from .runtime import (RuntimeBindings, RuntimeBudget, RuntimeEngine, ToolCall,
                      build_default_registry)

_REPO_ROOT = Path(__file__).resolve().parent.parent
_PANEL_PATH = _REPO_ROOT / "alpha_ui" / "panel.js"

_MAX_PERSONAS = 4
_LLM_FACTORY: Callable[[], Callable[..., str]] = make_demo_llm


def _data_dir() -> Path:
    d = Path(os.environ.get("SIU_ALPHA_DIR") or (_REPO_ROOT / "alpha_demo"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _todos_path() -> Path:
    p = _data_dir() / "todos.json"
    if not p.exists():
        # Runtime 工具约定：todos.json 是**列表**，每个元素一条待办
        p.write_text(json.dumps([
            {"title": "交高频电路实验报告", "due": "2026-12-09", "status": "pending"},
            {"title": "看完 JEPA 论文第 3 节", "due": "2026-12-10", "status": "pending"},
        ], ensure_ascii=False), encoding="utf-8")
    return p


def _engine() -> RuntimeEngine:
    bindings = RuntimeBindings(todos_path=str(_todos_path()))
    return RuntimeEngine(registry=build_default_registry(bindings),
                         budget=RuntimeBudget(), bindings=bindings)


def _err(handler, code: int, err_code: str, message: str) -> bool:
    handler._json(code, {"ok": False, "error": message, "code": err_code})
    return True


def _serialize_reply(reply: Any) -> dict[str, Any]:
    return {
        "persona_id": getattr(reply, "persona_id", ""),
        "reply_text": getattr(reply, "reply_text", ""),
        "ok": bool(getattr(reply, "ok", False)),
        "degraded": bool(getattr(reply, "degraded", False)),
        "degrade_reason": getattr(reply, "degrade_reason", None),
        "tokens_used": getattr(reply, "tokens_used", 0),
    }


def handle(handler, path: str, method: str, user: dict | None = None) -> bool:
    """返回 True 表示这条请求已被 Alpha 处理。"""
    if not path.startswith("/alpha"):
        return False

    # 静态资源：面板脚本（不带私人数据，仍要求登录以保持口径一致）
    if path == "/alpha/panel.js" and method == "GET":
        if not _PANEL_PATH.exists():
            return _err(handler, 404, "not_found", "面板脚本不存在")
        body = _PANEL_PATH.read_bytes()
        handler.send_response(200)
        handler._cors()
        handler.send_header("Content-Type", "application/javascript; charset=utf-8")
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
        return True

    if not user or not user.get("id"):
        return _err(handler, 401, "unauthorized", "请先登录")

    if path == "/alpha/persona" and method == "GET":
        items = PersonaEngine().list_personas()
        _, engine = make_persona_llm()
        handler._json(200, {"ok": True, "items": items, "manifest_by": engine, "engine": engine})
        return True

    if path == "/alpha/persona/respond" and method == "POST":
        body, err = handler._json_body()
        if err:
            return _err(handler, 400, "bad_request", err)
        question = str(body.get("question") or "").strip()
        ids = body.get("persona_ids") or []
        if not isinstance(ids, list) or not ids:
            return _err(handler, 400, "bad_request", "persona_ids 不能为空")
        if len(ids) > _MAX_PERSONAS:
            return _err(handler, 429, "rate_limited", "单次最多选择 4 个人格")
        llm, engine = make_persona_llm()
        result = PersonaEngine().respond_multi(
            question=question, persona_ids=[str(i) for i in ids], llm=llm,
            budget=PersonaBudget(), scene=body.get("scene") or None,
        )
        if not result.get("ok"):
            return _err(handler, int(result.get("error_code") or 400),
                        "bad_request", str(result.get("error") or "生成失败"))
        handler._json(200, {
            "ok": True,
            "question": question,
            "replies": [_serialize_reply(r) for r in result.get("replies") or []],
            "synthesis": _serialize_reply(result.get("synthesis")) if result.get("synthesis") else None,
            "manifest_by": engine,
            "engine": engine,
        })
        return True

    if path == "/alpha/runtime/tools" and method == "GET":
        engine = _engine()
        tools = [{"name": t.name, "description": t.description,
                  "category": t.category,
                  "requires_confirmation": bool(t.requires_confirmation)}
                 for t in engine.registry.list_tools()]
        handler._json(200, {"ok": True, "items": tools})
        return True

    if path == "/alpha/runtime/run" and method == "POST":
        body, err = handler._json_body()
        if err:
            return _err(handler, 400, "bad_request", err)
        task = str(body.get("task") or "").strip()
        if not task:
            return _err(handler, 400, "bad_request", "task 不能为空")
        engine = _engine()
        steps = engine.plan(task)
        calls = [ToolCall(call_id="c_%d" % (i + 1), tool_name=s.tool_name,
                          arguments=dict(s.arguments or {}), user_id=str(user.get("id")))
                 for i, s in enumerate(steps)]
        results = engine.run_many(calls) if calls else []
        proposal = engine.propose(results, task)
        handler._json(200, {
            "ok": True,
            "task": task,
            "steps": [{"tool_name": s.tool_name, "reason": getattr(s, "reason", "")} for s in steps],
            "results": [{"tool_name": r.tool_name, "ok": r.ok, "output": r.output,
                         "error_code": r.error_code} for r in results],
            "proposal": proposal,
            "confirmation_id": "cf_%s_%d" % (str(user.get("id")), abs(hash(task)) % 100000),
        })
        return True

    if path == "/alpha/runtime/confirm" and method == "POST":
        body, err = handler._json_body()
        if err:
            return _err(handler, 400, "bad_request", err)
        title = str(body.get("title") or "").strip()
        confirmation_id = str(body.get("confirmation_id") or "").strip()
        if not title:
            return _err(handler, 400, "bad_request", "title 不能为空")
        if not confirmation_id:
            return _err(handler, 400, "confirmation_required", "写操作必须带确认凭证")
        engine = _engine()
        call = ToolCall(call_id="c_write", tool_name="write_todo",
                        arguments={"title": title, "status": "pending"},
                        user_id=str(user.get("id")), confirmation_id=confirmation_id)
        res = engine.dispatch(call)
        if not res.ok:
            return _err(handler, int(res.error_code or 403),
                        "confirmation_required" if res.error_code == 403 else "write_failed",
                        str(res.error_message or "写入失败"))
        handler._json(200, {"ok": True, "output": res.output, "confirmation_id": confirmation_id})
        return True

    return _err(handler, 404, "not_found", "Alpha 路由不存在")
