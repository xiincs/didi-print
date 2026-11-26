/**
 * 把 DEEPSEEK_API_KEY 写进 vendor/app-secrets.json，供 Electron 打包进安装包。
 *
 * - vendor/ 已被 .gitignore 忽略，密钥不会进仓库。
 * - 未设置环境变量时保留现有文件（避免重复打包时把内置密钥清掉）。
 * - 安装包内含明文密钥：仅用于自己的家用电脑，不要把安装包外传。
 */
import fs from 'node:fs';
import path from 'node:path';

const root = process.cwd();
const target = path.join(root, 'vendor', 'app-secrets.json');
const key = (process.env.DEEPSEEK_API_KEY || '').trim();

if (!key) {
  if (fs.existsSync(target)) {
    console.warn('[secrets] DEEPSEEK_API_KEY 未设置，沿用现有 vendor/app-secrets.json');
  } else {
    console.warn('[secrets] DEEPSEEK_API_KEY 未设置，安装包将不带内置密钥');
  }
  process.exit(0);
}

fs.mkdirSync(path.dirname(target), { recursive: true });
fs.writeFileSync(target, `${JSON.stringify({ DEEPSEEK_API_KEY: key }, null, 2)}\n`, 'utf8');
console.log('[secrets] 已写入 vendor/app-secrets.json（vendor/ 已被 git 忽略）');
