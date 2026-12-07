# -*- coding: utf-8 -*-
"""SIU 2.3 Studio · 模块级权限隔离策略层（契约 §1.5 / §2 / §4）。

本模块是一条**纯策略线**：只依据传入的 uid、模块归属（store 里的 user_id）
与 manifest 声明做授权判定，不读数据库、不发 HTTP、不执行用户内容。
为避免循环依赖，本模块**禁止** import ``routes`` / ``store`` / ``proxy``，
只使用 Python 标准库。

关于「为什么不区分 403 / 404」：
    契约 §2 规定，跨账号访问与模块不存在**一律回 404 ``not_found``**，
    而不是「存在但无权 → 403、不存在 → 404」。原因是：一旦两种失败行为
    可被区分，攻击者就能靠响应差异逐个探测出「哪些模块 ID 在本账号之外
    真实存在」，构成存在性侧信道。因此策略层对「跨账号」和「不存在」返回
    同一种拒绝（``not_found``），只有在**已确认是本人模块**之后，才进一步
    区分「写入被声明禁用」（``write_disabled``，路由回 403）。

fail-closed 原则：
    任何脏输入（``None``、非 dict、缺字段、类型错乱）都按**拒绝**处理；
    策略函数内部不主动抛业务异常，除参数本身类型错误外不向上冒泡。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

POLICY_VERSION = 1

# ---------------------------------------------------------------- 白名单（与契约 §1.5 对齐）

# permissions 顶层允许出现的键
_ALLOWED_PERM_KEYS: set[str] = {"read", "write", "tools", "network"}
# read 子对象允许出现的键
_ALLOWED_READ_KEYS: set[str] = {"own_data", "memory", "profile", "local_files"}
# write 子对象允许出现的键
_ALLOWED_WRITE_KEYS: set[str] = {"own_data"}

# 契约 §1.5 第一版强制：network 只允许 none，tools 必须为空。
_ALLOWED_NETWORK = "none"

# 记忆类型白名单：与 siu_memory.engine.VALID_TYPES 对齐；
# 此处本地硬编码一份，是为了保持本策略层对记忆/画像子系统零依赖。
ALLOWED_MEMORY_TYPES: set[str] = {
    "semantic", "episodic", "preference", "goal",
    "task", "reflection", "interaction",
}

# 画像维度白名单：与 siu_user_model.DIMENSIONS 对齐（理由同上）。
ALLOWED_PROFILE_DIMS: set[str] = {
    "basic", "role", "interest_long", "interest_short", "project",
    "goal_long", "goal_short", "skill", "habit", "interaction_pref",
    "idea", "experience",
}

# PermissionDenied.reason 允许的取值（契约 §2 错误码表的策略侧映射）
_VALID_REASONS: set[str] = {
    "not_found",          # 模块不存在 / 跨账号（路由回 404，不泄露存在性）
    "write_disabled",     # 本人模块但 write.own_data=false（路由回 403）
    "plan_required",      # 缺/过期/不匹配 plan_token（令牌线使用，策略层预留）
    "install_rejected",   # 非法声明被安装校验拒绝（声明线使用，策略层预留）
}


class PermissionDenied(Exception):
    """授权失败。

    - ``reason``：拒绝原因，取值见 ``_VALID_REASONS``；
      路由层据此映射到契约 §2 的 HTTP 状态码与 ``code``。
    - ``detail``：人类可读的补充说明，仅用于日志/调试，不回显给前端。
    """

    reason: str
    detail: str

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(detail or reason)
        self.reason = reason if reason in _VALID_REASONS else "not_found"
        self.detail = detail


# ---------------------------------------------------------------- 内部工具

def _as_bool(value: Any, default: bool) -> bool:
    """严格布尔取值：只认真布尔 ``True``；不做隐式类型转换（契约 §1.7）。

    缺省（键不存在）时返回 ``default``；传入 1 / "yes" / 非空串都算 False，
    避免脏输入被悄悄放行。
    """
    if value is None:
        return default
    return isinstance(value, bool) and value


def _default_permissions() -> dict[str, Any]:
    """§1.5 缺省权限：读/写本人数据允许，其余敏感读取全关，无工具、无网络。"""
    return {
        "read": {
            "own_data": True,
            "memory": False,
            "profile": False,
            "local_files": False,
        },
        "write": {"own_data": True},
        "tools": [],
        "network": "none",
    }


def _normalize_permissions(raw: Any) -> dict[str, Any]:
    """把任意权限声明规范化成完整结构；脏输入一律回落到安全缺省。"""
    perms = _default_permissions()
    if not isinstance(raw, dict):
        return perms

    raw_read = raw.get("read")
    raw_read = raw_read if isinstance(raw_read, dict) else {}
    raw_write = raw.get("write")
    raw_write = raw_write if isinstance(raw_write, dict) else {}

    read = perms["read"]
    read["own_data"] = _as_bool(raw_read.get("own_data"), default=True)
    read["memory"] = _as_bool(raw_read.get("memory"), default=False)
    read["profile"] = _as_bool(raw_read.get("profile"), default=False)
    read["local_files"] = _as_bool(raw_read.get("local_files"), default=False)

    perms["write"]["own_data"] = _as_bool(
        raw_write.get("own_data"), default=True)

    tools = raw.get("tools")
    perms["tools"] = list(tools) if isinstance(tools, list) else []

    network = raw.get("network", "none")
    perms["network"] = network if isinstance(network, str) else "none"
    return perms


def _same_owner(uid: Any, module_owner: Any) -> bool:
    """身份归属判定：两者都是非空字符串且相等才算同一账号。

    ``module_owner is None`` 表示模块不存在；``uid`` 缺失/类型错乱同样 fail-closed。
    """
    if module_owner is None or uid is None:
        return False
    if not isinstance(uid, str) or not isinstance(module_owner, str):
        return False
    return uid != "" and uid == module_owner


# ---------------------------------------------------------------- 规范化

def normalize(manifest: dict) -> dict:
    """把 manifest 里的 ``permissions`` 补成完整结构并返回副本。

    - 缺 ``permissions`` 或其下任何子键：按 §1.5 缺省补齐
      （``read.own_data=True``、``write.own_data=True``，其余 False，
      ``tools=[]``，``network="none"``）。
    - ``manifest`` 为 ``None`` / 非 dict / 权限段类型非法：安全回落，不抛异常。

    返回的是新 dict，不修改入参。
    """
    if not isinstance(manifest, dict):
        return {"permissions": _default_permissions()}
    data: dict[str, Any] = dict(manifest)
    data["permissions"] = _normalize_permissions(data.get("permissions"))
    return data


# ---------------------------------------------------------------- 声明合法性

def check_declaration(manifest: dict) -> list[str]:
    """安装前的权限声明合法性别。

    返回人类可读的中文原因列表；**空列表表示合法**。
    覆盖三类非法声明（契约 §1.6 第 5 条 + 未知键）：
      1. ``network`` 不是 ``none``；
      2. ``tools`` 非空；
      3. 出现白名单之外的未知权限键。

    注意：这是「非法声明」，路由侧应映射为安装拒绝（``install_rejected``），
    而不是已安装模块的访问拒绝（``not_found`` / ``write_disabled``）。
    """
    reasons: list[str] = []

    if not isinstance(manifest, dict):
        return ["模块定义必须是对象（dict），收到 %s" % type(manifest).__name__]

    raw = manifest.get("permissions")
    if raw is None:
        # 缺省声明即合法，无需补充任何键。
        return reasons
    if not isinstance(raw, dict):
        reasons.append("permissions 必须是对象（dict）")
        return reasons

    # 1. 顶层未知键
    for key in raw:
        if key not in _ALLOWED_PERM_KEYS:
            reasons.append("出现未知权限键：%r（permissions 顶层）" % key)

    # 2. network 白名单
    network = raw.get("network", "none")
    if network != _ALLOWED_NETWORK:
        reasons.append("网络权限只允许 none，当前是 %s" % network)

    # 3. tools 必须为空数组
    tools = raw.get("tools", [])
    if not isinstance(tools, list):
        reasons.append("tools 必须是数组（array）")
    elif tools:
        reasons.append("工具调用权限只允许为空，当前声明了 %d 项" % len(tools))

    # 4. read / write 子对象未知键
    read = raw.get("read")
    if read is not None:
        if isinstance(read, dict):
            for key in read:
                if key not in _ALLOWED_READ_KEYS:
                    reasons.append("出现未知权限键：read.%s" % key)
        else:
            reasons.append("read 必须是对象（dict）")

    write = raw.get("write")
    if write is not None:
        if isinstance(write, dict):
            for key in write:
                if key not in _ALLOWED_WRITE_KEYS:
                    reasons.append("出现未知权限键：write.%s" % key)
        else:
            reasons.append("write 必须是对象（dict）")

    return reasons


# ---------------------------------------------------------------- 读 / 写授权

def can_read(uid: str, module_owner: str | None,
             manifest: dict | None) -> bool:
    """是否允许 ``uid`` 读取该模块。

    判定顺序：先过身份归属（跨账号 / 不存在 → False），再看声明的
    ``read.own_data``。任何脏输入 fail-closed 返回 False。
    """
    try:
        if not _same_owner(uid, module_owner):
            return False
        if not isinstance(manifest, dict):
            # manifest 缺失/非 dict 视为脏状态，fail-closed 拒绝。
            return False
        perms = _normalize_permissions(manifest.get("permissions"))
        return bool(perms["read"]["own_data"])
    except Exception:
        return False


def can_write(uid: str, module_owner: str | None,
              manifest: dict | None) -> bool:
    """是否允许 ``uid`` 写入该模块。

    判定顺序同 ``can_read``；本人模块再看 ``write.own_data``。
    跨账号 / 不存在 / 写入被声明禁用，一律 False。
    """
    try:
        if not _same_owner(uid, module_owner):
            return False
        if not isinstance(manifest, dict):
            # manifest 缺失/非 dict 视为脏状态，fail-closed 拒绝。
            return False
        perms = _normalize_permissions(manifest.get("permissions"))
        return bool(perms["write"]["own_data"])
    except Exception:
        return False


def require_read(uid: str, module_owner: str | None,
                 manifest: dict | None) -> None:
    """读授权断言：不满足时抛 ``PermissionDenied('not_found')``。

    与写断言保持同一口径：跨账号与不存在都报 ``not_found``，
    不在行为上区分二者，避免泄露模块存在性（见模块 docstring）。
    """
    if not can_read(uid, module_owner, manifest):
        raise PermissionDenied(
            "not_found", "模块不存在或当前账号无权访问")


def require_write(uid: str, module_owner: str | None,
                  manifest: dict | None) -> None:
    """写授权断言。

    - 跨账号 / 不存在 → ``PermissionDenied('not_found')``（与读一致，不区分）；
    - 本人模块但 ``write.own_data=False`` →
      ``PermissionDenied('write_disabled')``（路由回 403 ``permission_denied``）。
    """
    if not _same_owner(uid, module_owner):
        raise PermissionDenied(
            "not_found", "模块不存在或当前账号无权访问")
    if not can_write(uid, module_owner, manifest):
        raise PermissionDenied(
            "write_disabled", "模块声明 write.own_data=false，禁止写入记录")


# ---------------------------------------------------------------- 敏感数据可见范围

def readable_memory_types(manifest: dict) -> set[str]:
    """返回本模块允许读取的记忆类型集合。

    未声明 ``read.memory=True`` → 空集（读不到任何记忆）；
    声明为 True → 返回契约允许的记忆类型白名单全集。
    脏输入 fail-closed 返回空集。
    """
    try:
        perms = _normalize_permissions(
            manifest.get("permissions") if isinstance(manifest, dict) else None)
        read = perms.get("read")
        if not isinstance(read, dict) or read.get("memory") is not True:
            return set()
        return set(ALLOWED_MEMORY_TYPES)
    except Exception:
        return set()


def readable_profile_dims(manifest: dict) -> set[str]:
    """返回本模块允许读取的画像维度集合。

    未声明 ``read.profile=True`` → 空集；声明为 True → 画像维度白名单全集。
    脏输入 fail-closed 返回空集。
    """
    try:
        perms = _normalize_permissions(
            manifest.get("permissions") if isinstance(manifest, dict) else None)
        read = perms.get("read")
        if not isinstance(read, dict) or read.get("profile") is not True:
            return set()
        return set(ALLOWED_PROFILE_DIMS)
    except Exception:
        return set()


# ---------------------------------------------------------------- 审计记录

def audit(uid: str, action: str, module_id: str, allowed: bool,
          reason: str = "") -> dict:
    """生成一条可落盘的审计记录。

    本函数**只造记录**：不落盘、不打印、不抛异常。字段：
    ``ts``（UTC ISO8601，秒精度）/ ``uid`` / ``action`` /
    ``module_id`` / ``allowed`` / ``reason``。
    """
    return {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "uid": str(uid) if uid is not None else "",
        "action": str(action) if action is not None else "",
        "module_id": str(module_id) if module_id is not None else "",
        "allowed": bool(allowed),
        "reason": str(reason) if reason is not None else "",
    }
