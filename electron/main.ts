import { app, BrowserWindow, clipboard, dialog, ipcMain, Menu, shell } from 'electron';
import { ChildProcess, spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import path from 'node:path';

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

function startBackend(): void {
  const target = resolveBackendCommand();
  if (target === null) {
    console.log('[didi] 跳过后端启动（DIDI_PRINT_SKIP_BACKEND=1）');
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
    if (!quitting) {
      dialog.showErrorBox(
        '打印助手已停止',
        '后台服务意外退出。请重新打开“滴滴打印”；如果反复出现，请查看日志。',
      );
    }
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

  app.whenReady().then(async () => {
    ensureAutoStart();
    startBackend();
    const backendReady = await waitForHealth();
    await createWindow(backendReady);

    app.on('activate', () => {
      if (BrowserWindow.getAllWindows().length === 0) {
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
    stopBackend();
  });
}
