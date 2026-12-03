# SIU Android 壳工程 — 构建说明

> 本文件只覆盖 **Android 客户端壳**（Capacitor 远程加载 Tailscale HTTPS 上的 SIU 界面）。
> Windows 侧继续跑后端（DeepSeek 代理 8787 + PWA Serve），本工程**不打包 Windows**。

## 1. 现状（2026-11-27 10:10 +08:00 核验）

| 项目 | 状态 | 说明 |
| --- | --- | --- |
| Capacitor Node 依赖安装 | ✅ 成功 | `@capacitor/cli / core / android` 均为 **7.6.11**，TypeScript devDep **5.9.3** |
| Android 原生工程生成（`npx cap add android`） | ✅ 成功 | `android/` 目录已生成，Manifest / build.gradle / Gradle Wrapper 齐全 |
| `npx cap sync android` | ✅ 成功 | Web 占位资源与配置已拷贝到 `android/app/src/main/assets/` |
| **Debug APK 产出** | ❌ **BLOCKED** | 本机无 JDK、无 Android SDK，Gradle 在定位 Java 阶段即退出；**未产出任何 APK/AAB** |

> ⚠️ 口径区分：`npx cap add android` / `npx cap sync` 成功 **只证明壳工程结构可用**，**不等于手机可以安装**。
> APK 只有在真正产出文件并能列出字节数后才算构建 PASS；当前 `android/app/build/` 下除 `.npmkeep` 外为空。

### 关键标识

- `appId`：`com.siu.app`
- `appName`：`SIU`
- 远程界面地址：`https://node.tail4e48f0.ts.net`（Tailscale Serve，无尾点）
- `webDir`：`capacitor-www`（仅工程结构占位，真实 UI 运行时从 `server.url` 远程加载）
- 工程 SDK：minSdk 23 / compileSdk 35 / targetSdk 35；Gradle Wrapper **8.11.1-all**；AGP **8.7.2**

## 2. 本机环境核验结果（已实测，非推测）

- Node `v22.23.2`、npm `10.9.8` ✅ 可用
- `java -version`：**失败**；`JAVA_HOME` 为空；`ANDROID_HOME` / `ANDROID_SDK_ROOT` 为空
- 无 `adb`、无 `gradle`、无 Android Studio
- 后端 8787 仅绑 `127.0.0.1`（PID 48508）；PWA Agent 负责 Tailscale Serve

## 3. 缺失工具链清单（BLOCKED 原因）

构建 APK 前必须补齐以下内容；本轮**未静默下载**任何几百 MB 的工具链，缺什么记什么。

| 缺失项 | 用途 | 版本/规格 |
| --- | --- | --- |
| JDK | 运行 Gradle / AGP 编译 | AGP 8.7 最低 JDK 17；建议 **JDK 21**（Temurin / Amazon Corretto 21） |
| Android SDK cmdline-tools | 提供 `sdkmanager` 命令行 | 最新 `commandline-tools`，解压到 `%ANDROID_HOME%\cmdline-tools\latest` |
| platform-tools | `adb` 等设备调试桥 | `platform-tools` |
| 平台源码 | 编译 targetSdk 35 | `platforms;android-35` |
| 构建工具 | 打包/签名 APK | `build-tools;35.0.0` |
| 环境变量 | 让 Gradle 找到 JDK 与 SDK | 需设置 `JAVA_HOME`、`ANDROID_HOME`（必要时把 `%ANDROID_HOME%\platform-tools` 加入 PATH） |

## 4. 补齐工具链的精确步骤（Windows）

### 4.1 安装 JDK 21

- 下载并安装 Temurin 21 或 Amazon Corretto 21。
- 设置环境变量（PowerShell，当前用户示例，路径按实际安装位置改）：

```powershell
[Environment]::SetEnvironmentVariable("JAVA_HOME", "C:\Program Files\Eclipse Adoptium\jdk-21.0.5.11-hotspot", "User")
```

重开终端后核验：`java -version` 能打印版本号。

### 4.2 安装 Android SDK 命令行工具

1. 从官网下载 **Command line tools only**：<https://developer.android.com/studio#command-line-tools-only>
2. 解压到 SDK 根目录，目录结构应为：`%ANDROID_HOME%\cmdline-tools\latest\bin\sdkmanager.bat`
3. 设置环境变量：

```powershell
[Environment]::SetEnvironmentVariable("ANDROID_HOME", "C:\Android\Sdk", "User")
```

### 4.3 用 sdkmanager 安装平台与构建工具

```powershell
# 刷新当前会话环境变量后执行
sdkmanager --install "platform-tools" "platforms;android-35" "build-tools;35.0.0"
sdkmanager --licenses
```

`licenses` 需逐条接受（输入 `yes`）。

## 5. 构建命令与产物路径

### 5.1 仓库内命令（在项目根执行）

```powershell
# 依赖已安装则可跳过；仅在 package.json 变更后需要
npm install --no-audit --no-fund

# 同步 Web 占位资源与配置到原生工程
npx cap sync android

# 构建 Debug APK
cd android
.\gradlew.bat assembleDebug --no-daemon
```

等价 npm 脚本：根目录 `npm run android:build`。

### 5.2 预期产物

- 路径：`android\app\build\outputs\apk\debug\app-debug.apk`
- 核对包名（有 `aapt` 时）：

```powershell
aapt dump badging android\app\build\outputs\apk\debug\app-debug.apk | Select-String "package:"
```

无 `aapt` 时可用解压方式核对：把 APK 当 zip 打开，读取 `AndroidManifest.xml`（二进制，需工具解析）；工具缺失则只记录路径与文件字节数，不强行核对。

### 5.3 当前 BLOCKED 的原样报错

本轮在 `android\` 目录执行 `.\gradlew.bat assembleDebug --no-daemon`，3.2 秒后退出（退出码 9009），日志原文：

```text
ERROR: JAVA_HOME is not set and no 'java' command could be found in your PATH.

Please set the JAVA_HOME variable in your environment to match the
location of your Java installation.
```

Gradle 发行版未下载（`~\.gradle\wrapper\dists` 不存在），`android\app\build\` 下仅有 `.npmkeep`，**无 APK/AAB**。

## 6. 手机侧安装与使用要求

1. **Tailscale**：手机安装 Tailscale 并登录与本机**同一 tailnet**；否则 `server.url`（`https://node.tail4e48f0.ts.net`）在壳里打不开。
2. **后端可达**：Windows 后端保持运行，Tailscale Serve 正常暴露该 HTTPS 地址；手机浏览器先能打开该地址，再装壳。
3. **允许安装未知来源应用**：首次从 APK 安装时，需在系统设置里允许「安装未知应用」/「来自此来源」。
4. 安装方式（二选一）：
   - 数据线：`adb install -r app-debug.apk`
   - 手动传输：把 APK 传到手机后点击安装。
5. 打开 App 后：壳内 WebView 加载远程 SIU 界面；若看到本地占位页（「SIU 远程界面加载中…」），说明 `server.url` 未生效，按第 1、2 条排查。

## 7. 版本与升级注意

- **版本对齐**：`@capacitor/cli`、`@capacitor/core`、`@capacitor/android` 必须锁**同一主版本**；当前均为 7.6.11。升级时三者一起升，避免插件/原生工程与 CLI 版本错位。
- **TypeScript**：`capacitor.config.ts` 由 CLI 在本地解析；当前使用 TypeScript **5.9.3**。注意 TypeScript 7.x 的导出形态与 Capacitor 7.6.11 的配置解析器不兼容（会报 `Cannot read properties of undefined (reading 'CommonJS')`），请勿升到 TS 7。
- **远程加载**：`server.url` 为 HTTPS，`cleartext: false`、`android.allowMixedContent: false`；不要在壳里混用 HTTP 资源。
- **后端不打包进 APK**：APK 只是 WebView 壳，所有数据与模型仍在 Windows 后端；离线不可用。

## 8. 通知 / 推送能力说明

- 本工程**未配置 FCM（Firebase Cloud Messaging）**，无 google-services 推送通道。
- 受此限制，通知能力仅限 **App 在前台 / 打开期间**由 Web 端触发展示；**后台、锁屏、杀进程后的离线推送不可用**。
- 如需后台推送，需另行接入 FCM 或厂商推送通道，并补对应 Capacitor 插件与服务端配置。

## 9. 本轮新增 / 改动文件归属

本 Agent 独占：`package.json`、`package-lock.json`、`node_modules/`、`capacitor.config.ts`、`capacitor-www/`、`android/`、本文件、`docs/android-ready.json`、`tests/android_*` 日志。

未触碰（其他 Agent 独占 / 只读）：`SIU对话原型.html`、`manifest.webmanifest`、`sw.js`、`icons/`、`siu_deepseek_proxy.py`、`settings.json`、`personas/`、课程整理与看门狗脚本。

### 本地日志索引

- `tests/android_npm_install.log` — 首次 `npm install`（93 包，约 95.7s）
- `tests/android_npm_install_ts.log` — 误装 TypeScript 7.0.2 记录
- `tests/android_npm_install_ts5.log` — 回退到 TypeScript 5.9.3
- `tests/android_cap_add.log` — `npx cap add android` 成功输出
- `tests/android_cap_sync.log` — `npx cap sync android` 成功输出
- `tests/android_gradle_build.log` — 构建尝试的原始报错
