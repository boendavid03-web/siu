# SIU PWA 化验收报告

- 日期：2026-11-27（周五，UTC+8）
- 范围：把 SIU 单文件原型 + DeepSeek 代理改造为可经 Tailscale HTTPS 访问、可安装到安卓 Chrome 主屏幕的 PWA。
- 边界：本次只改 HTML + PWA 静态资产 + 代理静态路由 + 自有文档/测试；未触碰 `android/`、`capacitor.config.ts`、`package.json`、`BUILD_ANDROID.md`、personas、课程整理、看门狗、自启脚本、settings 的 work 开关与打包产物。APK/安卓壳不在本次范围。

## 1. Tailscale Serve 实测

### 1.1 环境基线
- Tailscale 1.104.7 在线；本机 IPv4 `100.119.252.88`；MagicDNS 名 `node.tail4e48f0.ts.net`（JSON 尾点 `.` 不进 URL）。
- 代理进程：改前 PID 48508，`127.0.0.1:8787` 仅回环监听；`/health` 200。

### 1.2 启动 Serve（tailnet-only，未用 funnel）
命令：

```
tailscale serve --bg 8787
```

原始输出：

```
Available within your tailnet:
https://node.tail4e48f0.ts.net/
|-- proxy http://127.0.0.1:8787

Serve started and running in the background.
To disable the proxy, run: tailscale serve --https=443 off
```

### 1.3 Serve / Funnel 状态（原样记录）
`tailscale serve status`：

```
https://node.tail4e48f0.ts.net (tailnet only)
|-- / proxy http://127.0.0.1:8787
```

`tailscale funnel status` 同样显示 `(tailnet only)`，**未开启 funnel**，未改 8787 绑定，未关防火墙。

### 1.4 证书校验
- 证书链（Python ssl 读取）：签发者 `Let's Encrypt YE1`，主体 `CN=node.tail4e48f0.ts.net`，有效期 `2026-11-27 00:59:07 GMT` ~ `2027-02-25 00:59:06 GMT`，公网可信 CA。
- `curl.exe https://node.tail4e48f0.ts.net/health` 退出码 `0`（schannel 校验通过；Windows schannel 不打印 `SSL certificate verify ok` 字样，但退出码非 60 即代表信任链通过）。
- 真实 Chrome headless（`--headless=new --dump-dom`）加载 `/health` 返回 200 JSON，页面可正常渲染。

## 2. HTTP 状态码证据

### 2.1 经 Tailscale HTTPS（`https://node.tail4e48f0.ts.net`）

| 路径 | 状态码 | Content-Type |
| --- | --- | --- |
| `/` | 200 | text/html; charset=utf-8 |
| `/health` | 200 | application/json; charset=utf-8 |
| `/manifest.webmanifest` | 200 | application/manifest+json |
| `/sw.js` | 200 | application/javascript; charset=utf-8（`Cache-Control: no-cache`） |
| `/icons/icon-192.png` | 200 | image/png |
| `/icons/icon-512.png` | 200 | image/png |
| `/icons/icon-maskable-512.png` | 200 | image/png |
| `/icons/apple-touch-icon.png` | 200 | image/png |

### 2.2 本机回环（`http://127.0.0.1:8787`）
- `/health` 200；`/push/queue` 200 `application/json; charset=utf-8`。
- 静态路由本地复验：manifest 200 `application/manifest+json`；sw.js 200 `application/javascript; charset=utf-8`；四张图标 200 `image/png`。
- 穿越/未知文件拒绝：`/icons/../siu_deepseek_proxy.py` → 404；`/icons/evil.png` → 404。

## 3. PWA 资产

### 3.1 `manifest.webmanifest`
- `name` / `short_name`：`SIU`；`start_url` `/`；`scope` `/`；`display` `standalone`；`orientation` `portrait`；`lang` `zh-CN`。
- 颜色取自 HTML CSS 变量（未臆造）：`background_color` `#f7f5ef`（`:root --canvas`），`theme_color` `#f7f5ef`。
- 图标：192 any、512 any、512 maskable、180 any（apple-touch）。
- JSON 可解析，字段齐全（脚本校验通过）。

### 3.2 图标（`icons/`，Pillow 生成并回读校验）
| 文件 | 尺寸 | 用途 |
| --- | --- | --- |
| `icon-192.png` | 192×192 RGBA | any |
| `icon-512.png` | 512×512 RGBA | any |
| `icon-maskable-512.png` | 512×512 RGBA | maskable，字形限制在中央 52% 盒内，四周 ≥20% 安全边距 |
| `apple-touch-icon.png` | 180×180 RGBA | apple-touch |

配色：深底 `#24231f`（dark canvas）、奶油字形 `#f7f5ef`（light canvas）、点缀 `#c96442`（accent）。生成脚本：`tests/pwa_make_icons.py`（可复跑）。

### 3.3 `sw.js`
- 版本常量 `SW_VERSION = 'siu-pwa-v1.0.0'`；`install` 预缓存壳资源；`activate` 清理旧版本缓存并 `clients.claim()`。
- 缓存策略：
  - API 路径（`/chat`、`/state`、`/config`、`/push/`、`/persona`、`/fs`、`/title`，另含 `/rain/`、`/autostart`、`/grab`、`/schedule/`、`/health`、`/pending`）一律 **network-only**；非 GET 请求不缓存。
  - HTML 导航 **network-first**（改页面不会被旧缓存盖住），离线回退壳缓存。
  - `/icons/` **cache-first**；manifest 与 sw.js 自身 network-only（`no-cache`）。

## 4. 前端接入（`SIU对话原型.html`）

- viewport 改为 `width=device-width, initial-scale=1.0, viewport-fit=cover`。
- `<head>` 新增：manifest link、`theme-color` `#f7f5ef`、`mobile-web-app-capable`、`apple-mobile-web-app-capable`、`apple-mobile-web-app-status-bar-style`、`apple-mobile-web-app-title`、apple-touch-icon。
- 页面末尾 DOM 就绪后注册 `/sw.js`；注册失败仅 `console.warn`，不阻断既有功能；`file://` 下不注册。
- API 基址相对化：原 `const ENDPOINT = 'http://127.0.0.1:8787'` 改为 `location.origin`（`file://` 等无 origin 兜底回环）。grep 复核：SIU 自身请求全部走同源相对路径；残留的 `127.0.0.1:11434` 是 Ollama 服务商配置默认值（非 SIU 代理基址，未动）；用户提示文案中的回环地址已去掉。

## 5. 后端静态路由（`siu_deepseek_proxy.py`，最小改动）

- 模块级新增 `_PWA_MANIFEST_PATH`、`_PWA_SW_PATH`、`_PWA_ICON_DIR`、`_PWA_ICON_FILES` 白名单。
- `do_GET` 在既有 `/avatars/` 分支之后新增三条白名单路由：
  - `/manifest.webmanifest` → `application/manifest+json`
  - `/sw.js` → `application/javascript; charset=utf-8`，`Cache-Control: no-cache`
  - `/icons/<name>.png` → `image/png`，仅允许白名单文件名，拒绝 `..`、子目录与反斜杠；`Path.resolve()` 校验落在 `icons/` 目录内。
- 未改任何既有路由、未动 `/avatars`、未改绑定地址。
- 备份：`backup_siu_deepseek_proxy_before_pwa_20261127.py`、`backup_SIU对话原型_before_pwa_20261127.html`。
- 重启方式：本地关停旧实例后，经隐藏 VBS `siu_start_proxy_hidden.vbs` 拉起（无黑窗）。新实例 PID 46348，`/health` 200，8787 仍仅绑 `127.0.0.1`（netstat 无 `0.0.0.0` 监听）。

## 6. 移动端布局实测（offscreen QtWebEngine，DPR=1，不截图）

脚本：`tests/pwa_layout_check.py`（可复跑，输出 PASS/FAIL 与几何数值）。结果：**20 项全部 PASS，退出码 0**。

### 6.1 390×844（iPhone 12/13/14 尺寸）
- 横向溢出：`scrollWidth=390`，`innerWidth=390`，`bodyScrollWidth=390`（无溢出）。
- composer 内部输入行：`inner.bottom=782`，tabbar 顶 `788.33`（不重叠）。
- 输入框聚焦后：`textarea.bottom=672.38`，tabbar 顶 `788.33`（不被遮挡）；输入框高 `55.19`（≥36px）。
- tabbar 高 `55.67`，`paddingBottom=4px`；composer-wrap 底部 padding `62px`（offscreen 无刘海，`env(safe-area-inset-bottom)` 计算为 0，真机上会再叠加底部安全区）。
- Work 页滚到底最后可见内容 `lastVisBottom=725.56`；Life 页 `718.56`，均在 tabbar 顶 `788.33` 之上。

### 6.2 360×640（小屏安卓）
- 横向溢出：`scrollWidth=360`，`innerWidth=360`。
- composer 内部行 `inner.bottom=578`，tabbar 顶 `584.33`；输入框聚焦后 `textarea.bottom=453.53`；输入框高 `55.19`。
- tabbar 高 `55.67`，composer padding `62px`。
- Work 页 `lastVisBottom=521.88`；Life 页 `521.66`，均在 tabbar 顶 `584.33` 之上。

## 7. Service Worker 联调

脚本：`tests/pwa_sw_check.py`（可复跑）。

### 7.1 localhost 安全上下文（QtWebEngine offscreen）
- `getRegistrations()` 数量 `1`；`active=True`；scope 路径 `/`（完整 scope `http://127.0.0.1:8787/`）。
- reload 后 `controller=True`（页面被 SW 控制）。
- API 响应未写入缓存：`leak=[]`（`/push/queue`、`/state`、`/config`、`/chat`、`/fs/status`、`/persona/config` 均未命中缓存）。
- 壳资源已入缓存：首页 / 192 图标 / manifest 共 3 条。

### 7.2 HTTPS 侧（真实 Chrome headless + DevTools Protocol 复验）
- 用 Chrome headless 开 `--remote-debugging-port`，经 CDP `Runtime.evaluate`（awaitPromise）读取 SW 状态。
- 首屏结果：`regCount=1`、`active=true`、`waiting=false`、`scope=https://node.tail4e48f0.ts.net/`、`controller=true`；缓存壳 `siu-pwa-v1.0.0-shell` 内为首页、manifest、四张图标（另有浏览器自动请求的 favicon.ico），**无任何 API 响应入缓存**。
- `Page.reload` 后再次读取：`regCount=1`、`active=true`、`controller=true`、scope 不变。
- 说明：offscreen QtWebEngine 在本机无法加载远程 `ts.net` 来源（页面停在 about:blank），故 HTTPS 下的 SW 激活与控制以真实 Chrome CDP 复验为准；localhost 下 QtWebEngine 探针同样全部通过。

## 8. 聊天可用性（刷新后）

- POST `/chat`，body `{"messages":[{"role":"user","content":"你好，简短回复一个字即可。"}]}`。
- 返回 `HTTP 200`，`Content-Type: text/event-stream; charset=utf-8`；SSE 首包 `data: {"delta": "好"}`，收尾 `data: [DONE]`。聊天链路在代理重启与页面刷新后正常。

## 9. 未通过 / BLOCKED 项

- 自动化检查无 FAIL、无 BLOCKED。
- 仍需人工在安卓 Chrome 真机确认的项（不阻塞源码门禁）：添加到主屏幕、独立窗口启动、离线时壳资源回退表现。
- 已知无害项：SW 通用兜底分支会缓存浏览器自动请求的 `/favicon.ico`（非 API，不影响功能）。

## 10. 复跑方法

```powershell
# 1) 布局几何断言（默认 localhost）
& "C:\Users\DBY\AppData\Local\Programs\Python\Python310\python.exe" tests\pwa_layout_check.py

# 2) SW 注册 / 缓存隔离探针（默认 localhost）
& "C:\Users\DBY\AppData\Local\Programs\Python\Python310\python.exe" tests\pwa_sw_check.py

# 3) 静态资产 HTTP 复验
curl.exe -sS -o NUL -w "%{http_code} %{content_type}`n" https://node.tail4e48f0.ts.net/manifest.webmanifest
curl.exe -sS -o NUL -w "%{http_code} %{content_type}`n" https://node.tail4e48f0.ts.net/sw.js

# 4) 重新生成图标
& "C:\Users\DBY\AppData\Local\Programs\Python\Python310\python.exe" tests\pwa_make_icons.py
```

HTTPS SW 复验（真实 Chrome headless + CDP）：启动 Chrome 带 `--remote-debugging-port`，连接页面 target 的 WebSocketDebuggerUrl，`Runtime.evaluate` 中 `awaitPromise` 读取 `navigator.serviceWorker.getRegistrations()`、`active`、`controller`、`scope` 与 `caches` 键；`Page.reload` 后复核 `controller=true`。

可选：`SIU_PWA_URL=https://node.tail4e48f0.ts.net/ python tests\pwa_sw_check.py`（注意：offscreen QtWebEngine 在本机无法加载远程来源，HTTPS SW 激活以真机 Chrome 为准）。

## 11. 改动与新增文件清单

- 改动：`SIU对话原型.html`、`siu_deepseek_proxy.py`
- 新增：`manifest.webmanifest`、`sw.js`、`icons/icon-192.png`、`icons/icon-512.png`、`icons/icon-maskable-512.png`、`icons/apple-touch-icon.png`
- 测试：`tests/pwa_layout_check.py`、`tests/pwa_sw_check.py`、`tests/pwa_make_icons.py`、`tests/pwa_layout_result.txt`、`tests/pwa_sw_result.txt`
- 备份：`backup_SIU对话原型_before_pwa_20261127.html`、`backup_siu_deepseek_proxy_before_pwa_20261127.py`
- 文档：`docs/siu-pwa.md`、`docs/pwa-ready.json`
