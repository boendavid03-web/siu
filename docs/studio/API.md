# SIU 2.3 Studio · HTTP API 说明

> 对应冻结契约 `docs/studio/CONTRACT.md` §2。后端实现：`siu_studio/routes.py`，前缀 `/studio`。
> 所有接口同源、JSON 收发；错误统一形如 `{"ok": false, "error": "文案", "code": "..."}`。

## 鉴权

- 登录态通过请求头 **`X-SIU-Token: <token>`** 传递（浏览器也可用 `siu_session` Cookie，二者等价）。
- token 由 `/auth/register` 或 `/auth/login` 返回；未携带有效 token 的 `/studio/*` 请求一律 401 `unauthorized`。
- 服务端按 token 解析出 `user_id`；**请求体里不接受、也不应该带 `user_id`**。所有 SQL 同时带 `user_id` 与 `module_id`，跨账号访问返回 404，不泄露模块是否存在。

下文 curl 示例中：
- `$BASE` 为隔离实例地址（如 `http://127.0.0.1:50952`，随机端口，**不要写死 8787**）；
- `$TOKEN` 为当前账号的会话 token。

## 路由表（16 条）

### 1. GET `/studio/health`

健康检查：返回 Studio 版本与本账号模块数。

```bash
curl -H "X-SIU-Token: $TOKEN" "$BASE/studio/health"
# 200 {"ok":true,"version":"2.3.0","modules":N}
```

### 2. GET `/studio/modules`

列出本账号全部模块摘要（`id` `name` `icon` `version` `board` `kind` `description` `active` `created_at` `updated_at` `record_count`）。

```bash
curl -H "X-SIU-Token: $TOKEN" "$BASE/studio/modules"
# 200 {"ok":true,"items":[...]}
```

### 3. POST `/studio/preview`

两阶段安装的第一阶段：传入一句描述或一份 manifest，返回规范化后的 manifest、检查项 `checks` 与一次性 `plan_token`。**此阶段不写任何数据。**

```bash
curl -H "X-SIU-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"description":"我要管理科研论文：标题、期刊、状态、投稿日期"}' \
  "$BASE/studio/preview"
# 200 {"ok":true,"manifest":{...},"checks":[{"name","ok","detail"}],"plan_token":"..."}
```

也可直接提交 manifest：

```bash
curl -H "X-SIU-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"manifest":{...}}' "$BASE/studio/preview"
```

### 4. POST `/studio/install`

两阶段安装的第二阶段：带 `plan_token` 与 manifest 提交，落库模块并写第一条版本快照。

```bash
curl -H "X-SIU-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"plan_token":"<上一步拿到的 token>","manifest":{...}}' \
  "$BASE/studio/install"
# 200 {"ok":true,"module":{...}}
```

### 5. GET `/studio/modules/<id>`

读取单个模块的 manifest 与摘要；跨账号 / 不存在返回 404。

```bash
curl -H "X-SIU-Token: $TOKEN" "$BASE/studio/modules/paper-manager"
# 200 {"ok":true,"manifest":{...},"module":{...}}
```

### 6. GET `/studio/modules/<id>/records?limit&offset&q`

分页读取记录；响应 `items` 为 `[{rid, data, created_at, updated_at}]`，`total` 为总数。

```bash
curl -H "X-SIU-Token: $TOKEN" "$BASE/studio/modules/paper-manager/records?limit=50&offset=0"
# 200 {"ok":true,"items":[...],"total":N}
```

### 7. POST `/studio/modules/<id>/records`

新增一条记录；校验失败返回 400 `record_invalid` 与 `field_errors`。

```bash
curl -H "X-SIU-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"data":{"title":"Test Paper A","venue":"CVPR","status":"已投稿","submitted_on":"2026-12-01"}}' \
  "$BASE/studio/modules/paper-manager/records"
# 200 {"ok":true,"record":{...}}
```

### 8. POST `/studio/modules/<id>/records/<rid>`

增量合并更新一条记录（只传需要改的字段）。

```bash
curl -H "X-SIU-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"data":{"status":"已接收"}}' \
  "$BASE/studio/modules/paper-manager/records/<rid>"
# 200 {"ok":true,"record":{...}}
```

### 9. POST `/studio/modules/<id>/records/<rid>/delete`

删除一条记录。

```bash
curl -X POST -H "X-SIU-Token: $TOKEN" \
  "$BASE/studio/modules/paper-manager/records/<rid>/delete"
# 200 {"ok":true}
```

### 10. POST `/studio/modules/<id>/revise`

自然语言修改：基于当前 manifest 生成新 manifest，返回 `diff` 与升级用 `plan_token`。**此阶段不落库。**

```bash
curl -H "X-SIU-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"instruction":"加一个字段：笔记，长文本"}' \
  "$BASE/studio/modules/paper-manager/revise"
# 200 {"ok":true,"manifest":{...},"diff":[...],"plan_token":"..."}
```

### 11. POST `/studio/modules/<id>/upgrade`

带升级 `plan_token` 提交新 manifest；先把当前状态存为版本快照，再更新模块。

```bash
curl -H "X-SIU-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"plan_token":"<revise 拿到的 token>","manifest":{...}}' \
  "$BASE/studio/modules/paper-manager/upgrade"
# 200 {"ok":true,"module":{...}}
```

### 12. GET `/studio/modules/<id>/versions`

列出全部版本快照（`version` `created_at` `active` `is_current`），`current` 为当前版本号。

```bash
curl -H "X-SIU-Token: $TOKEN" "$BASE/studio/modules/paper-manager/versions"
# 200 {"ok":true,"items":[...],"current":"0.1.1"}
```

### 13. POST `/studio/modules/<id>/rollback`

回滚到指定版本：只把 manifest 指针退回旧快照，**不删记录、不删版本行**。响应带 `records_kept`。

```bash
curl -H "X-SIU-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"version":"0.1.0"}' \
  "$BASE/studio/modules/paper-manager/rollback"
# 200 {"ok":true,"manifest":{...},"current":"0.1.0","records_kept":N}
```

### 14. POST `/studio/modules/<id>/toggle`

启用 / 停用模块（`active` 布尔）。

```bash
curl -H "X-SIU-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"active":false}' \
  "$BASE/studio/modules/paper-manager/toggle"
# 200 {"ok":true,"module":{...}}
```

### 15. POST `/studio/modules/<id>/delete`

删除模块；`purge_data=false`（默认）保留记录，`true` 才一并清除记录。

```bash
curl -H "X-SIU-Token: $TOKEN" -H "Content-Type: application/json" \
  -d '{"purge_data":false}' \
  "$BASE/studio/modules/paper-manager/delete"
# 200 {"ok":true}
```

### 16. GET `/studio/ui.js` · `/studio/render.js` · `/studio/install.js`

前端静态资源，`Content-Type: application/javascript`。分别对应仓库根 `studio_ui.js`、`studio_ui/render.js`、`studio_ui/install.js`。

```bash
curl "$BASE/studio/ui.js"
curl "$BASE/studio/render.js"
curl "$BASE/studio/install.js"
# 200 application/javascript; charset=utf-8
```

## 错误码表

| HTTP | `code` | 场景 |
|---|---|---|
| 400 | `manifest_invalid` | 描述符非法（附 `errors`） |
| 400 | `record_invalid` | 记录非法（附 `field_errors`） |
| 400 | `plan_required` | 缺 / 过期 / 不匹配的 `plan_token` |
| 400 | `bad_request` | 请求体不是 JSON 对象、分页参数非法、指令为空 |
| 400 | `install_rejected` | 模块申请的权限超出允许范围（`tools` 非空 / `network` 非 `none` 等，附 `errors`） |
| 401 | `unauthorized` | 未登录或 token 无效 |
| 403 | `permission_denied` | 已确认是本人模块，但 manifest 声明 `write.own_data=false` 却尝试写入 |
| 404 | `not_found` | 模块 / 记录 / 版本不存在，或跨账号访问（不泄露存在性） |
| 409 | `module_exists` | 同账号重复安装同一 `id` |
| 500 | `studio_error` | 内部异常（单模块隔离，不影响对话主流程） |

> 设计取舍：跨账号访问与“模块不存在”**一律 404 `not_found`**，而不是区分 403/404——避免攻击者靠响应差异逐 ID 探测存在性。只有在确认是本人模块之后，才进一步区分“写入被声明禁用”（403）。

## 为什么两阶段安装需要 `plan_token`

安装 / 升级被拆成 **预览** 与 **提交** 两步：

1. `POST /studio/preview`（或 `/revise`）在服务端校验 manifest、跑权限体检，通过后签发一个 **一次性 `plan_token`**。
2. `POST /studio/install`（或 `/upgrade`）必须带上这个 token；服务端重新比对 token 绑定的 `uid + 动作(install/upgrade) + manifest 内容哈希 + module_id`，一致才落库。

这样设计的原因：

- **防止“模型一次输出直接改线上”**：预览阶段只出方案不落地，提交阶段必须凭有效令牌确认，中间人工可以核对字段、权限与检查项。
- **防止串改内容**：token 绑定 manifest 哈希，不能“预览 A、安装 B”；用后立即失效，TTL 600 秒，过期需重新预览。
- **失败可降级**：模型返回不合规 JSON 时走模板 / 原 manifest 降级，未通过校验的内容不会入库。

没有 token、token 过期、或提交内容与预览不一致，接口返回 400 `plan_required`。

## 什么是「非破坏性回滚」

回滚（`/rollback`）只把模块的 **manifest 指针** 退回到某个历史版本快照，界面随之按旧 schema 重渲染；它**不删除用户已经录入的任何记录，也不删除历史版本行**。

具体含义：

- 记录表 `studio_records` 原样保留，响应里的 `records_kept` 即回滚后仍在的记录数；
- 版本表 `studio_versions` 的快照永久保留，之后可以再升级回去；
- 回滚前后若 schema 有增删字段，旧记录里多余 / 缺失的字段按记录校验规则处理，不会被级联清除；
- 这与 `delete` 模块不同：后者默认 `purge_data=false` 也保留记录，只有显式 `purge_data=true` 才清除。
