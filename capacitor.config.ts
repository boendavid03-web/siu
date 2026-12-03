import type { CapacitorConfig } from '@capacitor/cli';

/**
 * SIU Android 壳工程配置。
 *
 * 说明：
 * - 真实 UI 由下方 server.url（Tailscale Serve 暴露的 HTTPS 地址）在运行时远程加载，
 *   本地 webDir（capacitor-www）仅为满足 Capacitor 工程结构要求的占位目录，
 *   里面的 index.html 不会作为最终界面呈现给用户。
 * - 手机端前提：手机安装 Tailscale 并登录与本机相同的 tailnet，否则 server.url 打不开。
 * - cleartext=false：只允许 HTTPS；androidScheme=android 侧使用 https scheme 加载远程地址。
 */
const config: CapacitorConfig = {
  appId: 'com.siu.app',
  appName: 'SIU',
  webDir: 'capacitor-www',
  server: {
    // 模板值：留空表示离线壳，不指向任何人的私人部署。
    // 需要远程加载时用环境变量 SIU_REMOTE_URL，或在本地临时改这一行（不要提交）。
    url: process.env.SIU_REMOTE_URL || '',
    cleartext: false,
    androidScheme: 'https',
  },
  android: {
    allowMixedContent: false,
    // 取自 SIU对话原型.html :root 默认浅色主题 --canvas: #f7f5ef；
    // 该原型暗色主题 body[data-theme="dark"] 下 --canvas 为 #24231f，此处默认浅色。
    backgroundColor: '#f7f5ef',
  },
};

export default config;
