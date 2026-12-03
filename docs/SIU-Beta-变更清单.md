# SIU Beta · 变更清单

> 最后核对时间：2026-11-27。本清单对照《SIU 改造冻结规范》逐项列出：改了什么、位置（文件 / 行号 / 接口）、怎么验证、风险点。
> 行号以核对当日文件为准；后续代码若再改动，行号可能漂移，应以接口路径与字段名为准。
> 本轮**未改动**：课程别名 `COURSE_ALIASES`、同名同大小跳过逻辑、15 分钟整理节奏、看门狗 / Startup 自启 / 计划任务 `SIU Guard`。

## 1. 后端 `siu_deepseek_proxy.py`

### 1.1 配置字段（向后兼容）

| 改动 | 位置 | 验证方式 | 风险点 |
| --- | --- | --- | --- |
| 新增 `actions`：`wechat / wecom / inbox`，取值 `copy` / `move`；缺省 `copy / copy / move`；非法值忽略并保持原值 | `organize_config()` L960–969；`/fs/status` L1360 | `GET /fs/status` 返回 `actions` 三键齐全；当前实测 `{"wechat":"copy","wecom":"copy","inbox":"move"}` | 改 `move` 微信 / 企微会删源目录原文件，见风险提示 |
| 新增 `dedupe`：`auto`（默认 `false`）、`interval_hours`（仅 `24/168/0`）、`last_run`、`next_run`、`last_summary` | `organize_config()` L970–987 | `GET /fs/status` 返回 `dedupe` 全字段；实测 `auto:false, interval_hours:24` | 自动查重与 15 分钟整理循环完全解耦，不挂在整理循环里 |
| 新增 `trash_dir`：为空时解析为课程根同级 `SIU回收站` | `_org_trash_dir()` L992–999 | `GET /fs/status` 返回 `trash_dir`；实测 `C:\Users\DBY\Desktop\SIU回收站` | 回收站路径可被配置改写，跨机器迁移时注意 |

### 1.2 查重与回收站接口

| 改动 | 位置 | 验证方式 | 风险点 |
| --- | --- | --- | --- |
| `GET /fs/dedupe/scan`：只读预览，支持 query `course`、`cat` 过滤；返回分组、保留文件、待移文件、统计、错误 | 路由 L2600–2605；实现 `dedupe_scan()` L1430；收集规则 `_dedupe_collect()` L1378–1427；哈希 `_hash_file()` L1367–1375 | 实测返回 `ok:true, target, trash_dir, groups:[], stats{files:224, hashed:2, groups:0, dups:0, reclaim_bytes:0}, errors:[]` | 扫描只读，不落盘；大目录按大小预筛后才算哈希 |
| `POST /fs/dedupe/apply`：body 必须 `{"confirm": true}`，否则 400 `需要先预览并确认`；成功返回批次号、移动数、回收大小、回收站目录、manifest 路径 | 路由 L2855–2869；实现 `dedupe_apply()` L1497 | 未确认调用实测返回 400；端到端临时目录演练 moved=4 已跑通；真实数据移动待复测 | 移动走 `shutil.move`，先建目标目录；移动前以预览结果为准 |
| `GET /fs/trash`：回收站批次列表（时间倒序，最多 20 批） | 路由 L2606–2608；实现 `trash_list()` L1566 | 实测返回 `ok:true, trash_dir, batches:[]`（本机真实回收站当前为空） | 批次元数据来自 manifest，manifest 缺失会影响恢复 |
| `POST /fs/trash/restore`：按批次恢复到原路径；原路径被占用生成 `xxx (2).pdf` | 路由 L2870–2881；实现 `trash_restore()` L1599 | 端到端临时目录演练 restored=4 已跑通；真实数据恢复待复测 | 恢复以 manifest 记录的原路径为准 |

### 1.3 配置写入与状态

| 改动 | 位置 | 验证方式 | 风险点 |
| --- | --- | --- | --- |
| `POST /fs/config` 新增接受 `actions`（部分键可传）与 `dedupe`（`auto`、`interval_hours`）；非法值忽略；写入后下次读盘即热加载 | 路由 L2756–2842；actions 处理 L2819–2824；dedupe 处理 L2825–2836 | 代码路径已核对；保存后 `GET /fs/status` 应反映新值（本轮未写入真实配置做改动测试） | 动作配置只影响之后的新文件，不追溯已归档文件 |
| `GET /fs/status` 新增 `actions`、`dedupe`、`trash_dir` 字段 | `organize_status()` L1347–1362 | 实测三字段均返回 | 老配置缺字段时由默认值补齐 |

### 1.4 静态页与头像服务

| 改动 | 位置 | 验证方式 | 风险点 |
| --- | --- | --- | --- |
| `GET /` 返回项目根 `SIU对话原型.html` 字节流，`Content-Type: text/html; charset=utf-8`，每次读盘支持热更新 | 路由 L2552–2564 | 实测 `200`、`text/html; charset=utf-8`、429341 字节（与 HTML 文件长度一致） | 页面文件缺失时返回 404 JSON |
| `GET /avatars/<相对路径>` 提供头像；拒绝含 `..` 的路径，仅白名单后缀；不存在返回 404 JSON | 路由 L2565–2566；路径校验 L2426；MIME 表 L48–49 | 目录 `avatars/` 内文件已列核；越权访问未做破坏性测试 | 不允许目录穿越 |

### 1.5 代理单实例互斥

| 改动 | 位置 | 验证方式 | 风险点 |
| --- | --- | --- | --- |
| 启动时获取命名互斥体 `Local\SIUProxyInstance_<PORT>`；同端口已有实例时新实例 `sys.exit(0)`（stderr 写「已有实例在运行，退出」）；非 Windows 平台直接放行 | `_acquire_instance_mutex()` L54–71；`main()` L3319–3321 | 代码已核对；当前 8787 单实例、`/health` 健康；同端口重复启动不会产生第二个服务 | 互斥体按端口命名，不同端口可并存（如 8787 与 8799） |

### 1.6 查重算法规则（后端实现约束）

| 规则 | 代码位置 |
| --- | --- |
| 仅扫课程根内、`ORGANIZE_EXTS`（`pdf/ppt/pptx/doc/docx/xls/xlsx/zip`）文件；不触碰微信 / 企微源目录 | L1021 起 `_org_target`；`_dedupe_collect` L1378 |
| 分组键 `(课程目录名, 类别目录名)`；跨课程不删 | L1416–1424 |
| 先按 size 分组，size ≥2 才算 SHA-256；1MB 分块只读 | L1367–1375、`dedupe_scan` L1430 起 |
| 跳过 0 字节、`~$` 临时文件、符号链接；读取失败记入 `errors` | L1401–1415 |
| 保留策略：层级最浅 → mtime 最早 → 路径字典序最小 | `dedupe_apply` / 扫描分组实现内 |

## 2. 前端 `SIU对话原型.html`

### 2.1 查重面板（文件管家页）

| 改动 | 位置（DOM / 代码） | 验证方式 | 风险点 |
| --- | --- | --- | --- |
| 查重面板容器 `#orgDedupePanel`；预览按钮 `#orgDedupePreview`（文案「预览重复」）；应用按钮 `#orgDedupeApply`（文案「确认移入回收站」，未预览前 `disabled`）；结果区 `#orgDedupeResult`；回收站区 `#orgTrashList` | HTML L1232–1239；事件绑定 L6378–6380 | DOM id 已在源码中核对；`scan` 走 L6291、`apply` 走 L6330、回收站列表走 L6343、恢复走 L6364 | 未预览前按钮不可用；应用必须服务端 `confirm:true` |
| 回收站每批「恢复」按钮 `data-trash-restore="<batch>"` | HTML L4010、L6358；委托绑定 L4014、L6380 | id / 属性已核对 | 恢复失败条目由后端 `failed` 列表返回 |

### 2.2 设置页「文件处理方式」

| 改动 | 位置（DOM / 代码） | 验证方式 | 风险点 |
| --- | --- | --- | --- |
| 三个来源切换：`#orgAction-wechat`、`#orgAction-wecom`、`#orgAction-inbox`，按钮带 `data-action-val="copy" / "move"`；点击切换立即反映 | 分段控件生成 `actionSegHtml()` L6093–6095；设置行 L6141–6145；事件 L6165–6172 | id 由 `orgAction-<src>` 前缀生成，源码已核对；保存提交 `/fs/config` 带 `actions` | 选 `move` 微信 / 企微会触发风险提示 |
| 风险提示文案：「移动会从微信/企业微信的接收目录删掉原文件，聊天里将无法再下载」 | L6100 | 源码已核对 | 仅提示，不阻止选择 |
| 自动查重开关 `#orgDedupeAuto`；频率 `#orgDedupeInterval`（仅 24 / 168 小时可选） | HTML L6146–6147；保存体 L6218 | id 与选项已核对；提交 `/fs/config` 带 `dedupe` | 与整理循环解耦 |

### 2.3 新手引导

| 改动 | 位置 | 验证方式 | 风险点 |
| --- | --- | --- | --- |
| 新增一步「文件处理方式」：步骤元素 `data-ob-step="actions"`，内含微信 / 企微 / 收件箱切换（`obAction-wechat / wecom / inbox`），默认 copy/copy/move；选移动给同款风险提示；保存时 POST `/fs/config` 的 `actions` | L5609–5616；引导内切换事件 L5677、L5748；保存提交 L5788 起 | 步骤标记与控件前缀已核对 | 引导内选择与设置页共用同一套动作语义 |
| 原有整理步骤中的静态「只复制不移动」文案改为按当前配置动态显示 | L5621 附近 `actLabel` 拼接 | 源码已核对 | — |

## 3. 桌面启动器

| 改动 | 文件 | 验证方式 | 风险点 |
| --- | --- | --- | --- |
| 主逻辑 `.pyw`：健康检查（1.5s 超时、最多 3 次退避）→ Mutex 防重复 → 两级兜底拉起代理 → 开窗；失败弹原生错误 | `SIU桌面版.pyw`：健康检查 L63–91；Mutex L95–111；解释器定位 L115–165；拉起与兜底 L169–231；开窗后端 L254–295；主流程 L299–321 | 代码已逐段核对；本机 `pywebview` 未安装、`PySide6` 已安装；实际开窗链路本轮未再次复测 | 所有后端都不可用时弹错误提示并退出 |
| 两级兜底：第一阶段 `pythonw.exe` 分离进程等 10 秒；不健康只结束自己记录的子进程，第二阶段 `python.exe` 隐藏窗口等 15 秒；不按名字批量杀 | 常量 L55–56；`ensure_proxy()` L197–231 | 代码已核对 | 兜底失败提示可双击 `启动SIU对话.bat` 或等 watchdog 重启 |
| 静默入口 `.vbs`：路径相对自身解析；优先 Python310 `pythonw.exe`，否则按 `.pyw` 关联；`Run ..., 0, False` | `启动SIU桌面版.vbs` L1–19 | 源码已核对 | 依赖 wscript 静默执行 |
| 桌面快捷方式：目标 `wscript.exe`，参数为 vbs 绝对路径，工作目录项目根 | `C:\Users\DBY\Desktop\SIU 桌面版.lnk` | 实测快捷方式目标与工作目录 | 不修改 Startup vbs、看门狗、计划任务 |

## 4. 打包安装包

| 改动 | 位置 | 验证方式 | 风险点 |
| --- | --- | --- | --- |
| 可分发 zip：`packaging\SIU-Beta-20261127.zip`，9,568,031 字节（约 9.12 MB） | 包内条目：`install.ps1`、`启动SIU.vbs`、`README-BETA.md`、`PACKAGE-MANIFEST.txt`、`app\SIUProxy.exe` + `app\_internal\`、`web\`、`templates\` | 已列出包内 138 个条目并核对 manifest；安装脚本与 README 已读 | 包内不含任何真实聊天状态、密钥、雨课堂会话、整理记录与日志 |
| 安装脚本 `install.ps1`：复制到 `%LOCALAPPDATA%\SIU`；从模板生成空配置；创建桌面 / 开始菜单快捷方式；开机自启需确认；检查 8787 占用；支持 `-Uninstall` | 包内 `install.ps1` | 脚本流程已核对 | 卸载时询问是否保留本地数据，选 `N` 才删安装目录 |
| 冻结程序形态：`SIUProxy.exe` 为控制台子系统，由 VBS 隐藏窗口、分离进程拉起；未采用 windowed 冻结 | `README-BETA.md`「代理进程形态」一节；包内 `app\SIUProxy.exe` | 已核对 README 说明 | windowed 模式下 stdout/stderr 为空，运行期写入会中断请求连接，自测已复现 |
| 打包排除依赖：`playwright`、`websockets`、`pypdf`、`certifi` | 包内条目检索：四项均不存在 | 已核实包内无对应文件 | 依赖这些库的能力在打包版不可用（教务自动登录、部分 PDF 解析等） |

## 5. 本轮备份文件（改动前留存）

| 备份 | 对应原文件 |
| --- | --- |
| `backup_before_dedupe_20261126_2344.py` | `siu_deepseek_proxy.py` |
| `backup_siu_organize_before_dedupe_20261126_2344.json` | `siu_organize.json` |
| `backup_SIU对话原型_before_dedupe_20261126_2343.html` | `SIU对话原型.html` |
| `backup_before_im_organize_20261126_2325.py` | 更早一轮代理备份 |
| `backup_siu_organize_before_im_20261126_2325.json` | 更早一轮配置备份 |

## 6. 回归核对记录（2026-11-27）

| 项 | 结果 |
| --- | --- |
| `/health` | `ok: true`，`key_configured: true`，`vision: true` |
| `/fs/status` | 返回 `actions / dedupe / trash_dir`，`target_ok: true` |
| `/fs/dedupe/scan` | 课程目录共 406 个文件（含 png 等非课程类型），其中进入整理类型范围（pdf/ppt/pptx/doc/docx/xls/xlsx/zip）的 224 个；2 个参与哈希，0 组重复，`errors: []` |
| `/fs/trash` | 批次列表为空 `[]` |
| `GET /` | 200，`text/html; charset=utf-8`，429341 字节 |
| `/fs/dedupe/apply` 未确认 | 返回 400 |
| 查重端到端（临时目录） | scan → apply → restore 跑通：moved=4、restored=4；临时目录已清理 |
| 真实课程目录 | 本轮零改动；扫描结果 0 组重复（当前确实无重复） |
| 整理周期 | 配置 `interval_min: 15`；后台循环按此节奏运行 |
| 代理进程 | 8787 单实例、健康；未发现监听 8787 的第二代理进程 |

## 7. 仍待复测的改动

- `/fs/dedupe/apply`、`/fs/trash/restore` 在真实课程目录上的批量移入 / 恢复流程（端到端已在临时目录验证通过）；
- 桌面版 `.pyw` 实际开窗（本机已有浏览器页面打开，本轮未重新拉起窗口）；
- `/fs/run`、`/fs/undo`、`/rain/sync`、`/schedule/login`、`/grab` 真实数据流程；
- 打包安装包在干净试用机器上的安装与启动表现。

---

最后核对时间：2026-11-27
