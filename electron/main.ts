import { app, BrowserWindow, clipboard, dialog, ipcMain, Menu, screen, shell } from 'electron';
import type { Display } from 'electron';
import { ChildProcess, spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';
import { OVERLAY_TITLE, overlayHtml } from './overlay';

const isDev = !app.isPackaged;
const backendPort = Number(process.env.DIDI_PRINT_PORT || 8080);
const backendUrl = `http://127.0.0.1:${backendPort}`;
const rendererDevUrl = process.env.ELECTRON_RENDERER_URL || 'http://127.0.0.1:5173';

let backendProcess: ChildProcess | null = null;
let mainWindow: BrowserWindow | null = null;
let quitting = false;

function repoRoot(): string {
  return path.resolve(__dirname, '..', '..');
}

/**
 * 打包版的用户配置放在 Electron userData（%APPDATA%\滴滴打印\config.yaml）。
 * 首次启动从安装包内复制示例配置；升级安装不会覆盖用户修改。
 */
function ensureUserConfig(): string | undefined {
  if (!app.isPackaged) {
    return undefined;
  }
  const configPath = path.join(app.getPath('userData'), 'config.yaml');
  if (!fs.existsSync(configPath)) {
    const example = path.join(process.resourcesPath, 'config.default.yaml');
    if (fs.existsSync(example)) {
      try {
        fs.copyFileSync(example, configPath);
        console.log(`[didi] 已创建用户配置: ${configPath}`);
      } catch (error) {
        console.error('[didi] 创建用户配置失败', error);
      }
    }
  }
  return fs.existsSync(configPath) ? configPath : undefined;
}

/** 窗口/任务栏图标：与界面内品牌 logo 同源（build/icon.ico）。 */
function resolveAppIcon(): string | undefined {
  const candidate = app.isPackaged
    ? path.join(process.resourcesPath, 'icon.ico')
    : path.join(repoRoot(), 'build', 'icon.ico');
  return fs.existsSync(candidate) ? candidate : undefined;
}

function resolveBackendCommand(): { command: string; args: string[]; cwd: string } | null {
  if (process.env.DIDI_PRINT_SKIP_BACKEND === '1') {
    return null;
  }
  if (process.env.DIDI_PRINT_BACKEND_EXE) {
    const command = process.env.DIDI_PRINT_BACKEND_EXE;
    return { command, args: [], cwd: path.dirname(command) };
  }
  if (app.isPackaged) {
    const command = path.join(process.resourcesPath, 'backend', 'didi-print-backend.exe');
    return { command, args: [], cwd: path.dirname(command) };
  }
  const command = path.join(repoRoot(), 'backend', '.venv', 'Scripts', 'python.exe');
  return { command, args: ['-m', 'app'], cwd: path.join(repoRoot(), 'backend') };
}

/** 安装包内置的密钥（vendor/ 已在 git 中忽略，构建脚本生成）。 */
function loadPackagedSecrets(): Record<string, string> {
  const file = path.join(process.resourcesPath, 'vendor', 'app-secrets.json');
  try {
    if (!fs.existsSync(file)) {
      return {};
    }
    const parsed: unknown = JSON.parse(fs.readFileSync(file, 'utf8'));
    if (parsed !== null && typeof parsed === 'object') {
      return Object.fromEntries(
        Object.entries(parsed as Record<string, unknown>).filter(
          (entry): entry is [string, string] => typeof entry[1] === 'string',
        ),
      );
    }
  } catch (error) {
    console.error('[didi] 读取内置密钥失败', error);
  }
  return {};
}

/** 家庭电脑登录后自动待命，保证微信文件能及时被监听。 */
function ensureAutoStart(): void {
  if (!app.isPackaged || process.env.DIDI_PRINT_NO_AUTOSTART === '1') {
    return;
  }
  try {
    if (!app.getLoginItemSettings().openAtLogin) {
      app.setLoginItemSettings({ openAtLogin: true });
      console.log('[didi] 已设置开机自启');
    }
  } catch (error) {
    console.error('[didi] 设置开机自启失败', error);
  }
}

async function startBackend(): Promise<void> {
  const target = resolveBackendCommand();
  if (target === null) {
    console.log('[didi] 跳过后端启动（DIDI_PRINT_SKIP_BACKEND=1）');
    return;
  }
  // 上一次 Electron 异常退出时，它拉起的后端可能还活着并占着端口。
  // 先探测一下，能连上就直接复用，避免再拉一个绑定失败、又误报“服务已停止”。
  if (await checkHealth()) {
    console.log('[didi] 检测到已有后端在运行，复用现有服务');
    return;
  }
  if (!fs.existsSync(target.command)) {
    dialog.showErrorBox(
      '找不到后端程序',
      `请先创建 backend/.venv 并安装依赖，或设置 DIDI_PRINT_BACKEND_EXE。\n\n${target.command}`,
    );
    return;
  }

  const dataDir =
    process.env.DIDI_PRINT_DATA_DIR ||
    (app.isPackaged ? path.join(app.getPath('userData'), 'data') : undefined);
  const configPath = ensureUserConfig();

  console.log(`[didi] 启动后端: ${target.command}`);
  if (app.isPackaged) {
    console.log(`[didi] 配置文件: ${configPath ?? '安装包内默认配置（只读）'}`);
  }
  const backendEnv: NodeJS.ProcessEnv = {
    ...process.env,
    DIDI_PRINT_PORT: String(backendPort),
    // 内置桌面 skill 由 Electron 自带 Node 运行，安装包不额外依赖 Node。
    DIDI_DESKTOP_SKILL_NODE: process.execPath,
    DIDI_DESKTOP_SKILL_ELECTRON: '1',
    ...(dataDir ? { DIDI_PRINT_DATA_DIR: dataDir } : {}),
    ...(configPath ? { DIDI_PRINT_CONFIG: configPath } : {}),
    ...(app.isPackaged ? { DIDI_PRINT_RESOURCES: process.resourcesPath } : {}),
    PYTHONUTF8: '1',
  };
  if (app.isPackaged && !backendEnv.DEEPSEEK_API_KEY) {
    const embedded = loadPackagedSecrets().DEEPSEEK_API_KEY;
    if (embedded) {
      backendEnv.DEEPSEEK_API_KEY = embedded;
    }
  }
  backendProcess = spawn(target.command, target.args, {
    cwd: target.cwd,
    env: backendEnv,
    stdio: ['ignore', 'pipe', 'pipe'],
    windowsHide: true,
  });

  backendProcess.stdout?.on('data', (chunk: Buffer) => {
    process.stdout.write(`[backend] ${chunk.toString()}`);
  });
  backendProcess.stderr?.on('data', (chunk: Buffer) => {
    process.stderr.write(`[backend] ${chunk.toString()}`);
  });
  backendProcess.on('exit', (code, signal) => {
    console.log(`[didi] 后端退出 code=${code} signal=${signal}`);
    backendProcess = null;
    hideOverlayWindows();
    if (quitting) {
      return;
    }
    // 端口被别的后端占着时，新进程会绑定失败并退出；只要 /healthz 还能
    // 访问，就说明打印助手仍在正常工作，不应该弹“服务已停止”。
    void checkHealth().then((healthy) => {
      if (quitting) {
        return;
      }
      if (healthy) {
        console.log('[didi] 已有其他后端在运行，忽略本次退出');
        return;
      }
      dialog.showErrorBox(
        '打印助手已停止',
        '后台服务意外退出。请重新打开“滴滴打印”；如果反复出现，请查看日志。',
      );
    });
  });
}

function stopBackend(): void {
  quitting = true;
  if (!backendProcess || backendProcess.pid === undefined) {
    return;
  }
  if (process.platform === 'win32') {
    spawnSync('taskkill', ['/pid', String(backendProcess.pid), '/T', '/F'], {
      windowsHide: true,
      stdio: 'ignore',
    });
  } else {
    backendProcess.kill('SIGTERM');
  }
  backendProcess = null;
}

function checkHealth(): Promise<boolean> {
  return new Promise((resolve) => {
    const request = http.get(`${backendUrl}/healthz`, { timeout: 1500 }, (response) => {
      response.resume();
      resolve(response.statusCode !== undefined && response.statusCode < 500);
    });
    request.on('timeout', () => {
      request.destroy();
      resolve(false);
    });
    request.on('error', () => resolve(false));
  });
}

async function waitForHealth(timeoutMs = 60_000): Promise<boolean> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (await checkHealth()) {
      return true;
    }
    await new Promise((resolve) => setTimeout(resolve, 400));
  }
  return false;
}

function loadErrorPage(window: BrowserWindow, title: string, detail: string): void {
  const html = `<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
  <title>${title}</title>
  <style>body{font-family:"Microsoft YaHei",sans-serif;background:#eaf2fc;color:#123;display:flex;
  align-items:center;justify-content:center;height:100vh;margin:0}main{background:#fff;border-radius:20px;
  padding:36px 44px;box-shadow:0 12px 40px rgba(20,70,140,.12);max-width:640px}
  h1{font-size:28px;margin:0 0 12px}p{line-height:1.8;color:#456}</style></head>
  <body><main><h1>${title}</h1><p>${detail}</p></main></body></html>`;
  const encoded = encodeURIComponent(html);
  void window.loadURL(`data:text/html;charset=utf-8,${encoded}`);
}

/* ------------------------------------------------------------------ */
/* 屏幕边缘「Agent 接管」覆盖层                                         */
/* ------------------------------------------------------------------ */

type CaptureOverlayState =
  | 'armed'
  | 'running'
  | 'paused'
  | 'done'
  | 'error'
  | 'hidden';

interface CaptureOverlayPayload {
  state: CaptureOverlayState;
  title?: string;
  detail?: string;
  message?: string;
  seconds?: number;
}

// WDA_EXCLUDEFROMCAPTURE 需要 Windows 10 2004（build 19041）及以上；
// 旧系统只能拍到黑块，会把 Agent 的截图整个挡黑，因此宁可不显示特效。
function supportsCaptureExclusion(): boolean {
  if (process.platform !== 'win32') {
    return true;
  }
  try {
    const build = Number(process.getSystemVersion().split('.')[2] ?? '0');
    return build === 0 || build >= 19041;
  } catch {
    return true;
  }
}

// DIDI_CAPTURE_OVERLAY=0 可临时关闭；用于排查截图/OCR 兼容性问题。
const OVERLAY_ENABLED =
  process.env.DIDI_CAPTURE_OVERLAY !== '0' && supportsCaptureExclusion();
const OVERLAY_DONE_MS = 2_600;
const OVERLAY_ERROR_MS = 5_200;
const OVERLAY_MAX_MS = 5 * 60 * 1000;
const OVERLAY_FADE_MS = 360;
const overlayWindows = new Map<number, BrowserWindow>();
let overlayPayload: CaptureOverlayPayload = { state: 'hidden' };
let overlayHideTimer: NodeJS.Timeout | null = null;
let overlaySafetyTimer: NodeJS.Timeout | null = null;
let overlayScreenHooksBound = false;

let cachedOverlayFontUrl: string | null | undefined;

function overlayFontUrl(): string | null {
  if (cachedOverlayFontUrl !== undefined) {
    return cachedOverlayFontUrl;
  }
  const fontPath = app.isPackaged
    ? path.join(process.resourcesPath, 'inter-latin-wght-normal.woff2')
    : path.join(
        repoRoot(),
        'node_modules',
        '@fontsource-variable',
        'inter',
        'files',
        'inter-latin-wght-normal.woff2',
      );
  try {
    // 覆盖层是 data: 页面，不能直接读 file:// 字体；内联成 data URL 才能加载。
    const data = fs.readFileSync(fontPath);
    cachedOverlayFontUrl = `data:font/woff2;base64,${data.toString('base64')}`;
  } catch {
    cachedOverlayFontUrl = null;
  }
  return cachedOverlayFontUrl;
}

function overlayUrl(): string {
  const html = overlayHtml(overlayFontUrl() ?? undefined);
  return `data:text/html;charset=utf-8,${encodeURIComponent(html)}`;
}

function createOverlayWindow(display: Display): BrowserWindow {
  const window = new BrowserWindow({
    x: display.bounds.x,
    y: display.bounds.y,
    width: Math.max(1, display.bounds.width),
    height: Math.max(1, display.bounds.height),
    frame: false,
    transparent: true,
    backgroundColor: '#00000000',
    resizable: false,
    movable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    skipTaskbar: true,
    focusable: false,
    hasShadow: false,
    show: false,
    title: OVERLAY_TITLE,
    webPreferences: {
      preload: path.join(__dirname, 'overlay-preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      backgroundThrottling: false,
    },
  });

  // 置顶但不抢焦点、鼠标完全穿透；截图/OCR 里看不到这层特效。
  window.setAlwaysOnTop(true, 'screen-saver');
  window.setFocusable(false);
  window.setIgnoreMouseEvents(true, { forward: true });
  window.setContentProtection(true);
  window.setMenuBarVisibility(false);
  if (process.platform === 'darwin') {
    window.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
  }

  window.on('closed', () => {
    overlayWindows.delete(display.id);
  });

  void window.loadURL(overlayUrl());
  return window;
}

function destroyOverlayWindows(): void {
  for (const window of overlayWindows.values()) {
    if (!window.isDestroyed()) {
      window.destroy();
    }
  }
  overlayWindows.clear();
}

function dispatchOverlayState(
  window: BrowserWindow,
  payload: CaptureOverlayPayload,
  show: boolean,
): void {
  const send = (): void => {
    if (!window.isDestroyed()) {
      window.webContents.send('overlay:state', payload);
    }
  };
  if (window.webContents.isLoadingMainFrame()) {
    window.webContents.once('did-finish-load', send);
  } else {
    send();
  }
  if (show && !window.isVisible()) {
    // showInactive 不会把键盘焦点从微信抢走。
    window.showInactive();
  }
}

function rebuildOverlayWindows(): void {
  if (!OVERLAY_ENABLED) {
    destroyOverlayWindows();
    return;
  }
  destroyOverlayWindows();
  for (const display of screen.getAllDisplays()) {
    overlayWindows.set(display.id, createOverlayWindow(display));
  }
  if (overlayPayload.state !== 'hidden') {
    for (const window of overlayWindows.values()) {
      dispatchOverlayState(window, overlayPayload, true);
    }
  }
}

function clearOverlayTimers(): void {
  if (overlayHideTimer !== null) {
    clearTimeout(overlayHideTimer);
    overlayHideTimer = null;
  }
  if (overlaySafetyTimer !== null) {
    clearTimeout(overlaySafetyTimer);
    overlaySafetyTimer = null;
  }
}

function hideOverlayWindows(): void {
  clearOverlayTimers();
  overlayPayload = { state: 'hidden' };
  for (const window of overlayWindows.values()) {
    dispatchOverlayState(window, { state: 'hidden' }, false);
  }
  overlayHideTimer = setTimeout(() => {
    overlayHideTimer = null;
    for (const window of overlayWindows.values()) {
      if (!window.isDestroyed()) {
        window.hide();
      }
    }
  }, OVERLAY_FADE_MS);
}

function sanitizeOverlayPayload(raw: unknown): CaptureOverlayPayload | null {
  if (raw === null || typeof raw !== 'object') {
    return null;
  }
  const value = raw as Record<string, unknown>;
  const state = typeof value.state === 'string' ? value.state : '';
  if (
    state !== 'armed' &&
    state !== 'running' &&
    state !== 'paused' &&
    state !== 'done' &&
    state !== 'error' &&
    state !== 'hidden'
  ) {
    return null;
  }
  const text = (input: unknown, limit: number): string | undefined =>
    typeof input === 'string' ? input.slice(0, limit) : undefined;
  const seconds = Number(value.seconds);
  return {
    state,
    title: text(value.title, 80),
    detail: text(value.detail, 180),
    message: text(value.message, 180),
    seconds: Number.isFinite(seconds)
      ? Math.min(10, Math.max(1, Math.round(seconds)))
      : undefined,
  };
}

function applyOverlayPayload(raw: unknown): void {
  if (!OVERLAY_ENABLED) {
    return;
  }
  const payload = sanitizeOverlayPayload(raw);
  if (payload === null) {
    return;
  }
  // 结束态之后迟到的 running 进度不要覆盖“完成/失败”画面。
  if (
    payload.state === 'running' &&
    (overlayPayload.state === 'done' || overlayPayload.state === 'error')
  ) {
    return;
  }
  // 只清掉“准备隐藏”的定时器；接管期间的总时长兜底不能每次进度都重置。
  if (overlayHideTimer !== null) {
    clearTimeout(overlayHideTimer);
    overlayHideTimer = null;
  }
  overlayPayload = payload;
  if (payload.state === 'hidden') {
    hideOverlayWindows();
    return;
  }
  if (overlayWindows.size === 0) {
    rebuildOverlayWindows();
  }
  for (const window of overlayWindows.values()) {
    dispatchOverlayState(window, payload, true);
  }
  if (payload.state === 'done') {
    if (overlaySafetyTimer !== null) {
      clearTimeout(overlaySafetyTimer);
      overlaySafetyTimer = null;
    }
    overlayHideTimer = setTimeout(hideOverlayWindows, OVERLAY_DONE_MS);
  } else if (payload.state === 'error') {
    if (overlaySafetyTimer !== null) {
      clearTimeout(overlaySafetyTimer);
      overlaySafetyTimer = null;
    }
    overlayHideTimer = setTimeout(hideOverlayWindows, OVERLAY_ERROR_MS);
  } else if (overlaySafetyTimer === null) {
    // 兜底：即使前端没发结束事件，也不会让特效永久留在屏幕上。
    overlaySafetyTimer = setTimeout(hideOverlayWindows, OVERLAY_MAX_MS);
  }
}

function setupOverlayWindows(): void {
  if (!OVERLAY_ENABLED) {
    return;
  }
  rebuildOverlayWindows();
  if (overlayScreenHooksBound) {
    return;
  }
  overlayScreenHooksBound = true;
  const refresh = (): void => rebuildOverlayWindows();
  screen.on('display-added', refresh);
  screen.on('display-removed', refresh);
  screen.on('display-metrics-changed', refresh);
}

function closeOverlayWindows(): void {
  clearOverlayTimers();
  overlayPayload = { state: 'hidden' };
  destroyOverlayWindows();
}

async function createWindow(backendReady: boolean): Promise<void> {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 900,
    minWidth: 1024,
    minHeight: 700,
    show: false,
    backgroundColor: '#eaf2fc',
    autoHideMenuBar: true,
    title: '滴滴打印',
    icon: resolveAppIcon(),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      spellcheck: false,
    },
  });

  mainWindow.once('ready-to-show', () => {
    mainWindow?.maximize();
    mainWindow?.show();
    if (process.env.DIDI_PRINT_KIOSK === '1') {
      mainWindow?.setKiosk(true);
    }
  });

  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith('https://') || url.startsWith('http://')) {
      void shell.openExternal(url);
    }
    return { action: 'deny' };
  });

  // Electron 不会像浏览器那样自带右键菜单，这里给输入框补上剪切/复制/粘贴/全选。
  const contextWindow = mainWindow;
  contextWindow.webContents.on('context-menu', (_event, params) => {
    if (!params.isEditable) {
      return;
    }
    const menu = Menu.buildFromTemplate([
      { label: '剪切', role: 'cut', enabled: params.editFlags.canCut },
      { label: '复制', role: 'copy', enabled: params.editFlags.canCopy },
      { label: '粘贴', role: 'paste', enabled: params.editFlags.canPaste },
      { type: 'separator' },
      { label: '全选', role: 'selectAll', enabled: params.editFlags.canSelectAll },
    ]);
    menu.popup({ window: contextWindow });
  });

  mainWindow.on('closed', () => {
    closeOverlayWindows();
    mainWindow = null;
  });

  if (!backendReady) {
    loadErrorPage(
      mainWindow,
      '打印助手没有启动',
      '后台服务未能在 60 秒内就绪。请检查是否已安装 Python 依赖，或查看命令行窗口中的错误信息。',
    );
    return;
  }

  if (isDev) {
    await mainWindow.loadURL(rendererDevUrl);
    if (process.env.DIDI_PRINT_DEVTOOLS === '1') {
      mainWindow.webContents.openDevTools({ mode: 'detach' });
    }
  } else {
    await mainWindow.loadURL(`${backendUrl}/`);
  }
}

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) {
        mainWindow.restore();
      }
      mainWindow.focus();
    }
  });

  ipcMain.handle('app:get-runtime', () => ({
    version: app.getVersion(),
    backendUrl,
    isDev,
    backendManaged: backendProcess !== null,
  }));

  ipcMain.handle('app:quit', () => {
    app.quit();
  });

  ipcMain.handle('app:read-clipboard-text', () => clipboard.readText());

  // 渲染进程把「微信读取接管 / 进度 / 完成」状态发过来；只接受主窗口。
  ipcMain.on('overlay:state', (event, payload: unknown) => {
    if (mainWindow === null || event.sender !== mainWindow.webContents) {
      return;
    }
    applyOverlayPayload(payload);
  });

  app.whenReady().then(async () => {
    ensureAutoStart();
    await startBackend();
    setupOverlayWindows();
    const backendReady = await waitForHealth();
    await createWindow(backendReady);

    app.on('activate', () => {
      if (mainWindow === null) {
        setupOverlayWindows();
        void createWindow(true);
      }
    });
  });

  app.on('window-all-closed', () => {
    if (process.platform !== 'darwin') {
      app.quit();
    }
  });

  app.on('before-quit', () => {
    closeOverlayWindows();
    stopBackend();
  });
}
