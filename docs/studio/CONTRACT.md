# SIU 2.3 Studio · 冻结契约（唯一权威版本）

> **状态：v2.3-frozen（2026-12-07）**。此文件冻结后不再修改；实现与测试必须与本文件一致。
> 变更流程：只能由集成线在本文件追加「变更记录」章节并升版本号，任何子线不得改本文件。
> 本文件取代 `siu_studio/CONTRACT.md`（旧文件仅作开发期草案保留，不再作为依据）。

术语白话：
- **manifest（模块描述符）**：一份 JSON，说明这个功能叫什么、存哪些字段、界面长什么样、能碰哪些数据。它只是数据，**不是代码**，系统不会执行它。
- **plan_token**：预览时服务端发的一次性通行证，安装/升级必须带上它，防止"模型直接改线上"。
- **非破坏性回滚**：把模块"长什么样"退回旧版本，但用户已经录入的数据**一条都不删**。

---

## 1. manifest 规范

### 1.1 顶层结构（规范化后的对象）

```json
{
  "schema_version": 1,
  "id": "paper-manager",
  "name": "科研论文管理",
  "icon": "▦",
  "version": "0.1.0",
  "description": "管理论文投稿进度",
  "kind": "list",
  "board": "work",
  "author": "user",
  "min_siu_version": "2.3.0",
  "schema": { "entity": "paper", "label": "论文", "fields": [ ... ] },
  "layout": { "components": [ ... ] },
  "workflows": [ ... ],
  "permissions": { ... },
  "created_at": "2026-12-07T08:24:00+00:00",
  "updated_at": "2026-12-07T08:24:00+00:00"
}
```

| 字段 | 中文 | 类型 | 必填 | 规则 |
|---|---|---|---|---|
| `schema_version` | 契约版本 | int | 否 | 固定 `1`，由系统写入 |
| `id` | 模块标识 | string | 是 | `^[a-z][a-z0-9-]{1,39}$`，账号内唯一 |
| `name` | 标题 | string | 是 | 1–20 字（按 `len()` 计） |
| `icon` | 图标 | string | 否 | 单字符或 emoji，默认 `"▦"`，长度 ≤ 4 |
| `version` | 版本 | string | 是 | `^\d+\.\d+\.\d+$` |
| `description` | 说明 | string | 否 | ≤ 200 字，默认 `""` |
| `kind` | 模块类型 | string | 是 | `list` / `form` / `cards` / `timeline` / `note` |
| `board` | 归属页 | string | 否 | `work` / `life`，默认 `work` |
| `author` | 来源 | string | 否 | 默认 `user` |
| `min_siu_version` | 最低版本 | string | 否 | 默认 `2.3.0` |
| `schema` | 字段定义 | object | 是 | 见 §1.2 |
| `layout` | 视图 | object | 否 | 见 §1.3；缺省由字段自动生成 |
| `workflows` | 工作流 | array | 否 | 见 §1.4；缺省 `[{manual/create_record}]` |
| `permissions` | 权限 | object | 否 | 见 §1.5；缺省全 false + `network:none` |
| `created_at`/`updated_at` | 时间戳 | ISO8601 | 否 | **只能系统写入**，模块声明里的值一律丢弃 |

### 1.2 `schema`（字段定义）

```json
{
  "entity": "paper",
  "label": "论文",
  "fields": [
    {"key": "title", "label": "标题", "type": "text", "required": true, "max_len": 200, "default": ""},
    {"key": "status", "label": "状态", "type": "enum", "required": false, "options": ["撰写中", "已投稿"], "default": "撰写中"},
    {"key": "submitted_on", "label": "投稿日期", "type": "date", "required": false},
    {"key": "score", "label": "评分", "type": "number", "lo": 0, "hi": 10},
    {"key": "done", "label": "完成", "type": "bool"},
    {"key": "note", "label": "笔记", "type": "long_text", "max_len": 2000},
    {"key": "slot", "label": "时间", "type": "time"}
  ]
}
```

| 项 | 规则 |
|---|---|
| `entity` | `^[a-z][a-z0-9_]{0,31}$`，缺省 `item` |
| `label` | ≤ 20 字，缺省 = `name` |
| `fields` | 至少 1 个，最多 20 个 |
| `fields[].key` | `^[a-z][a-z0-9_]{0,31}$`，模块内唯一 |
| `fields[].label` | 1–20 字 |
| `fields[].type` | 白名单：`text` `long_text` `number` `bool` `enum` `date` `time` `entity_ref` |
| `required` | 布尔，默认 `false` |
| `default` | 类型必须与 `type` 匹配，否则拒绝 |
| `max_len` | 仅 `text`/`long_text`；`text` 默认 200（上限 1000），`long_text` 默认 2000（上限 20000） |
| `lo`/`hi` | 仅 `number`，必须 `lo ≤ hi` |
| `options` | 仅 `enum`，2–20 个非空字符串，去重后仍 ≥ 2 |
| `entity_ref` | 只存本账号已有条目的字符串 ID，不存外部系统标识 |

### 1.3 `layout`（视图）

```json
{"components": [
  {"type": "section", "title": "录入"},
  {"type": "form", "entity": "paper", "fields": ["title", "status"], "submit_label": "添加论文"},
  {"type": "section", "title": "列表"},
  {"type": "list", "entity": "paper", "fields": ["title", "status"], "empty_text": "还没有论文", "sort": "-created_at", "limit": 50},
  {"type": "card", "entity": "paper", "fields": ["title", "status"]},
  {"type": "detail", "entity": "paper", "fields": ["title", "note"]},
  {"type": "timeline", "entity": "paper", "date_field": "submitted_on", "fields": ["title"]},
  {"type": "chart_placeholder", "entity": "paper", "field": "status", "title": "状态分布"}
]}
```

| 组件 | 必带 | 说明 |
|---|---|---|
| `section` | `title` (≤ 30 字) | 分组标题 |
| `form` | `entity` `fields[]` | 录入表单；`submit_label` 默认「保存」 |
| `list` | `entity` `fields[]` | 记录列表；`empty_text` 默认「还没有记录」；`limit` 1–200 默认 50 |
| `card` / `detail` / `timeline` | `entity` | `timeline` 需 `date_field`（必须是 date/time 字段） |
| `chart_placeholder` | `field` | 第一版只画占位框，不绘图 |

硬性禁止：
- 组件 type 不在上表 → 拒绝。
- `fields[]` 引用不存在的字段 key → 拒绝；引用其他 `entity` → 拒绝。
- 任何组件出现 `html` / `script` / `style` / `onclick` / `eval` / `code` / `shell` / `cmd` 键 → 拒绝。
- 模块不得覆盖内置视图（work/life 的 task/sched/proj/opp/files/habit/diary/money/interest）。

### 1.4 `workflows`

```json
[{"trigger": "manual", "name": "create", "action": "create_record", "entity": "paper"}]
```

- `trigger`：`manual` `after_chat` `scheduled`
- `action`：`create_record` `list_records` `none`
- 第一版工作流只做「收集 / 整理 / 展示」，不得发消息、改配置、起进程、跨模块调用。

### 1.5 `permissions`（最小权限）

```json
{"read": {"own_data": true, "memory": false, "profile": false, "local_files": false},
 "write": {"own_data": true}, "tools": [], "network": "none"}
```

| 项 | 默认 | 第一版强制 |
|---|---|---|
| `read.own_data` | `true` | 只能读本账号本模块数据 |
| `read.memory` / `read.profile` / `read.local_files` | `false` | 只允许声明，不实装读取 |
| `write.own_data` | `true` | 为 `false` 时写入记录一律 403 |
| `tools` | `[]` | **非空即拒绝安装** |
| `network` | `"none"` | **只允许 `none`**，其他值拒绝安装 |

### 1.6 拒绝清单（每条必须有单测）

1. 非 dict；缺 `id`/`name`/`version`/`kind`/`schema`；`id` 非法；`version` 非 `x.y.z`
2. `kind` / 字段 `type` / 组件 `type` 不在白名单
3. 字段 `key` 重复；`enum` 无 `options`；`number` 的 `lo > hi`；`max_len` 非正
4. `layout` 引用不存在的字段/实体；`timeline` 的 `date_field` 不是日期字段
5. `permissions.network != "none"`；`permissions.tools` 非空
6. 任意层级出现禁词键：`user_id` `uid` `owner` `role` `eval` `exec` `script` `html` `style` `onclick` `code` `shell` `cmd`
7. 序列化后 > 64KB
8. 同账号重复 `id`（安装返回 409）

### 1.7 记录（record）校验

- 未知字段：**丢弃**，不报错。
- 必填缺失、类型不符、`enum` 不在选项、`number` 越界、`date` 非 `YYYY-MM-DD`、`time` 非 `HH:MM`、`bool` 非真布尔 → 400 + `field_errors{键: 文案}`。
- 不做隐式类型转换（`"3"` 不能当 `3`）。

错误对象：

```python
ManifestError(ValueError): code="manifest_invalid"; errors=[str]; fields={key: str}
```

---

## 2. REST 路由表（实现：`siu_studio/routes.py`，前缀 `/studio`）

通用：同源 JSON；未登录 401 `{"ok":false,"error":"请先登录","code":"unauthorized"}`；
不存在/跨账号一律 404 `{"ok":false,"error":"模块不存在","code":"not_found"}`（不泄露存在性）；
内部异常 500 `code:"studio_error"`。

| # | 方法 | 路径 | 请求体 | 200 响应 |
|---|---|---|---|---|
| 1 | GET | `/studio/health` | — | `{"ok":true,"version":"2.3.0","modules":N}` |
| 2 | GET | `/studio/modules` | — | `{"ok":true,"items":[摘要]}` |
| 3 | POST | `/studio/preview` | `{"description":"…"}` \| `{"manifest":{…}}` | `{"ok":true,"manifest":{…},"checks":[{"name","ok","detail"}],"plan_token":"…"}` |
| 4 | POST | `/studio/install` | `{"plan_token":"…","manifest":{…}}` | `{"ok":true,"module":摘要}` |
| 5 | GET | `/studio/modules/<id>` | — | `{"ok":true,"manifest":{…},"module":摘要}` |
| 6 | GET | `/studio/modules/<id>/records?limit&offset&q` | — | `{"ok":true,"items":[{"rid","data","created_at","updated_at"}],"total":N}` |
| 7 | POST | `/studio/modules/<id>/records` | `{"data":{…}}` | `{"ok":true,"record":{…}}` |
| 8 | POST | `/studio/modules/<id>/records/<rid>` | `{"data":{…}}`（增量合并） | `{"ok":true,"record":{…}}` |
| 9 | POST | `/studio/modules/<id>/records/<rid>/delete` | `{}` | `{"ok":true}` |
| 10 | POST | `/studio/modules/<id>/revise` | `{"instruction":"…"}` | `{"ok":true,"manifest":{新},"diff":[…],"plan_token":"…"}` |
| 11 | POST | `/studio/modules/<id>/upgrade` | `{"plan_token":"…","manifest":{…}}` | `{"ok":true,"module":摘要}` |
| 12 | GET | `/studio/modules/<id>/versions` | — | `{"ok":true,"items":[{"version","created_at","active","is_current"}],"current":"0.1.0"}` |
| 13 | POST | `/studio/modules/<id>/rollback` | `{"version":"0.1.0"}` | `{"ok":true,"manifest":{…},"current":"0.1.0","records_kept":N}` |
| 14 | POST | `/studio/modules/<id>/toggle` | `{"active":false}` | `{"ok":true,"module":摘要}` |
| 15 | POST | `/studio/modules/<id>/delete` | `{"purge_data":false}` | `{"ok":true}` |
| 16 | GET | `/studio/ui.js`、`/studio/render.js`、`/studio/install.js` | — | `text/javascript`，分别对应仓库根 `studio_ui/render.js`、`studio_ui/install.js` 与入口 `studio_ui.js` |

错误码表：

| HTTP | `code` | 场景 |
|---|---|---|
| 400 | `manifest_invalid` | 描述符非法（附 `errors`） |
| 400 | `record_invalid` | 记录非法（附 `field_errors`） |
| 400 | `plan_required` | 缺/过期/不匹配的 `plan_token` |
| 400 | `bad_request` | 请求体不是 JSON 对象、分页参数非法 |
| 401 | `unauthorized` | 未登录 |
| 403 | `permission_denied` | 模块 `write.own_data=false` 却尝试写入 |
| 404 | `not_found` | 模块/记录/版本不存在，或跨账号 |
| 409 | `module_exists` | 同账号重复安装同一 id |
| 500 | `studio_error` | 内部异常（单模块隔离，不影响对话） |

摘要（module summary）字段：`id` `name` `icon` `version` `board` `kind` `description` `active` `created_at` `updated_at` `record_count`。

`plan_token`：服务端内存一次性令牌，TTL 600 秒，绑定 `uid + 动作(install/upgrade) + manifest 内容哈希 + module_id`；用后立即失效。

---

## 3. 前端渲染约定（实现：`studio_ui.js` + `studio_ui/render.js` + `studio_ui/install.js`）

### 3.1 模块划分

| 文件 | 职责 | 依赖 |
|---|---|---|
| `studio_ui/render.js` | **纯渲染**：`SIUStudioRender.renderLayout(manifest, records, opts) -> DocumentFragment`；`fieldControl(field)` / `formatValue(field, value)` | 无（不 fetch、不读全局状态） |
| `studio_ui/install.js` | 预览 / 确认安装 / 权限提示 / 版本面板 | `SIUStudio.api` |
| `studio_ui.js` | 入口：状态、fetch、tab 挂载、调用上面两者 | 上面两者（缺失时降级为内置实现并 warn） |

### 3.2 字段类型 → 控件（录入态）与展示（安装态）

| type | 录入控件 | 校验 | 列表/卡片展示 |
|---|---|---|---|
| `text` | `<input type=text maxlength=max_len>` | 必填、限长 | 原文，超 40 字截断加 `…` |
| `long_text` | `<textarea maxlength>` | 必填、限长 | 前 60 字 + `…`，详情页全文 |
| `number` | `<input type=number min max step=any>` | 必填、区间 | 原样数字（不加千分位） |
| `bool` | `<input type=checkbox>` | 必填=必须为真 | `是` / `否` |
| `enum` | `<select>`（含 `options`，含空选项「未选择」） | 必填、在选项内 | 选项文本 |
| `date` | `<input type=date>` | `YYYY-MM-DD` | `YYYY-MM-DD` |
| `time` | `<input type=time>` | `HH:MM` | `HH:MM` |
| `entity_ref` | `<input type=text>`（第一版退化为文本） | 必填=非空 | 原文 |

- 必填字段 label 后加 `*`；控件必须带 `data-studio-field="<key>"`。
- 提交按钮带 `data-studio-submit`，文案取 `form.submit_label`，缺省「保存」。
- 列表容器带 `data-studio-records`，每行 `.studio-record`，行内删除按钮带 `data-studio-delete="<rid>"`。
- 空态显示 `list.empty_text`；接口失败在 pane 顶部显示一行错误条，不抛异常、不影响其他页面。
- **所有用户数据用 `textContent` 写入**，禁止 `innerHTML` 拼接；骨架标签可以一次性 `innerHTML`，但不得插入数据。
- 刷新后能从 `GET /studio/modules` 重建全部 tab 与内容，不依赖 localStorage 的临时状态。

### 3.3 预览态 vs 安装态

| 阶段 | 界面 | 落库 |
|---|---|---|
| 预览（`POST /preview` 或 `/revise` 之后） | 弹窗内：模块名+图标、说明、字段表（列/类型/必填）、checks ✓/✗、权限 chips（读/写/网络）、升级时另显示 diff（`+ 新增` / `- 删除` / `~ 修改`） | **不写任何数据** |
| 安装/升级（带 `plan_token` 提交后） | 关闭弹窗 → 重建 tab → 切到该模块 → 渲染 form+list | 写 manifest 与版本快照 |
| 回滚 | 版本面板列出全部版本，当前版标记「当前」；点旧版本立刻回滚并重渲染 pane | 只改指针，**不删数据、不删版本行** |

### 3.4 稳定测试钩子（E2E 只认这些）

| 钩子 | 含义 |
|---|---|
| `#siuStudioModal` | 工坊弹窗遮罩（`display:none` = 关闭） |
| `#siuStudioDesc` | 一句话描述输入框 |
| `#siuStudioPreviewBtn` / `[data-studio-preview]` | 触发预览（安装与修改共用） |
| `#siuStudioPreview` | 预览区容器（字段表 / checks / diff） |
| `#siuStudioInstall` / `#siuStudioUpgrade` | 确认安装 / 确认升级 |
| `#siuStudioInstruction` | 修改指令输入框 |
| `#siuStudioCancel` | 关闭 |
| `#siuStudioVersions` + `[data-studio-rollback="<version>"]` | 版本面板与回滚按钮 |
| `.siu-mod-pane[data-studio-id="<id>"][data-studio-board]` | 模块 pane（**宿主创建**，渲染器只往里写） |
| `[data-studio-field]` `[data-studio-submit]` `[data-studio-records]` `.studio-record` `[data-studio-delete]` | 表单/列表钩子 |
| tab 按钮 `[data-studio-tab="<id>"]`、`[data-mod-key="st-<id>"]` | 宿主 tab 栏里的模块入口 |

---

## 4. 持久化

SQLite，默认 `studio_data/studio.db`（可用 `SIU_STUDIO_DB` 覆盖；`studio_data/` 已 gitignore）。

| 表 | 主键 | 说明 |
|---|---|---|
| `studio_modules` | `(user_id, module_id)` | 当前 manifest、`current_version`、`active`、时间戳 |
| `studio_versions` | `(user_id, module_id, version)` | 每次安装/升级前的快照，永久保留 |
| `studio_records` | `(user_id, module_id, rid)` | 记录 JSON，删除模块时 `purge_data=false` 保留 |

规则：所有 SQL 同时带 `user_id` 与 `module_id`；跨账号返回 `None`；时间用 UTC ISO8601（秒）。

---

## 5. 变更记录

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-12-07 | v2.3-frozen | 首版冻结：manifest 增 `icon`；视图/权限白名单；路由 16 条；前端三文件拆分与渲染约定；测试钩子 |
