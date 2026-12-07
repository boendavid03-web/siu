> ⚠ 本文件是开发期草案，已被 `docs/studio/CONTRACT.md`（v2.3-frozen）取代；以冻结版为准。

# SIU 2.3 Studio · 接口契约（并行开发的唯一合流基准）

> 本文件由集成线维护，**只有集成线能改**。其他线按此契约写代码，不要修改本文件。

## 0. 全局约定

- 目标：自然语言 → manifest → 动态界面 → 数据 CRUD → 版本存档 / 回滚，闭环跑通「科研论文管理」。
- Python：3.10（命令 `python`，Windows 上通常在 `%LOCALAPPDATA%\Programs\Python\Python310\python.exe`），测试用 **unittest discover**（不是 pytest）。
- 禁止：`eval` / `exec` / 动态 import 用户内容 / 起子进程执行模块声明 / 真实付费模型调用。
- 所有数据必须按 `user_id` 隔离；不接受请求体里的 user_id。
- 所有新文件用 UTF-8 无 BOM，Python 用 `from __future__ import annotations`。

## 1. 目录与文件归属

| 线 | 只允许写的文件 |
|---|---|
| A 存储线 | `siu_studio/__init__.py`、`siu_studio/manifest.py`、`siu_studio/store.py`、`tests/test_studio_manifest.py`、`tests/test_studio_store.py` |
| B 生成线 | `siu_studio/nl.py`、`siu_studio/templates.py`、`tests/test_studio_nl.py` |
| C 前端线 | `studio_ui.js`（仓库根目录） |
| D 验证线 | `tests/e2e/e2e_2_3.py`、`docs/SIU_GPT_HANDOFF_LATEST.md` |
| 集成线 | `siu_studio/routes.py`、`siu_deepseek_proxy.py`、`SIU对话原型.html`、`tests/siu_test_support.py`、`tests/e2e/siu_e2e_support.py` |

**任何人不要改别人的文件。** 需要对方改，就在汇报里写清楚，不要自己动手。

## 2. manifest 规范（A 负责实现，全员遵守）

规范化后的 manifest（`validate_manifest` 的返回值）是一个 dict：

```json
{
  "schema_version": 1,
  "id": "paper-manager",
  "name": "科研论文管理",
  "version": "0.1.0",
  "description": "管理论文投稿进度",
  "kind": "list",
  "board": "work",
  "author": "user",
  "min_siu_version": "2.3.0",
  "schema": {
    "entity": "paper",
    "label": "论文",
    "fields": [
      {"key": "title", "label": "标题", "type": "text", "required": true, "max_len": 200, "default": ""},
      {"key": "venue", "label": "期刊/会议", "type": "text", "required": false, "max_len": 80, "default": ""},
      {"key": "status", "label": "状态", "type": "enum", "required": false, "options": ["撰写中", "已投稿", "已接收"], "default": "撰写中"},
      {"key": "submitted_on", "label": "投稿日期", "type": "date", "required": false, "default": ""}
    ]
  },
  "layout": {"components": [
    {"type": "section", "title": "录入"},
    {"type": "form", "entity": "paper", "fields": ["title", "venue", "status", "submitted_on"], "submit_label": "添加论文"},
    {"type": "section", "title": "论文列表"},
    {"type": "list", "entity": "paper", "fields": ["title", "venue", "status", "submitted_on"], "empty_text": "还没有论文"}
  ]},
  "workflows": [{"trigger": "manual", "name": "create", "action": "create_record", "entity": "paper"}],
  "permissions": {
    "read": {"own_data": true, "memory": false, "profile": false, "local_files": false},
    "write": {"own_data": true},
    "tools": [],
    "network": "none"
  }
}
```

### 2.1 枚举白名单

- 字段类型 `type`：`text` `long_text` `number` `bool` `enum` `date` `time` `entity_ref`
- 组件 `layout.components[].type`：`section` `list` `card` `form` `detail` `timeline` `chart_placeholder`
- 模块 `kind`：`list` `form` `cards` `timeline` `note`
- `board`：`work` `life`
- 触发点 `workflows[].trigger`：`manual` `after_chat` `scheduled`
- 动作 `workflows[].action`：`create_record` `list_records` `none`

### 2.2 必填与默认值

- 必填：`id` `name` `version` `kind` `schema`（`schema.fields` 至少 1 个）
- 默认：`schema_version=1`、`board="work"`、`author="user"`、`description=""`、`min_siu_version="2.3.0"`、
  `layout` 缺省由 fields 自动生成（section+form+list）、`workflows` 缺省 `[{trigger:manual,name:create,action:create_record}]`、
  `permissions` 缺省全 false + `network="none"`
- `id` 规则：`^[a-z][a-z0-9-]{1,39}$`；`name` 1–20 字；`version` `^\d+\.\d+\.\d+$`
- 字段 `key`：`^[a-z][a-z0-9_]{0,31}$`，同一模块内唯一
- 序列化后总大小 ≤ 64KB

### 2.3 必须拒绝的情况（每条都要有单测）

1. 非 dict / 缺必填 / `id` 非法 / `version` 不是 x.y.z
2. `kind`、字段 `type`、组件 `type` 不在白名单
3. 字段 `key` 重复；`enum` 没有 `options`；`number` 的 `lo > hi`；`text.max_len` 非正
4. `layout` 引用了不存在的字段或实体
5. `permissions.network != "none"`；`permissions.tools` 非空
6. 任意层级出现禁词键：`user_id` `uid` `owner` `role` `eval` `exec` `script` `html` `style` `onclick` `code` `shell` `cmd`
7. JSON 体积 > 64KB

### 2.4 A 必须导出的 API（`siu_studio/manifest.py`）

```python
MANIFEST_VERSION = 1
ALLOWED_FIELD_TYPES: set[str]
ALLOWED_COMPONENTS: set[str]
ALLOWED_KINDS: set[str]
FORBIDDEN_KEYS: set[str]

class ManifestError(ValueError):
    code: str          # "manifest_invalid"
    errors: list[str]  # 人类可读的逐条错误

def validate_manifest(raw: dict) -> dict
def validate_record(manifest: dict, data: dict, *, partial: bool = False) -> tuple[dict, dict]
    # 返回 (清洗后的 data, {field_key: 错误文案})；errors 非空表示不合法
def manifest_diff(old: dict, new: dict) -> list[dict]   # [{"path":"schema.fields.status","kind":"add|remove|change","label":"…"}]
```

`validate_record` 规则：未知字段丢弃（不报错）；必填缺失报错；类型不符报错（不做隐式转换，字符串型字段 strip 后按 max_len 截断前先报错）；`enum` 必须在 options；`number` 必须 `lo ≤ v ≤ hi`；`date` 必须 `YYYY-MM-DD`，`time` 必须 `HH:MM`；`bool` 必须真布尔。`partial=True` 只校验出现的字段（用于 update 合并）。

### 2.5 A 必须导出的 API（`siu_studio/store.py`）

```python
class StudioStore:
    def __init__(self, db_path: Path | str)
    # 模块
    def list_modules(self, uid: str) -> list[dict]      # 摘要：[{id,name,version,board,kind,description,active,created_at,updated_at,record_count}]
    def get_module(self, uid: str, mid: str) -> dict | None   # {..., "manifest": {...}}
    def create_module(self, uid: str, manifest: dict) -> dict # 写入当前版本 + 一条版本快照；重复 id 抛 ValueError("module_exists")
    def update_module(self, uid: str, mid: str, manifest: dict) -> dict  # 先把当前状态写为新版本快照，再更新；version 必须变化
    def set_active(self, uid: str, mid: str, active: bool) -> dict | None
    def delete_module(self, uid: str, mid: str, *, purge_data: bool = False) -> bool
    # 版本
    def list_versions(self, uid: str, mid: str) -> list[dict]  # [{version,created_at,active:bool,is_current:bool}]
    def rollback(self, uid: str, mid: str, version: str) -> dict | None
        # 非破坏：把 manifest 恢复成该版本快照；不删除任何版本行；不删除任何记录
    # 记录
    def list_records(self, uid: str, mid: str, *, limit: int = 50, offset: int = 0, q: str = "") -> dict
        # {"items":[{"rid","data","created_at","updated_at"}], "total": int}
    def create_record(self, uid: str, mid: str, data: dict) -> dict      # 校验失败抛 ManifestError
    def get_record(self, uid: str, mid: str, rid: str) -> dict | None
    def update_record(self, uid: str, mid: str, rid: str, data: dict) -> dict | None
    def delete_record(self, uid: str, mid: str, rid: str) -> bool
```

- 存储：标准库 `sqlite3`，`PRAGMA journal_mode=WAL`，每方法自己开关连接（线程安全），捕获 `sqlite3.Error` 转 `RuntimeError`。
- 表：`studio_modules(user_id, module_id, manifest_json, current_version, active, created_at, updated_at, PRIMARY KEY(user_id,module_id))`
  `studio_versions(user_id, module_id, version, manifest_json, created_at, PRIMARY KEY(user_id,module_id,version))`
  `studio_records(user_id, module_id, rid, data_json, created_at, updated_at, PRIMARY KEY(user_id,module_id,rid))`
- 所有读写 SQL 必须同时带 `user_id=?` 与 `module_id=?`；跨用户访问返回 `None`（不抛异常、不泄露存在性）。
- 时间统一 `datetime.now(timezone.utc).isoformat(timespec="seconds")`。

### 2.6 B 必须导出的 API（`siu_studio/nl.py` / `siu_studio/templates.py`）

```python
# templates.py
def match_template(text: str) -> dict | None      # 关键词命中即返回**规范化后的** manifest（已过 validate_manifest）
TEMPLATES: list[dict]                              # 至少：科研论文管理、阅读清单、健身打卡、记账、面试追踪
def template_by_id(tid: str) -> dict | None

# nl.py
def describe_to_manifest(description: str, *, llm=None, kind_hint: str | None = None) -> dict
    # llm: callable(prompt:str)->str 返回 JSON 文本；llm=None 时只用模板匹配，
    # 没命中就构造一个通用「清单」manifest（按描述里逗号/顿号切分关键词生成字段），绝不抛异常
def revise_manifest(manifest: dict, instruction: str, *, llm=None) -> dict
    # 支持的本地规则（不依赖 llm）："加一个字段：X（长文本/数字/日期/是否/单选a,b）"、"改名"、"删掉字段 X"、"把 X 改成必填"
    # 其余指令在 llm=None 时返回原 manifest（不抛异常）
def manifest_from_llm_text(text: str) -> dict | None   # 从模型输出里抽 JSON（去掉 ```json 围栏）并 validate
```

`llm` 返回不合规 JSON 时必须降级到模板/原 manifest，**不允许把未校验的模型输出直接入库**。

## 3. HTTP 路由契约（集成线实现 `siu_studio/routes.py`）

- 前缀 `/studio`，同源，JSON；错误统一 `{"ok": false, "error": "文案", "code": "..."}`
- 鉴权：由 proxy 注入 uid；未登录一律 401 `{"ok":false,"error":"请先登录"}`
- 未找到 / 跨用户：404 `{"ok":false,"error":"模块不存在","code":"not_found"}`

| 方法 路径 | 请求体 | 成功返回 |
|---|---|---|
| GET `/studio/health` | — | `{"ok":true,"version":"2.3.0","modules":N}` |
| GET `/studio/modules` | — | `{"ok":true,"items":[模块摘要]}` |
| POST `/studio/preview` | `{"description":"…"}` 或 `{"manifest":{…}}` | `{"ok":true,"manifest":{…},"checks":[{"name","ok","detail"}],"plan_token":"…"}` |
| POST `/studio/install` | `{"plan_token":"…","manifest":{…}}` | `{"ok":true,"module":{…}}` |
| GET `/studio/modules/<id>` | — | `{"ok":true,"manifest":{…},"module":{摘要}}` |
| GET `/studio/modules/<id>/records?limit&offset&q` | — | `{"ok":true,"items":[{rid,data,created_at,updated_at}],"total":N}` |
| POST `/studio/modules/<id>/records` | `{"data":{…}}` | `{"ok":true,"record":{…}}` / 400 `{"ok":false,"error":"…","field_errors":{k:v}}` |
| POST `/studio/modules/<id>/records/<rid>` | `{"data":{…}}`（增量合并） | `{"ok":true,"record":{…}}` |
| POST `/studio/modules/<id>/records/<rid>/delete` | — | `{"ok":true}` |
| POST `/studio/modules/<id>/revise` | `{"instruction":"…"}` | `{"ok":true,"manifest":{新},"diff":[…],"plan_token":"…"}` |
| POST `/studio/modules/<id>/upgrade` | `{"plan_token":"…","manifest":{…}}` | `{"ok":true,"module":{…}}` |
| GET `/studio/modules/<id>/versions` | — | `{"ok":true,"items":[…],"current":"0.1.0"}` |
| POST `/studio/modules/<id>/rollback` | `{"version":"0.1.0"}` | `{"ok":true,"manifest":{…},"current":"0.1.0","records_kept":N}` |
| POST `/studio/modules/<id>/toggle` | `{"active":false}` | `{"ok":true,"module":{…}}` |
| POST `/studio/modules/<id>/delete` | `{"purge_data":false}` | `{"ok":true}` |
| GET `/studio/ui.js` | — | `text/javascript`，内容为仓库根 `studio_ui.js` |

`plan_token`：服务端内存里 10 分钟有效的一次性令牌，绑定 uid + manifest 哈希 + 动作（install/upgrade）；无 token 或 token 不符 → 400 `code="plan_required"`。

## 4. 前端契约（`studio_ui.js`，C 实现）

单文件、无构建、无外部依赖、ES5+ 保守语法（宿主是 Chrome，但仓库风格是 `var`/`function` 为主）。挂到 `window.SIUStudio`：

```js
window.SIUStudio = {
  VERSION: '2.3.0',
  state: { modules: [], loaded: false, error: '' },
  api: function (path, opts) {},                  // 同源 fetch 封装，返回 Promise<json>；非 2xx 抛 Error(json.error)
  refresh: function () {},                        // GET /studio/modules → state.modules；返回 Promise
  modulesForBoard: function (board) {},           // 过滤 active 且有 name 的模块
  listPaneKeys: function (board) {},              // ['st-<id>', …]，集成线把它并进 tab 列表
  ensurePanes: function () {},                    // 在 #view-work / #view-life 的 .page-inner 里建 .siu-mod-pane（id: siuWPane-st-<id> / siuLPane-st-<id>）
  renderPane: function (paneEl, moduleId) {},     // 按 manifest.layout 渲染；section/form/list/card/detail/timeline/chart_placeholder
  openStudio: function () {},                     // 「功能工坊」弹窗：一句话描述 → 预览（checks + 字段表）→ 确认安装
  revise: function (moduleId) {},                 // 自然语言修改 → diff 预览 → 升级
  showVersions: function (moduleId) {},           // 版本列表 + 回滚 + 启用/停用
  onModulesChanged: null                          // 函数钩子：安装/升级/回滚后调用，集成线用它重渲染 tab
};
```

渲染硬要求：
- 只用 `document.createElement` / `textContent` 写用户数据，**禁止 innerHTML 拼接用户数据**（manifest 里的 name/label 也要转义或走 textContent）。
- 表单提交：`POST /studio/modules/<id>/records {data:{…}}`，成功后清空表单并刷新列表。
- 列表：显示 manifest 指定的字段，带删除按钮；空态显示 `empty_text`。
- 刷新后能从 `/studio/modules` 重建 tab 与内容（不依赖 localStorage 的临时状态）。
- 弹窗自己实现（`position:fixed` 遮罩 + 卡片），不依赖宿主页面的 `openModal`（宿主函数名可能变）。
- 视觉跟随宿主 CSS 变量：`var(--muted)` `var(--line)` `var(--bg)` `var(--fg)`；拿不到就用兜底色。

### 4.1 稳定的测试钩子（C 必须实现，D 的 E2E 只认这些）

| 钩子 | 含义 |
|---|---|
| `#siuStudioModal` | 工坊弹窗遮罩（`display:none` 表示关闭） |
| `#siuStudioDesc` | 「用一句话描述你要的功能」输入框（textarea） |
| `#siuStudioPreview` | 预览区容器（渲染 manifest 名字、字段表、checks 列表、diff） |
| `#siuStudioInstall` | 「确认安装」按钮 |
| `#siuStudioInstruction` | 修改模式下的指令输入框 |
| `#siuStudioUpgrade` | 「确认升级」按钮 |
| `#siuStudioCancel` | 关闭按钮 |
| `#siuStudioVersions` | 版本面板容器 |
| `[data-studio-rollback="<version>"]` | 版本面板里的回滚按钮 |
| `.siu-mod-pane[data-studio-id="<id>"]` | 模块 pane 根节点（带 `data-studio-board`） |
| `[data-studio-field="<key>"]` | 表单输入控件（input/textarea/select） |
| `[data-studio-submit]` | 表单提交按钮 |
| `[data-studio-records]` | 记录列表容器，行元素 `.studio-record` |
| `[data-studio-tab]` 属性在 tab 按钮上 | 集成线给 tab 加，C 不用管 |

`openStudio()` 打开后焦点在 `#siuStudioDesc`，`#siuStudioModal` 的 `display` 从 `none` 变 `flex`。
E2E 会直接用 CDP `document.querySelector('#siuStudioInstall').click()`，所以这些 id 必须真实存在且可点。

## 5. 验收（集成线 + D 执行）

1. `python -m unittest discover -s tests -p "test_*.py"` ≥ 198 且全部 OK。
2. `python tests/e2e/e2e_2_1.py`、`e2e_2_2.py` 不回归（原 34 条断言）。
3. `python tests/e2e/e2e_2_3.py` 跑通：创建 → 录入 → 刷新仍在 → 改字段 → 升级 → 旧数据仍可读 → 回滚 → 再升级。
4. 绝不触碰 8787 实例与真实数据目录。

