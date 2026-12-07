# SIU Alpha · 产品化线交付说明（导航 / 演示模式 / 打包）

版本：v0.1-draft ｜ 日期：2026-12-07 ｜ 状态：**接口就绪，未接入原型 HTML**

> 面向集成线：本文件固定产品化线三件最小可用交付物的接口、产物清单与接线方式。
> 本轮**不修改** `siu_deepseek_proxy.py`、`SIU对话原型.html`、`siu_memory/`、
> `siu_understanding/`、`siu_studio/`；原型 HTML 由集成线独占接入。

## 0. 交付物一览

| # | 路径 | 职责 | 测试 / 验收 |
|---|---|---|---|
| 1 | `alpha_ui/shell.js` | 统一导航入口：标签切换 + 容器视图标记 + 回调 | 静态结构；无 node 环境，未做 `--check` |
| 2 | `tools/demo_data.py` | 演示数据模式：在临时 appdir 内生成 / 清除 / 检查一套自洽假数据 | `tests/test_demo_mode.py`（8 条） |
| 3 | `packaging/build_windows.ps1` | Windows 发布包脚本；`-DryRun` 打印清单，真打包分支预留 | `-DryRun` 本机 pwsh 7 跑通 |

## 1. 导航入口 `alpha_ui/shell.js`

### 1.1 挂载签名

```js
// 推荐入口：一行挂载，返回实例
var shell = SIUShell.mount(container, {
  activeView: 'chat',          // 可选，默认第一个标签
  views: undefined,            // 可选，覆盖默认标签
  onNavigate: function (view, ctx) { ... }
});

// 也可以先建实例再挂载
var shell = SIUShell.create({ container, activeView, onChange });
shell.mount();
```

- `container`：宿主提供的容器（`HTMLElement` 或选择器字符串）。组件**不新建顶层
  DOM 根**，导航节点只挂进这个容器内部。
- `onNavigate(view, ctx)`：切换回调。
  - `view`：`{ id, label }`
  - `ctx`：`{ container, previousView, currentView }`

### 1.2 内置标签

| id | 标签 |
|---|---|
| `chat` | 对话 |
| `workshop` | 功能工坊 |
| `persona` | 人格 |
| `runtime` | 执行 |
| `settings` | 设置 |

### 1.3 行为约定

- 切换时在**宿主容器**上写属性 `data-alpha-view="<view.id>"`；当前标签按钮带
  `.is-active` 与 `aria-selected="true"`，按钮属性为 `data-alpha-tab="<id>"`。
- 组件职责边界：不写业务逻辑、不发起 `fetch` / XHR、不读取业务状态；面板内容
  由集成线在 `onNavigate` 里按 `view.id` 自行切换。
- 实例方法：`setView(id)`（非法 id 抛错）、`destroy()`（移除节点与监听并清属性）、
  `views` / `activeView` 只读快照。

### 1.4 集成线接线（示例，原型文件本身由集成线改）

```html
<!-- 1. 并列引入 alpha 产品化线脚本 -->
<script src="alpha_ui/shell.js"></script>

<!-- 2. 宿主提供容器 -->
<div id="alpha-shell-host"></div>

<!-- 3. 挂载并接业务面板切换 -->
<script>
  var shell = SIUShell.mount(
    document.getElementById('alpha-shell-host'),
    { onNavigate: function (view, ctx) {
        // 集成线：按 view.id 切换自己的业务面板
      } }
  );
</script>
```

## 2. 演示数据模式 `tools/demo_data.py`

### 2.1 Python 接口

| 函数 | 说明 | 返回 |
|---|---|---|
| `seed(appdir)` | 在 `appdir` 下生成一套演示假数据；幂等，重复 seed 覆盖同内容 | 写入的文件路径列表 |
| `clear(appdir)` | 只按清单删除本模块造的演示文件；非演示文件不动 | 删除的文件路径列表 |
| `status(appdir)` | 检查各演示文件是否齐备 | `{ "seeded": bool, "files": {<相对路径>: bool} }` |

### 2.2 命令行

```bash
python tools/demo_data.py --seed   --appdir ./tmp/demo_app
python tools/demo_data.py --clear  --appdir ./tmp/demo_app
python tools/demo_data.py --status --appdir ./tmp/demo_app
```

退出码：`0` 正常；`2` 路径保护拒绝（错误信息走 stderr）。

### 2.3 产物清单（相对 `appdir`）

| 相对路径 | 内容 |
|---|---|
| `memories.json` | 4 条演示记忆（goal / semantic / preference / task），含 `memory_id`、`type`、`content`、`source`、`status`、`created_at` |
| `profile_snapshot.json` | 画像快照：`user_id` + `dimensions` + `confirmed_dimensions`，条目字段与 `UserModelStore.snapshot()` 对齐 |
| `studio/modules/paper-manager/module.json` | paper-manager 风格模块元数据（标题、字段 schema） |
| `studio/modules/paper-manager/records.json` | 该模块 2 条记录，`module_id` 与模块元数据对应 |
| `schedule.json` | 演示课表（周一 / 三 / 五时段） |
| `todos.json` | 演示待办 2 条 |

### 2.4 安全约束（为什么必须保护真实目录）

真实目录 `user_states/`、`user_memory/`、`studio_data/` 里是用户个人状态、
认知层 SQLite 与 Studio 记录；演示模式一旦误写进去，会污染真实数据且无法分辨
哪份是演示产物。因此：

1. `appdir` **必须显式传入**，空字符串 / `None` 直接抛 `DemoModePathError`；
2. 路径先 `expanduser().resolve()`，再逐段比对路径片段；片段命中
   `REAL_DATA_DIR_NAMES = ("user_states", "user_memory", "studio_data")`
   （大小写不敏感）即拒绝，不写任何文件；
3. `clear()` 只按 `DEMO_FILES` 清单逐条 `unlink`，**不做通配删除**；删完只回收
   清单内变为空的演示目录，`appdir` 里既有的其他文件原样保留。

### 2.5 测试证据

`tests/test_demo_mode.py` 共 8 条：

- seed 后 Studio / 画像 / 记忆 / 课表 / 待办 fixture 存在且字段自洽；
- clear 后演示文件全删、非演示哨兵文件保留、演示目录被回收；
- 三个真实目录名模拟目录下 `seed` / `clear` / `status` 均抛错，且哨兵文件
  内容与 mtime 不变、无演示产物残留；
- 重复 seed 幂等（内容一致、记录不重复追加）；
- `--status` CLI 输出不含真实目录名与本机绝对路径；
- CLI seed / clear 往返退出码 0；拒绝真实目录退出码 2 且未建目录。

## 3. 打包脚本 `packaging/build_windows.ps1`

### 3.1 用法

```powershell
# 只打印入包清单与排除规则，不复制、不压缩、不写 dist（本轮验收口径）
powershell -File packaging/build_windows.ps1 -DryRun

# 可选参数：-Version <版本号>（默认 2.2.1）、-UsePyInstaller（显式要求 PyInstaller 分支）
```

### 3.2 入包规则

- 包含：顶层 `*.py` / `*.pyw`、`SIU对话原型.html`、`sw.js`、`personas.json`、
  `icons/` 全部递归文件。
- 排除目录：`user_states/`、`user_memory/`、`studio_data/`、`avatars/`、
  `__pycache__/`。
- 排除文件：`*.bak`、`*.tmp`、`*.log`、`backup_*`、`backup_before_*`。

### 3.3 两条打包分支（脚本注释内有说明）

- **分支 A（PyInstaller，可选）**：本机装了 PyInstaller 且传 `-UsePyInstaller`
  时，先把 `SIU桌面版.pyw` 打成单目录可执行，再归集前端资产。本轮**未实跑**。
- **分支 B（纯 zip，默认兜底）**：把入选资产复制到暂存目录，再
  `Compress-Archive` 产出 `packaging/dist/SIU-<version>.zip`。本轮**未端到端
  验证**，只保证 `-DryRun` 清单正确。

## 4. 未做清单（如实标注）

- **首启引导**：首次启动的走查 / 权限说明 / 示例账号流程未做。
- **安装包签名**：Windows 真实安装包（MSIX / 安装器）与代码签名未做；当前产物形态为 zip。
- **PyInstaller 分支实跑**：分支 A 命令骨架在脚本内，未在本机构建验证。
- **后端包目录入包**：`siu_memory/`、`siu_understanding/`、`siu_context/`
  等后端包目录未纳入打包清单，本轮只打顶层脚本与前端资产。
- **shell.js 接入原型 HTML**：真实挂载点、面板联动由集成线在 `SIU对话原型.html`
  内完成；本线不改原型。
- **演示数据与真实接口联调**：fixture 尚未接给 Studio / 画像真实读取链路；
  当前只保证文件存在、结构自洽、真实目录零写入（有测试证明）。
- **SW / 版本快照与打包联动**：service worker 缓存策略、不可变版本快照未纳入
  本脚本的入包校验。
