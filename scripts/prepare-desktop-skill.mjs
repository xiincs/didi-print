import { cpSync, existsSync, mkdirSync } from 'node:fs';
import { execSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..');
const source = path.join(root, 'electron', 'desktop-skill');
const target = path.join(root, 'vendor', 'desktop-skill');
const marker = path.join(
  target,
  'node_modules',
  '@zavora-ai',
  'computer-use-mcp',
  'dist',
  'http.js',
);

mkdirSync(target, { recursive: true });
cpSync(path.join(source, 'package.json'), path.join(target, 'package.json'));

if (existsSync(marker)) {
  console.log('[desktop-skill] 已就绪:', target);
  process.exit(0);
}

console.log('[desktop-skill] 安装内置桌面自动化 skill…');
execSync('npm install --omit=optional --no-audit --no-fund', {
  cwd: target,
  stdio: 'inherit',
});
console.log('[desktop-skill] 完成:', target);
