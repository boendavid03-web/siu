/* SIU Service Worker
 * 策略：
 *  - API（/chat /state /config /push/ /persona /fs /title 等）一律 network-only，POST 不缓存；
 *  - HTML 导航 network-first（改了页面不会被旧缓存盖住）；
 *  - 图标 cache-first；
 *  - install 预缓存 app shell，activate 清理旧版本缓存。
 */
const SW_VERSION = 'siu-pwa-v1.0.4-u';
const SHELL_CACHE = SW_VERSION + '-shell';

const SHELL_ASSETS = [
  '/',
  '/manifest.webmanifest',
  '/icons/icon-192.png',
  '/icons/icon-512.png',
  '/icons/icon-maskable-512.png',
  '/icons/apple-touch-icon.png'
];

// 这些前缀的 GET 请求永远走网络，不写缓存
const API_PREFIXES = [
  '/chat', '/state', '/config', '/push/', '/persona', '/fs',
  '/title', '/rain/', '/autostart', '/grab', '/schedule/',
  '/health', '/pending',
  // SIU 2.0 认知层：这些 GET 以前会被"其余静态资源"分支写进壳缓存，导致读到陈旧数据
  '/memory/', '/profile/', '/proactive/', '/auth/', '/markers/',
  // SIU 2.1：隐私配置、上下文预览与来源、记忆权限、画像否认/禁止推断、解除静音
  '/privacy/', '/context/', '/memory/usage', '/profile/deny', '/profile/suppress',
  '/profile/suppressed', '/proactive/unmute'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE).then((cache) => cache.addAll(SHELL_ASSETS))
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys.filter((key) => key !== SHELL_CACHE).map((key) => caches.delete(key))
      )
    )
  );
  self.clients.claim();
});

function isApiPath(pathname) {
  return API_PREFIXES.some((p) => pathname === p || pathname.startsWith(p));
}

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') {
    // POST / 其他方法：纯网络，绝不缓存
    return;
  }
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // API：network-only
  if (isApiPath(url.pathname)) return;

  // 图标：cache-first
  if (url.pathname.startsWith('/icons/')) {
    event.respondWith(
      caches.match(req).then((hit) => {
        if (hit) return hit;
        return fetch(req).then((res) => {
          const copy = res.clone();
          caches.open(SHELL_CACHE).then((c) => c.put(req, copy));
          return res;
        });
      })
    );
    return;
  }

  // manifest / sw 自身：network-only，避免改了资源被旧缓存钉住
  if (url.pathname === '/manifest.webmanifest' || url.pathname === '/sw.js') return;

  // HTML 导航：network-first，离线时回退缓存壳
  if (req.mode === 'navigate' || url.pathname === '/') {
    event.respondWith(
      fetch(req)
        .then((res) => {
          const copy = res.clone();
          caches.open(SHELL_CACHE).then((c) => c.put('/', copy));
          return res;
        })
        .catch(() => caches.match('/'))
    );
    return;
  }

  // 其余静态资源：默认 network-first，成功后回写缓存
  event.respondWith(
    fetch(req)
      .then((res) => {
        const copy = res.clone();
        caches.open(SHELL_CACHE).then((c) => c.put(req, copy));
        return res;
      })
      .catch(() => caches.match(req))
  );
});
