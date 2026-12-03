# SIU PWA（Tailscale HTTPS）与 Capacitor 安卓壳 —— 独立 QA 验收报告

> 验收角色：独立 QA，只对另外两个 Agent 的产物做验收，不修改被测业务源码。
> 被测 A：Tailscale HTTPS 上的 SIU PWA（manifest / service worker / 图标 / 后端静态路由 / HTML 头 / 移动端布局）。
> 被测 B：Capacitor 安卓壳（package.json / capacitor.config.ts / android 工程 / BUILD_ANDROID.md）。
> 验收时间：2026-11-27 10:43 起脚本复核，11:19 完成运行态实测，11:57 完成项 6 推送闭环复测与收尾快照。
> QA 产物仅限 `tests/` 下三个验收脚本与 `tests/qa_evidence_pwa/` 证据目录；未改动 HTML / manifest / sw.js / icons / proxy / android / capacitor.config.ts / package.json / settings.json / personas / 课程整理。

## 1. 概述与结论口径

结论分四层，避免把「工程已生成」误当成「真机可安装」：

| 层级 | 含义 | 本轮是否成立 |
| --- | --- | --- |
| ① 资产 / 工程已生成 | manifest、sw、图标、`android/` 工程、`capacitor-www` 等文件落盘 | 成立 |
| ② 代码已改 | 代理静态路由、HTML 相对基址、Capacitor 配置 / 依赖对齐等源码改动存在 | 成立 |
| ③ 真实跑通 | HTTPS 资源 / SW / 布局经浏览器实测；本地后端、人格、文件整理回归通过；推送「入队 → 渲染落状态 → ack → 去重」闭环实测通过 | **成立** |
| ④ 真机可安装 / APK 已产出 | 存在可安装 APK/AAB 或已 adb install 到真机 | **不成立**：无 APK/AAB、无真机，本机缺 JDK / Android SDK |

**总览：PWA 侧 1/2/3/4/5/6/7/10 项 PASS；安卓壳工程结构 PASS，APK 产出与真机安装 BLOCKED。**

## 2. 门禁与时间线

| 项 | 记录 |
| --- | --- |
| `docs/pwa-ready.json` | `ready:true`，ts `2026-11-27T10:38:07+08:00`，`https_ok:true`，`manifest_ok/sw_ok/icons_ok/layout_390x844_ok/layout_360x640_ok/api_base_relative/bind_still_localhost:true`，`proxy_pid:46348` |
| `docs/android-ready.json` | `ready:true`，ts `2026-11-27T10:10:02+08:00`，`app_id=com.siu.app`，`server_url=https://node.tail4e48f0.ts.net`，`android_project:true`，`sync_ok:true`，**`apk_built:false`**，`apk_path=""`，`apk_bytes=0` |
| 被测源码 mtime（结题复核） | `siu_deepseek_proxy.py` 10:04:31（193231B）；`SIU对话原型.html` 10:03:49（451537B）；`manifest.webmanifest` 10:01:56（819B）；`sw.js` 10:02:14（2884B）；`capacitor.config.ts` 09:56:15（1113B）；`package.json` 10:03:38（526B） |
| 改动期复核 | 门禁写入后上述源码均未再改动；本次验收结果不属于「改动期结果」，无需重跑 |
| 本地健康基线 | 开测前 `/health` 200；8787 仅绑 `127.0.0.1`；防火墙规则 942；基线课程文件 410 |

源码 SHA256（结题复核留档）：

- `SIU对话原型.html` `ACC2557F…A69CEC`
- `manifest.webmanifest` `97774B70…B84B2`
- `sw.js` `35B65A06…153A`
- `capacitor.config.ts` `62581908…09CFEE`
- `package.json` `9579D7D5…156630`

## 3. 用例结果（10 项验收矩阵）

 verdict：**PASS** = 运行期真实跑通；**FAIL** = 实测不满足预期；**BLOCKED** = 受环境/工具链限制无法在本轮验证。

### 3.1 A 侧 —— PWA

| # | 验收项 | 结论 | 一句话原始证据 |
| --- | --- | --- | --- |
| 1 | HTTPS 可达 + 证书有效 | **PASS** | 六个路由 `/`、`/health`、`/manifest.webmanifest`、`/sw.js`、`/icons/icon-192.png`、`/icons/icon-512.png` 均 200 且 Content-Type 正确；TLS 默认上下文握手通过，issuer=`CN=YE1,O=Let's Encrypt,C=US`，subject=`CN=node.tail4e48f0.ts.net`，notAfter=`2027-02-25 00:59:06` |
| 2 | 仅 Tailnet 可达、不暴露公网、8787 仅回环 | **PASS** | `tailscale serve status --json` 443 HTTPS 代理到 `http://127.0.0.1:8787`；`funnel status` 标注 `(tailnet only)`；8787 监听仅 `127.0.0.1` PID 46348；443 仅 tailscaled（PID 16576，地址 `100.119.252.88` / `fd7a:115c:a1e0::9a39:fc59`）；无 80 监听、无 `0.0.0.0/::` 公网裸绑定；防火墙规则 942 与基线一致 |
| 3 | Manifest 可安装字段 + 图标声明 / 像素 | **PASS** | `name/short_name=SIU`，`start_url=/`，`scope=/`，`display=standalone`，`theme_color/background_color=#f7f5ef`，`lang=zh-CN`；icons 含 192(any)、512(any)、512(maskable)；maskable 512×512 外围 20% 前景 ink=0.0，前景 bbox `[176,154,331,350]`，主体在中央 80% 安全区 |
| 4 | Service Worker 运行态（HTTPS） | **PASS** | CDP 实测：`getRegistrations()` 数量=1，active=true，scope=`https://node.tail4e48f0.ts.net/`；reload 后 controller=true；API 未写入 SW 缓存（leak=[]）；`/health` transferSize=473、`/push/queue` transferSize=380，API 仍走网络 |
| 5 | 移动端布局 390×844 / 360×640 | **PASS** | 两视口均含 `viewport-fit=cover`，横向滚动 `hScrollPx=0`；composer 与 `.siu-tabbar` 不相交；输入框高 55.19px（≥36）；Work/Life 滚到底最后可见内容均不被 tabbar 遮挡（390：Work 715.13 / Life 715.56；360：Work 510.75 / Life 518.66，vh 844/640） |
| 6 | 推送队列真实消费（入会话仅一次、ack 移除、reload 不重复） | **PASS** | 临时设 `life.time=11:56`，入队条目 `p17957517629141`（`board=life`、`tid=today`、`last.life=2026-11-27`）；运行中的桌面壳（合法消费者）30s 轮询拉取渲染，状态历史 `today` 恰好多 **1** 条 `source:"push"`（ts `1795751762914`，正文与队列条目一致）；ack 后队列 `items=[]`；再等一个轮询周期条数 1→1，不重复渲染。端点契约：`GET /push/queue` 200、`POST /push/ack` 空 ids 200 `removed=0`。**口径提示**：未隔离消费者时，队列文件会被壳在 30s 内 ack 快速回空，只看队列文件会误判「没入队」；判定须以「状态历史新增 push 条目 + 队列清空 + `last.life`=今天」三者同时成立为准 |
| 7 | 本地 Windows 模式回归 | **PASS** | `/health` 200 `ok=true`；`/` 200（451537B HTML）；人格 `enabled=true / mode=manual / current=ENFJ / 16 型`；文件整理 `enabled=true / interval_min=15 / target_root=C:\Users\DBY\Desktop\大三上`；`pushes.work.enabled=false`；桌面壳 PID 45704 命令行指向 `SIU桌面版.pyw` |
| 10 | 无回归：端点 / 单实例 / HTML 基址 | **PASS** | `POST /title` 200 `ok=true`（rule 兜底标题「验收探针」）；`GET /push/queue` 200；`POST /push/ack` 200 `removed=0`；8787 仅 1 个监听；HTML `ENDPOINT` 取 `location.origin`，127.0.0.1 仅作 origin=null 兜底，无硬编码 API 基址 |

### 3.2 B 侧 —— Capacitor 安卓壳

| # | 验收项 | 结论 | 一句话原始证据 |
| --- | --- | --- | --- |
| 8a | 安卓工程脚手架与配置 | **PASS** | `AndroidManifest.xml`、`build.gradle`、gradle wrapper、`assets/public`、`assets/capacitor.config.json` 齐全，`missing=[]`；`capacitor.config.ts`：`appId=com.siu.app`、`appName=SIU`、`server.url=https://node.tail4e48f0.ts.net`；同步到 assets 的 `capacitor.config.json` 与 TS 一致、`cleartext=false`；`applicationId/namespace=com.siu.app`；`@capacitor/cli/core/android` 均 `7.6.11`；`npx cap sync` 成功（日志 `Copying web assets…` / `Creating capacitor.config.json…`，Sync finished 1.611s） |
| 8b | APK / AAB 真实产出 | **BLOCKED** | 全工程搜索无任何 `.apk` / `.aab`；`android/app/build` 下仅 0 字节 `.npmkeep`；环境 `no java`、`JAVA_HOME=unset`、`ANDROID_HOME=unset`；`gradlew` 在定位 Java 阶段退出码 9009，原始报错 `ERROR: JAVA_HOME is not set and no 'java' command could be found in your PATH` |
| 9 | 真机安装到主屏幕 / 可 adb install | **BLOCKED** | 无真机、无 APK；环境亦无 `adb` / Android Studio；PWA 满足可安装条件 ≠ 真机已安装 |

## 4. 验收手段与差异说明

- 本地 127.0.0.1 的静态回归由脚本以 HTTP 探针 + PowerShell 查询 + Pillow 读图完成。
- 远程 `ts.net` 的 SW 运行态与两组移动端几何统一走 **Chrome headless + DevTools Protocol**（websocket-client）。本机 QtWebEngine offscreen 加载远程 `ts.net` 会被系统代理 `127.0.0.1:18800` 干扰停在 about:blank，加 `--no-proxy-server` 对 Qt 无效；故未采用 QtWebEngine 验远程页面。
- 一致性校验：本地与 HTTPS 首页 HTML 字节数均为 451537B、SHA 一致（`same=True`），证明服务端未对 HTTPS 下发不同页面，本地几何结论可迁移到 HTTPS。
- CDP 调试要点（留档）：`user-data-dir` 每次使用独立临时目录（复用目录 lockfile 会导致 10061 连接拒绝）；SW 注册存在竞态需轮询；Work/Life 底部可见性扫描需排除 `page-scroll / page-inner / view / siu-mod-pane` 等全高滚动容器。

## 5. 未通过 / 阻塞项根因与复现命令

### 5.1 项 8b / 9：APK 未产出、真机未安装（BLOCKED，非代码缺陷）

- **现象**：`android-ready.json` 自报 `apk_built=false`；独立复核全工程无 `.apk/.aab`，`android/app/build` 仅 `.npmkeep`。
- **根因（环境缺工具链）**：本机未安装 JDK（`JAVA_HOME` 为空、PATH 无 `java`），亦未安装 Android SDK（`ANDROID_HOME` 为空，缺 platform-tools / `android-35` / build-tools 35.0.0）。`gradlew.bat` 在定位 Java 阶段即退出（退出码 9009）。未静默下载任何工具链。
- **复现命令**：
  - 查环境：`echo $env:JAVA_HOME; echo $env:ANDROID_HOME; where.exe java`
  - 触发构建：`cd android; .\gradlew.bat assembleDebug`（无 JDK 时复现 `JAVA_HOME is not set and no 'java' command could be found in your PATH`）
- **解除阻塞条件**：安装 JDK 17 + Android SDK（platform-tools、platforms;android-35、build-tools;35.0.0），配置 `JAVA_HOME / ANDROID_HOME`，再 `npx cap sync` 后 `assembleDebug` 产出 APK；之后才能在真机 `adb install` 验证。

### 5.2 项 6：推送闭环复测 PASS（首轮为测量口径误判，非产品缺陷）

- **复测结论（v2）**：PASS。临时将 `pushes.life.time` 设为当前 +1 分钟（`11:56`）、`diary_remind.time` 防御性设 `23:59`，轮询观测到：
  - 入队：条目 `p17957517629141`，`board=life`、`tid=today`、`ts=1795751762914`、`last.life=2026-11-27`，正文约 120 字；
  - 渲染落状态：桌面壳 PID 45704 作为合法消费者 30s 轮询拉取，`siu_state.json` 的 `histories.today` 恰好多 **1** 条 `source:"push"`，ts 与队列条目一致、role=assistant；
  - ack 移除：消费后 `GET /push/queue` `items=[]`；
  - reload 不重复：再等一个轮询周期，push 集合 1→1，未重复渲染（localStorage `PUSH_SEEN_KEY` 去重生效）。
- **首轮误判说明**：第一次复测只轮询队列文件，而运行中的桌面壳会在 30s 内把新条目渲染并 ack 掉，队列文件快速回空，导致「未观测到入队」的假象；这是测量口径问题，**不是产品缺陷**。正确口径（方法 1，承认桌面壳是合法消费者）：以「状态历史新增 `source:push` 条目 + 队列清空 + `last.life`=今天」三者同时成立为准，而非只看队列是否曾停留条目。
- **链路复核**：`consumePushQueue` 拉队列 → 过滤 `PUSH_SEEN_KEY` 已见 → `ensurePushThread` 映射会话 → `renderPushMessage` 渲染并累加未读徽标 → `ackPushIds` 回写；SW 缓存前缀已排除 `/chat /state /config /push/ /persona /fs /title /health` 等动态路径。
- **还原 diff**：`settings.json` 与 `pushes_queue.json` 均按测试前原始字节还原，`settings_equal=True`、`queue_equal=True`，unified diff 为空；`siu_state.json` 仅留档备份、未还原（已消费的推送落入历史属正常记录，不回写）。证据：`pwa_push_v2_result.json`、`p6_v2_inspect.json`、`push_v2_backup_state.json`。

## 6. 未覆盖 / 遗留项

- 安卓 Chrome「添加到主屏幕」、standalone 独立窗口启动、离线壳资源在真机上的回退表现：本轮无真机 / 无 APK，未覆盖（与 A 门禁 `manual_followups` 一致）。
- 桌面壳 PID 45704 在验收期间仍停留在改动前的页面（旧 UI），不影响接口与本次后端/网络结论；如需核对新版 UI 可在收尾后重启该壳加载最新 HTML。
- 课程目标目录 `大三上` 文件数随整理循环波动（本轮观测到 406 / 410 / 425 / 429 等读数，复核时 425），超出基线 ±5；抽查发现 14 组同名文件，副本分布在不同子目录（如作业源码目录与 `report/figures`、`results`、课程资料目录之间），配对副本字节数一致，形态符合整理循环在目录间复制文件所致，未见同目录同名覆盖；未改动整理逻辑，重复文件是否需要去重留待后续人工判断。
- 未打包 Windows 安装包；未开启 funnel；未开启 Work 推送。

## 7. 配置与状态恢复证据

| 检查项 | 开测前基线 | 结题复核 | 结论 |
| --- | --- | --- | --- |
| 8787 监听 | 仅 `127.0.0.1` | 仅 `127.0.0.1` PID 46348 | 一致 |
| 80 / 443 监听 | 443 tailscaled 两地址，无 80 | 同左，无 80、无公网裸绑定 | 一致 |
| 防火墙规则数 | 942 | 942 | 一致 |
| `settings.json` | work off / life 21:30 / diary 21:30 | 字节还原（diff 为空），同上 | 一致 |
| `pushes_queue.json` | `last` work 2026-11-24 / diary 2026-11-26，`items=[]` | 字节还原（diff 为空），`last` 无 `life` 残留 | 一致 |
| `siu_state.json` | — | 仅留档备份；已消费的 push 历史条目保留在状态文件中（正常记录，未回写） | 留档 |
| QA 残留进程 | — | 无自启 headless chrome / wscript 残留 | 干净 |

## 8. 证据与脚本索引

- 验收脚本（标准库 + Pillow + cryptography；CDP 用 websocket-client，Python 3.10 运行）：
  - `tests/acceptance_pwa_check.py` —— HTTPS / 证书 / tailnet-only / manifest / 本地回归 / 无回归；`SIU_QA_PUSH=1` 执行首轮推送流程（口径留档），`SIU_QA_PUSH_V2=1` 执行项 6 闭环复测（状态历史为准，finally 还原 settings/queue）。
  - `tests/acceptance_pwa_layout.py` —— HTTPS SW 运行态 + 两组视口几何（Chrome headless CDP）。
  - `tests/acceptance_android_shell.py` —— 只读解析安卓工程配置 / 依赖 / sync 记录，搜索 APK。
- 证据目录 `tests/qa_evidence_pwa/`：`baseline_before.json`、`gates_snapshot.json`、`p1_curl_verbose.txt`、`p1_peer_cert.pem`、`p2_serve.json`、`p2_funnel.txt`、`p2_listeners.json`、`p3_manifest.json`、`p3_icons_pillow.json`、`pwa_check_result.json`、`pwa_layout_result.json`、`p4_sw_https_cdp.json`、`p5_layout_390x844.json`、`p5_layout_360x640.json`、`android_shell_result.json`、`b1_apk_search.json`、`b1_env.txt`、`pwa_push_v2_result.json`、`p6_v2_inspect.json`、`push_v2_backup_state.json`；首轮口径留档 `pwa_push_result.json`、`p6_cdp_inspect.json`。
- 被测 B 构建日志（只读引用，未改动）：`tests/android_npm_install.log`、`android_cap_add.log`、`android_cap_sync.log`、`android_gradle_build.log`。
