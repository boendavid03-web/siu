# -*- coding: utf-8 -*-
"""SIU 2.3 Studio HTTP 路由（功能工坊）。

设计原则：
- 本模块**不认识** proxy 内部任何函数：uid 由调用方（proxy 的 hook）算好传进来，
  响应统一走 handler 已有的 `_json` / `_cors`，这样单测可以拿假 handler 直接驱动。
- 所有落库都经 `StudioStore`，跨用户一律 404，不泄露"模块是否存在"。
- 安装 / 升级必须两阶段：先 preview 拿 plan_token，再 install/upgrade 带 token 提交，
  防止"模型一次输出直接生效"。
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Optional

from .manifest import ManifestError, manifest_diff, validate_manifest
from .store import StudioStore

try:  # 生成线并行开发，缺了也不影响已有功能
    from . import nl as studio_nl
except Exception:  # noqa: BLE001
    studio_nl = None

try:  # 权限策略层（显式授权）；缺失时退回"存储层 uid 隔离"的旧行为
    from . import permissions as studio_perms
except Exception:  # noqa: BLE001
    studio_perms = None

VERSION = "2.3.0"
PREFIX = "/studio"
PLAN_TTL = 600  # 秒

ROOT = Path(__file__).resolve().parent.parent
# 静态前端资源：契约 §2 第 16 行。入口在仓库根，渲染层与安装层在 studio_ui/ 下。
_STATIC_JS = {
    "/studio/ui.js": ROOT / "studio_ui.js",
    "/studio/render.js": ROOT / "studio_ui" / "render.js",
    "/studio/install.js": ROOT / "studio_ui" / "install.js",
}

_PLANS: dict[str, dict] = {}
_PLANS_LOCK = threading.Lock()
_STORES: dict[str, StudioStore] = {}
_STORES_LOCK = threading.Lock()


# ---------------------------------------------------------------- 基础设施

def db_path() -> Path:
    env = str(os.environ.get("SIU_STUDIO_DB") or "").strip()
    if env:
        return Path(env)
    return ROOT / "studio_data" / "studio.db"


def get_store() -> StudioStore:
    """按 db 路径缓存 store（测试换 SIU_STUDIO_DB 即可拿到干净库）。"""
    key = str(db_path())
    with _STORES_LOCK:
        store = _STORES.get(key)
        if store is None:
            try:  # 首次运行时 studio_data/ 还不存在，sqlite 不会自己建目录
                Path(key).parent.mkdir(parents=True, exist_ok=True)
            except OSError:
                pass
            store = StudioStore(key)
            _STORES[key] = store
        return store


def reset_for_tests() -> None:
    with _STORES_LOCK:
        _STORES.clear()
    with _PLANS_LOCK:
        _PLANS.clear()


def _digest(payload) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _issue_plan(uid: str, action: str, manifest: dict, module_id: str = "") -> str:
    token = _digest({"u": uid, "a": action, "m": manifest, "id": module_id, "t": time.time()})
    now = time.time()
    with _PLANS_LOCK:
        for key in [k for k, v in _PLANS.items() if now - v.get("created", 0) > PLAN_TTL]:
            _PLANS.pop(key, None)
        _PLANS[token] = {"uid": uid, "action": action, "module_id": module_id,
                         "manifest": manifest, "created": now}
    return token


def _consume_plan_detail(uid: str, action: str, token: str, manifest: dict,
                         module_id: str = "") -> str:
    """消费预览凭证；失败时返回原因码（``ok`` 表示成功）。

    - ``plan_missing``：没带 token
    - ``plan_expired``：过期或不存在（含已被用过）
    - ``plan_mismatch``：token 对不上（别人 / 别的动作 / 别的模块 / 内容被改）
    """
    if not str(token or "").strip():
        return "plan_missing"
    with _PLANS_LOCK:
        plan = _PLANS.pop(str(token or ""), None)
    if not isinstance(plan, dict):
        return "plan_expired"
    if plan.get("uid") != uid or plan.get("action") != action:
        return "plan_mismatch"
    if module_id and plan.get("module_id") != module_id:
        return "plan_mismatch"
    if time.time() - float(plan.get("created") or 0) > PLAN_TTL:
        return "plan_expired"
    # token 绑定的内容必须与提交内容一致，避免"预览 A、安装 B"
    if _digest(plan.get("manifest")) != _digest(manifest):
        return "plan_mismatch"
    return "ok"


def _consume_plan(uid: str, action: str, token: str, manifest: dict, module_id: str = "") -> bool:
    return _consume_plan_detail(uid, action, token, manifest, module_id) == "ok"


_PLAN_ERROR_TEXT = {
    "plan_missing": ("缺少预览凭证（plan_token），请先点「预览」再安装", "plan_missing"),
    "plan_expired": ("预览已过期或已使用，请重新预览后再安装", "plan_expired"),
    "plan_mismatch": ("预览内容与当前提交不一致（或不是同一次预览），请重新预览", "plan_mismatch"),
}


def _bad(handler, status: int, error: str, **extra):
    """错误响应统一出口：`status` 是 HTTP 码，`code` 留给业务错误码（别重名）。"""
    body = {"ok": False, "error": error}
    body.update(extra)
    handler._json(status, body)
    return True


def _manifest_error(handler, exc: ManifestError):
    return _bad(handler, 400, str(exc) or "模块定义不合法",
                code="manifest_invalid", errors=list(getattr(exc, "errors", []) or []))


def _declaration_problems(manifest: dict) -> list:
    """安装前的权限声明体检（权限层缺失时视为通过）。"""
    if studio_perms is None:
        return []
    try:
        return list(studio_perms.check_declaration(manifest) or [])
    except Exception:  # noqa: BLE001 fail-closed：体检崩了就按拒绝处理
        return ["权限声明无法校验"]


def _deny(handler, exc) -> bool:
    """把权限层的拒绝翻译成 HTTP：只读模块 403，其余一概 404（不泄露存在性）。"""
    reason = str(getattr(exc, "reason", "") or "")
    if reason == "write_disabled":
        return _bad(handler, 403, "这个模块声明为只读，不能写入",
                    code="permission_denied")
    return _bad(handler, 404, "模块不存在", code="not_found")


def _allow_write(handler, uid: str, module: dict | None) -> bool:
    """写操作前的显式授权；返回 False 表示已写出错误响应。"""
    if studio_perms is None or not module:
        return True
    try:
        studio_perms.require_write(uid, str(module.get("user_id") or uid),
                                   module.get("manifest"))
        return True
    except Exception as exc:  # noqa: BLE001 一律 fail-closed
        _deny(handler, exc)
        return False


def _checks(manifest: dict) -> list[dict]:
    """安装预览里给人看的检查项（不是校验器本身，校验已经抛错了）。"""
    fields = manifest.get("schema", {}).get("fields", [])
    comps = manifest.get("layout", {}).get("components", [])
    perms = manifest.get("permissions", {})
    return [
        {"name": "字段定义", "ok": bool(fields), "detail": "%d 个字段" % len(fields)},
        {"name": "界面组件", "ok": bool(comps), "detail": "、".join(
            str(c.get("type")) for c in comps if isinstance(c, dict))},
        {"name": "权限最小化", "ok": perms.get("network", "none") == "none"
         and not perms.get("tools"), "detail": "无网络、无工具、仅本模块数据"},
        {"name": "不含可执行内容", "ok": True, "detail": "声明式组件，无脚本"},
    ]


def _summary(module: dict) -> dict:
    if not isinstance(module, dict):
        return {}
    return {k: module.get(k) for k in
            ("id", "name", "icon", "version", "board", "kind", "description",
             "active", "created_at", "updated_at", "record_count")}


def _resolve_manifest(payload: dict) -> dict:
    """请求体里可以直接给 manifest，也可以给一句 description。

    （保留给既有调用方；preview 路由已走下方带 LLM 注入的新流程。）
    """
    raw = payload.get("manifest")
    if isinstance(raw, dict):
        return validate_manifest(raw)
    desc = str(payload.get("description") or "").strip()
    if not desc:
        raise ManifestError("请描述你要的功能，或提供模块定义")
    if studio_nl is not None:
        return validate_manifest(studio_nl.describe_to_manifest(
            desc, kind_hint=payload.get("kind")))
    raise ManifestError("自然语言生成模块不可用（nl 模块缺失）")


# --------------------------------------------------------------------------- #
# Studio LLM 受控注入（P1 最小可用版）
#
# 护栏（缺一不可）：
# - 显式开关 ``SIU_STUDIO_LLM=1`` 才允许出站；开关关闭时 callable=None，
#   行为与旧版完全一致（模板 / 规则降级，不报错、不打任何付费接口）。
# - 默认**不带私人上下文**：出站 body 只有一条 user 消息（prompt 本身），
#   不拼记忆、画像、历史对话。
# - 超时 ``SIU_STUDIO_LLM_TIMEOUT``（默认 20s）；单次预算上限
#   ``SIU_STUDIO_LLM_MAX_TOKENS``（默认 512）。
# - 调用异常 / 产出非法由 generator / editor 降级到模板 / 规则；这里只记录、归因。
# --------------------------------------------------------------------------- #

_LLM_SWITCH_ENV = "SIU_STUDIO_LLM"
_LLM_TIMEOUT_DEFAULT = 20.0
_LLM_MAX_TOKENS_DEFAULT = 2048  # 推理型模型会先花 token 思考，512 会被吃光导致空正文


def _env_flag(name: str) -> bool:
    return str(os.environ.get(name) or "").strip().lower() in ("1", "true", "on", "yes")


def _switch_state() -> str:
    """开关状态：``off`` 仅当显式 SIU_STUDIO_LLM=0/false/off；其余（含未设置）为 ``auto``。

    用户不需要配任何环境变量：settings.json 里有可用模型时默认就走模型。
    """
    raw = os.environ.get(_LLM_SWITCH_ENV)
    if raw is None or str(raw).strip() == "":
        return "auto"
    return "on" if _env_flag(_LLM_SWITCH_ENV) else "off"


def _settings_llm_config() -> Optional[dict]:
    """从应用配置（settings.json → proxy 的 CONFIG）取模型配置。

    键名以 ``siu_deepseek_proxy.load_config`` 的产出为准：base_url / model /
    provider / api_key（DPAPI 已在该函数里解密，此处只读结果，不落盘不打印）。
    """
    cfg = None
    try:  # 延迟导入：routes 由 proxy 导入，模块加载期不能反向依赖
        import siu_deepseek_proxy as proxy  # noqa: PLC0415
        cfg = getattr(proxy, "CONFIG", None)
    except Exception:  # noqa: BLE001 独立运行时（测试）没有 proxy 也能启动
        cfg = None
    if not isinstance(cfg, dict):
        return None
    base_url = str(cfg.get("base_url") or "").strip().rstrip("/")
    model = str(cfg.get("model") or "").strip()
    if not base_url or not model:
        return None
    return {"base_url": base_url, "model": model,
            "provider": str(cfg.get("provider") or "").strip().lower(),
            "api_key": str(cfg.get("api_key") or "").strip()}


def _studio_llm_config() -> Optional[dict]:
    """取模型配置；优先级：环境变量 > settings.json；远程无密钥时拒绝出站。"""
    if _switch_state() == "off":
        return None
    env_base = str(os.environ.get("SIU_LLM_BASE_URL") or "").strip().rstrip("/")
    env_model = str(os.environ.get("SIU_LLM_MODEL") or "").strip()
    base_url, model = env_base, env_model
    provider = str(os.environ.get("SIU_LLM_PROVIDER") or "").strip().lower()
    api_key = str(os.environ.get("SIU_LLM_API_KEY")
                  or os.environ.get("DEEPSEEK_API_KEY") or "").strip()
    if not base_url or not model:
        fallback = _settings_llm_config()
        if fallback is None:
            return None
        base_url = base_url or fallback["base_url"]
        model = model or fallback["model"]
        provider = provider or fallback["provider"]
        api_key = api_key or fallback["api_key"]
    host = urllib.parse.urlparse(base_url).hostname or ""
    local_host = host in ("127.0.0.1", "localhost", "::1")
    # 远程付费端点没有密钥 → 绝不出站；本地（ollama / 回环）允许无 key。
    if not api_key and provider != "ollama" and not local_host:
        return None
    try:
        timeout = float(os.environ.get("SIU_STUDIO_LLM_TIMEOUT") or _LLM_TIMEOUT_DEFAULT)
    except ValueError:
        timeout = _LLM_TIMEOUT_DEFAULT
    try:
        max_tokens = int(os.environ.get("SIU_STUDIO_LLM_MAX_TOKENS")
                         or _LLM_MAX_TOKENS_DEFAULT)
    except ValueError:
        max_tokens = _LLM_MAX_TOKENS_DEFAULT
    return {"base_url": base_url, "model": model, "api_key": api_key,
            "provider": provider, "timeout": timeout, "max_tokens": max_tokens}


def _build_studio_llm(cfg: Optional[dict]) -> tuple[Optional[Callable[[str], str]], dict]:
    """构造 ``(callable, recorder)``；``cfg=None`` 时返回 ``(None, 空 recorder)``。"""
    recorder: dict = {"attempts": 0, "called": False, "last_reply": "", "error": "",
                      "error_kind": ""}
    if cfg is None:
        return None, recorder

    def callable(prompt: str) -> str:
        recorder["attempts"] += 1
        # 护栏：出站只带这一条 prompt，不附加记忆 / 画像 / 历史。
        body = {
            "model": cfg["model"],
            "stream": False,
            "temperature": 0,
            "max_tokens": cfg["max_tokens"],
            "messages": [{"role": "user", "content": str(prompt or "")}],
        }
        if cfg.get("provider") == "deepseek":
            # 关掉“先思考”：推理 token 会把结构化输出的预算吃掉，正文变空
            body["thinking"] = {"type": "disabled"}
        headers = {"Content-Type": "application/json"}
        if cfg["api_key"]:
            headers["Authorization"] = "Bearer " + cfg["api_key"]
        req = urllib.request.Request(
            cfg["base_url"] + "/chat/completions",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=cfg["timeout"]) as resp:
                data = json.loads(resp.read().decode("utf-8") or "{}")
            reply = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            if not str(reply).strip():
                recorder["error_kind"] = "empty"
                recorder["error"] = "empty content"
                raise RuntimeError("model_empty")
            recorder["called"] = True
            recorder["last_reply"] = str(reply)
            return str(reply)
        except Exception as exc:  # noqa: BLE001 交回 generator/editor 走降级
            recorder["error"] = "%r" % exc
            recorder["error_kind"] = _classify_llm_error(exc)
            raise

    return callable, recorder


def _classify_llm_error(exc) -> str:
    """把模型调用异常归成可读类别（给用户看，不暴露内部路径）。"""
    status = getattr(exc, "code", None)
    if status in (401, 403):
        return "auth"
    if status == 402:
        return "quota"
    if status == 429:
        return "rate_limit"
    if isinstance(exc, (TimeoutError,)) or "timed out" in str(exc).lower():
        return "timeout"
    if isinstance(exc, urllib.error.HTTPError):
        return "http"
    if "model_empty" in str(exc):
        return "empty"
    return "network"


_LLM_ERROR_TEXT = {
    "auth": "API Key 无效或已过期，请在设置里更换",
    "quota": "模型额度不足，请充值或在设置里更换 Key",
    "rate_limit": "模型服务限流，请稍后重试",
    "timeout": "模型响应超时，请稍后重试",
    "network": "无法连接模型服务，请检查网络或代理设置",
    "http": "模型服务返回错误",
    "empty": "模型没返回正文（可能被截断），请重试",
}


#: 连续降级计数（进程内）：≥3 时告诉用户“模型不稳定，已用模板”。
_LLM_STREAK = {"count": 0}


def _model_outcome(origin: str, recorder: dict) -> tuple[str, str, bool]:
    """返回 ``(manifest_source, fallback_reason, model_unstable)``。

    - ``manifest_source``：``model`` / ``template``（给前端角标用）。
    - ``fallback_reason``：降级原因的人话；模型成功时为空串。
    - ``model_unstable``：连续 3 次「调用过模型但没采纳」→ True。
    """
    used_model = origin == "llm"
    if used_model:
        _LLM_STREAK["count"] = 0
        return "model", "", False

    attempted = recorder.get("attempts", 0) > 0
    if attempted:
        kind = recorder.get("error_kind") or ""
        reason = _LLM_ERROR_TEXT.get(kind) or "模型输出不符合模块定义"
        _LLM_STREAK["count"] += 1
    else:
        reason = "未配置可用模型（设置里填 Key 后可用模型生成）"
    return "template", reason, _LLM_STREAK["count"] >= 3


def _attribute_origin(result: dict, recorder: dict, *, mode: str) -> str:
    """判断 manifest 来自 ``llm`` / 模板 / 规则。

    - ``mode="preview"`` 兜底标签 ``template``；``mode="revise"`` 兜底标签 ``rule``。
    - 模型被采纳的判据：最后一次回复能解析出合法 manifest，且核心结构与结果一致。
    """
    if not recorder["called"]:
        return "template" if mode == "preview" else "rule"
    parsed: Optional[dict] = None
    if studio_nl is not None:
        try:
            parsed = studio_nl.manifest_from_llm_text(recorder["last_reply"])
        except Exception:  # noqa: BLE001
            parsed = None
    if parsed is None:
        return "template" if mode == "preview" else "rule"
    if _digest(parsed) == _digest(result):
        return "llm"
    # revise 会 bump 版本号（与时间戳），按核心结构比对
    if mode == "revise":
        keys = ("id", "kind", "board", "schema", "layout")
        proj = lambda m: {k: m.get(k) for k in keys}  # noqa: E731
        if _digest(proj(parsed)) == _digest(proj(result)):
            return "llm"
    return "template" if mode == "preview" else "rule"


def _log_manifest_origin(route: str, origin: str, recorder: dict) -> None:
    """出站 / 降级归因日志；stderr 不进响应，失败静默。"""
    try:
        line = "[studio] manifest_by=%s attempts=%d route=%s" % (
            origin, recorder.get("attempts", 0), route)
        if recorder.get("error"):
            line += " error=" + recorder["error"]
        sys.stderr.write(line + "\n")
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------- 文件服务

def _serve_ui_js(handler, name: str) -> bool:
    path = _STATIC_JS.get(name)
    try:
        data = path.read_bytes() if path else None
    except OSError:
        data = None
    if data is None:
        handler._json(404, {"ok": False, "error": "前端资源不存在", "code": "not_found"})
        return True
    handler.send_response(200)
    handler._cors()
    handler.send_header("Content-Type", "application/javascript; charset=utf-8")
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("Content-Length", str(len(data)))
    handler.end_headers()
    handler.wfile.write(data)
    return True


# ---------------------------------------------------------------- 路由

def handle(handler, path: str, method: str, uid: str = "") -> bool:
    """已处理返回 True（响应已写出）；不是 /studio 路径返回 False。"""
    if not path.startswith(PREFIX):
        return False
    method = (method or "GET").upper()

    if path in _STATIC_JS:
        return _serve_ui_js(handler, path)

    if not uid:
        return _bad(handler, 401, "请先登录", code="unauthorized")

    store = get_store()
    rest = path[len(PREFIX):].strip("/")
    parts = [urllib.parse.unquote(p) for p in rest.split("/") if p]
    query = urllib.parse.parse_qs(handler.path.split("?", 1)[1]) if "?" in handler.path else {}

    try:
        # --- /studio/health
        if parts == ["health"] and method == "GET":
            items = store.list_modules(uid)
            handler._json(200, {"ok": True, "version": VERSION, "modules": len(items)})
            return True

        # --- /studio/modules
        if parts == ["modules"] and method == "GET":
            handler._json(200, {"ok": True, "items": store.list_modules(uid)})
            return True

        # --- /studio/preview
        if parts == ["preview"] and method == "POST":
            payload, err = handler._json_body()
            if err:
                return _bad(handler, 400, err, code="bad_request")
            llm_callable, recorder = _build_studio_llm(_studio_llm_config())
            try:
                raw = payload.get("manifest")
                if isinstance(raw, dict):
                    # 请求体直接给 manifest：不经模型，也不做模板匹配。
                    manifest = validate_manifest(raw)
                    origin = "direct"
                else:
                    desc = str(payload.get("description") or "").strip()
                    if not desc:
                        raise ManifestError("请描述你要的功能，或提供模块定义")
                    if studio_nl is None:
                        raise ManifestError("自然语言生成模块不可用（nl 模块缺失）")
                    manifest = studio_nl.describe_to_manifest(
                        desc, llm=llm_callable, kind_hint=payload.get("kind"))
                    origin = _attribute_origin(manifest, recorder, mode="preview")
            except ManifestError as exc:
                return _manifest_error(handler, exc)
            _log_manifest_origin("preview", origin, recorder)
            source, fallback_reason, unstable = _model_outcome(origin, recorder)
            problems = _declaration_problems(manifest)
            if problems:
                return _bad(handler, 400, "模块申请的权限超出允许范围",
                            code="install_rejected", errors=problems)
            token = _issue_plan(uid, "install", manifest)
            handler._json(200, {"ok": True, "manifest": manifest,
                                "checks": _checks(manifest), "plan_token": token,
                                "manifest_by": origin,
                                "manifest_source": source,
                                "fallback_reason": fallback_reason,
                                "model_unstable": unstable,
                                "llm_attempts": recorder["attempts"]})
            return True

        # --- /studio/install
        if parts == ["install"] and method == "POST":
            payload, err = handler._json_body()
            if err:
                return _bad(handler, 400, err, code="bad_request")
            raw_manifest = payload.get("manifest")
            if raw_manifest in (None, "", {}):
                return _bad(handler, 400,
                            "缺少模块定义（manifest）。请先「预览」，再点「安装」。",
                            code="manifest_missing")
            try:
                manifest = validate_manifest(raw_manifest or {})
            except ManifestError as exc:
                return _manifest_error(handler, exc)
            problems = _declaration_problems(manifest)
            if problems:
                return _bad(handler, 400, "模块申请的权限超出允许范围",
                            code="install_rejected", errors=problems)
            plan_state = _consume_plan_detail(uid, "install", payload.get("plan_token"), manifest)
            if plan_state != "ok":
                text, code = _PLAN_ERROR_TEXT.get(plan_state,
                                                 ("预览凭证无效，请重新预览", "plan_required"))
                return _bad(handler, 400, text, code=code)
            try:
                module = store.create_module(uid, manifest)
            except ValueError as exc:
                return _bad(handler, 409, "同名模块已存在，请改名或先删除", code=str(exc) or "module_exists")
            handler._json(200, {"ok": True, "module": _summary(module)})
            return True

        if len(parts) >= 2 and parts[0] == "modules":
            mid = parts[1]
            tail = parts[2:]

            if not tail:
                if method == "GET":
                    module = store.get_module(uid, mid)
                    if not module:
                        return _bad(handler, 404, "模块不存在", code="not_found")
                    handler._json(200, {"ok": True, "manifest": module.get("manifest"),
                                        "module": _summary(module)})
                    return True
                return _bad(handler, 405, "method not allowed", code="method")

            # --- 记录
            if tail[0] == "records":
                if len(tail) == 1 and method == "GET":
                    try:
                        limit = int((query.get("limit") or ["50"])[0])
                        offset = int((query.get("offset") or ["0"])[0])
                    except ValueError:
                        return _bad(handler, 400, "分页参数不合法", code="bad_request")
                    q = str((query.get("q") or [""])[0])
                    data = store.list_records(uid, mid, limit=max(1, min(limit, 200)),
                                              offset=max(0, offset), q=q)
                    if data is None:
                        return _bad(handler, 404, "模块不存在", code="not_found")
                    data["ok"] = True
                    handler._json(200, data)
                    return True

                if len(tail) == 1 and method == "POST":
                    payload, err = handler._json_body()
                    if err:
                        return _bad(handler, 400, err, code="bad_request")
                    module = store.get_module(uid, mid)
                    if not module:
                        return _bad(handler, 404, "模块不存在", code="not_found")
                    if not _allow_write(handler, uid, module):
                        return True
                    try:
                        record = store.create_record(uid, mid, payload.get("data") or {})
                    except ManifestError as exc:
                        return _bad(handler, 400, str(exc) or "记录不合法",
                                    code="record_invalid",
                                    field_errors=dict(getattr(exc, "fields", {}) or {}))
                    if record is None:
                        return _bad(handler, 404, "模块不存在", code="not_found")
                    handler._json(200, {"ok": True, "record": record})
                    return True

                if len(tail) >= 2:
                    rid = tail[1]
                    if len(tail) == 2 and method == "POST":
                        payload, err = handler._json_body()
                        if err:
                            return _bad(handler, 400, err, code="bad_request")
                        module = store.get_module(uid, mid)
                        if not module:
                            return _bad(handler, 404, "模块不存在", code="not_found")
                        if not _allow_write(handler, uid, module):
                            return True
                        try:
                            record = store.update_record(uid, mid, rid, payload.get("data") or {})
                        except ManifestError as exc:
                            return _bad(handler, 400, str(exc) or "记录不合法",
                                        code="record_invalid",
                                        field_errors=dict(getattr(exc, "fields", {}) or {}))
                        if record is None:
                            return _bad(handler, 404, "记录不存在", code="not_found")
                        handler._json(200, {"ok": True, "record": record})
                        return True
                    if len(tail) == 3 and tail[2] == "delete" and method == "POST":
                        module = store.get_module(uid, mid)
                        if not module:
                            return _bad(handler, 404, "模块不存在", code="not_found")
                        if not _allow_write(handler, uid, module):
                            return True
                        ok = store.delete_record(uid, mid, rid)
                        if not ok:
                            return _bad(handler, 404, "记录不存在", code="not_found")
                        handler._json(200, {"ok": True})
                        return True

            # --- 自然语言修改
            if tail == ["revise"] and method == "POST":
                payload, err = handler._json_body()
                if err:
                    return _bad(handler, 400, err, code="bad_request")
                module = store.get_module(uid, mid)
                if not module:
                    return _bad(handler, 404, "模块不存在", code="not_found")
                old = module.get("manifest") or {}
                instruction = str(payload.get("instruction") or "").strip()
                if not instruction:
                    return _bad(handler, 400, "请说清楚要怎么改", code="bad_request")
                llm_callable, recorder = _build_studio_llm(_studio_llm_config())
                try:
                    if studio_nl is None:
                        raise ManifestError("自然语言修改不可用（nl 模块缺失）")
                    new = validate_manifest(studio_nl.revise_manifest(
                        old, instruction, llm=llm_callable))
                    origin = _attribute_origin(new, recorder, mode="revise")
                except ManifestError as exc:
                    return _manifest_error(handler, exc)
                _log_manifest_origin("revise", origin, recorder)
                source, fallback_reason, unstable = _model_outcome(origin, recorder)
                token = _issue_plan(uid, "upgrade", new, mid)
                handler._json(200, {"ok": True, "manifest": new,
                                    "diff": manifest_diff(old, new), "plan_token": token,
                                    "manifest_by": origin,
                                    "manifest_source": source,
                                    "fallback_reason": fallback_reason,
                                    "model_unstable": unstable,
                                    "llm_attempts": recorder["attempts"]})
                return True

            # --- 升级
            if tail == ["upgrade"] and method == "POST":
                payload, err = handler._json_body()
                if err:
                    return _bad(handler, 400, err, code="bad_request")
                if payload.get("manifest") in (None, "", {}):
                    return _bad(handler, 400,
                                "缺少模块定义（manifest）。请先「预览变更」，再点「升级」。",
                                code="manifest_missing")
                try:
                    new = validate_manifest(payload.get("manifest") or {})
                except ManifestError as exc:
                    return _manifest_error(handler, exc)
                plan_state = _consume_plan_detail(uid, "upgrade", payload.get("plan_token"), new, mid)
                if plan_state != "ok":
                    text, code = _PLAN_ERROR_TEXT.get(plan_state,
                                                     ("预览凭证无效，请重新预览", "plan_required"))
                    return _bad(handler, 400, text, code=code)
                current = store.get_module(uid, mid)
                if not current:
                    return _bad(handler, 404, "模块不存在", code="not_found")
                if not _allow_write(handler, uid, current):
                    return True
                module = store.update_module(uid, mid, new)
                if not module:
                    return _bad(handler, 404, "模块不存在", code="not_found")
                handler._json(200, {"ok": True, "module": _summary(module)})
                return True

            # --- 版本
            if tail == ["versions"] and method == "GET":
                module = store.get_module(uid, mid)
                if not module:
                    return _bad(handler, 404, "模块不存在", code="not_found")
                handler._json(200, {"ok": True, "items": store.list_versions(uid, mid),
                                    "current": module.get("version")})
                return True

            if tail == ["rollback"] and method == "POST":
                payload, err = handler._json_body()
                if err:
                    return _bad(handler, 400, err, code="bad_request")
                version = str(payload.get("version") or "").strip()
                current = store.get_module(uid, mid)
                if not current:
                    return _bad(handler, 404, "模块不存在", code="not_found")
                if not _allow_write(handler, uid, current):
                    return True
                module = store.rollback(uid, mid, version)
                if not module:
                    return _bad(handler, 404, "该版本不存在", code="not_found")
                kept = store.list_records(uid, mid, limit=1).get("total", 0)
                handler._json(200, {"ok": True, "manifest": module.get("manifest"),
                                    "current": module.get("version"), "records_kept": kept})
                return True

            # --- 启用 / 停用
            if tail == ["toggle"] and method == "POST":
                payload, err = handler._json_body()
                if err:
                    return _bad(handler, 400, err, code="bad_request")
                current = store.get_module(uid, mid)
                if not current:
                    return _bad(handler, 404, "模块不存在", code="not_found")
                if not _allow_write(handler, uid, current):
                    return True
                module = store.set_active(uid, mid, bool(payload.get("active")))
                if not module:
                    return _bad(handler, 404, "模块不存在", code="not_found")
                handler._json(200, {"ok": True, "module": _summary(module)})
                return True

            # --- 删除
            if tail == ["delete"] and method == "POST":
                payload, err = handler._json_body()
                if err:
                    return _bad(handler, 400, err, code="bad_request")
                current = store.get_module(uid, mid)
                if not current:
                    return _bad(handler, 404, "模块不存在", code="not_found")
                if not _allow_write(handler, uid, current):
                    return True
                ok = store.delete_module(uid, mid, purge_data=bool(payload.get("purge_data")))
                if not ok:
                    return _bad(handler, 404, "模块不存在", code="not_found")
                handler._json(200, {"ok": True})
                return True

        return _bad(handler, 404, "接口不存在", code="not_found")
    except Exception as exc:  # noqa: BLE001 单模块异常不能拖垮整个后端
        try:
            import sys
            sys.stderr.write("[studio] %s %s 失败：%r\n" % (method, path, exc))
        except Exception:  # noqa: BLE001
            pass
        return _bad(handler, 500, "模块工作台内部错误：%s" % str(exc)[:120], code="studio_error")
