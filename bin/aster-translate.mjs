#!/usr/bin/env node
import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { readFileSync, statSync } from 'node:fs';
import { delimiter, isAbsolute, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const pkg = JSON.parse(readFileSync(join(root, 'package.json'), 'utf8'));
const flags = ['-I', '-B', '-X', 'utf8'];
const entry = join(root, 'app', '程序', '网页入口.py');
const help = `Aster 翻译 / Aster Translate ${pkg.version} · Windows
  aster-translate             启动本机工作台 / Start the local workbench
  aster-translate --doctor    离线检查环境 / Check local dependencies, assets and ports
  aster-translate --help      显示帮助 / Show help
  aster-translate --version   显示版本 / Show version

Node.js 24+, Python 3.10+, PyMuPDF >=1.26.5,<1.29, Pillow >=10, Google Chrome
Jobs: %LOCALAPPDATA%\\AsterTranslate\\jobs
${pkg.homepage}`;

function isFile(path) {
  try { return statSync(path).isFile(); } catch { return false; }
}

function chromePath() {
  const custom = process.env.ASTER_CHROME;
  if (custom) return isAbsolute(custom) && isFile(custom) ? custom : null;
  return ['ProgramFiles', 'LOCALAPPDATA', 'ProgramFiles(x86)']
    .map(name => process.env[name]).filter(Boolean)
    .map(dir => join(dir, 'Google', 'Chrome', 'Application', 'chrome.exe')).find(isFile);
}

// Use the same isolated interpreter for dependency checks and the workbench.
// Skip the Store redirector: a preflight must not open an installer.
function pythonPath() {
  const paths = (process.env.PATH || '').split(delimiter).map(p => p.trim().replace(/^"|"$/g, ''));
  const alias = join(process.env.LOCALAPPDATA || '', 'Microsoft', 'WindowsApps').toLowerCase();
  const candidates = new Set(paths.filter(isAbsolute).map(dir => join(dir, 'python.exe')));
  const probe = [
    'import sys,re',
    'if sys.version_info < (3,10): sys.exit(10)',
    'import pymupdf,PIL',
    'def version(s): return tuple(map(int,re.match(r"(\\d+)\\.(\\d+)\\.(\\d+)",s).groups()))',
    'if not (1,26,5) <= version(pymupdf.VersionBind) < (1,29,0): sys.exit(11)',
    'if version(PIL.__version__) < (10,0,0): sys.exit(12)',
    'print("Python", sys.version.split()[0], "| PyMuPDF", pymupdf.VersionBind, "| Pillow", PIL.__version__)',
  ].join('\n');
  for (const exe of candidates) {
    if (exe.toLowerCase() === join(alias, 'python.exe') || !isFile(exe)) continue;
    const result = spawnSync(exe, [...flags, '-c', probe], {
      cwd: root, windowsHide: true, timeout: 20000, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'],
    });
    if (result.status === 0 && result.stdout.startsWith('Python ')) return { exe, versions: result.stdout.trim() };
  }
  return null;
}

function checkFiles() {
  for (const name of pkg.files) {
    if (!isFile(join(root, name))) throw new Error(`缺少文件 / Missing file: ${name}`);
  }
  // Read the runtime's own pin without loading any task or executing engine code.
  const tools = readFileSync(join(root, 'app/程序/引擎/网页/tools.mjs'), 'utf8');
  const bridge = tools.match(/export\s+const\s+bridgeHash\s*=\s*['"]([a-f0-9]{64})['"]/u)?.[1];
  const pins = {
    'app/程序/引擎/作业/bridge.py': bridge,
    'app/运行素材/skills/paper-layout-zh-v1.0.zip': '6691b422e17d15c12ae45b340fbf4b2b87776ea848a90479b48d43f44f46ad59',
    'app/运行素材/onepagent/onepagent.html': 'b487d50c29bbbd81ed6a8e2ddf6a8a38d762f0b409d512b0abc6d6ea3757a65f',
    'app/运行素材/onepagent/marked-11.1.1.min.js': 'f33a2d78362bde001670e3a29b01fd0dc16a7f9194d042a775af89270ab38b74',
    'skill-src/SKILL.md': '3629eaf8e66032630ad4491642ef521c8da244484dda8cd493c6caa843184726',
  };
  for (const [name, expected] of Object.entries(pins)) {
    const hash = createHash('sha256').update(readFileSync(join(root, name))).digest('hex');
    if (hash !== expected) throw new Error(`文件校验失败 / SHA-256 mismatch: ${name}`);
  }
}

function checkWorkbench(exe) {
  // Parse the entry points without importing them or starting a web server.
  const probe = [
    'from pathlib import Path',
    'import sys',
    'for name in sys.argv[1:]:',
    '    data=Path(name).read_bytes()',
    '    compile(data,name,"exec")',
    '    if name.endswith("网页入口.py") and b".pyw" in data: sys.exit(1)',
  ].join('\n');
  const modules = pkg.files.filter(name => name.startsWith('app/') && name.endsWith('.py'));
  const result = spawnSync(exe, [...flags, '-c', probe, ...modules], {
    cwd: root, stdio: 'ignore', windowsHide: true, timeout: 10000,
  });
  if (result.status !== 0) throw new Error('工作台模块不兼容，请重新获取完整包 / Incompatible workbench modules. Download the complete package.');
}

function checkPorts(exe) {
  // Bind and release loopback only. Never connect to or query an existing listener.
  const probe = [
    'import socket,sys',
    'for port in (28750,28751):',
    '    with socket.socket() as s:',
    '        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)',
    '        try: s.bind(("127.0.0.1",port))',
    '        except OSError: sys.exit(port-28749)',
  ].join('\n');
  const result = spawnSync(exe, [...flags, '-c', probe], { cwd: root, stdio: 'ignore', windowsHide: true, timeout: 10000 });
  if (result.status !== 0) {
    const ports = [1, 2].includes(result.status) ? String(28749 + result.status) : '28750/28751';
    throw new Error(`本机端口不可用 / Loopback port unavailable: ${ports}`);
  }
}

function main(args) {
  const [action] = args;
  if (args.length > 1 || ![undefined, '--doctor', '--help', '-h', '--version', '-v'].includes(action)) {
    console.error(help);
    return 2;
  }
  if (action === '--help' || action === '-h') { console.log(help); return 0; }
  if (action === '--version' || action === '-v') { console.log(pkg.version); return 0; }
  if (process.platform !== 'win32') throw new Error('当前仅支持 Windows / Windows only.');
  if (Number(process.versions.node.split('.')[0]) < 24) throw new Error('需要 Node.js 24+ / Node.js 24+ required.');
  const doctor = action === '--doctor';
  if (doctor) console.log(`Aster Translate ${pkg.version} | Node.js ${process.versions.node}`);
  if (!isAbsolute(process.env.LOCALAPPDATA || '')) throw new Error('缺少本机用户目录 / LOCALAPPDATA must be an absolute path.');
  checkFiles();
  if (doctor) console.log('[OK] Package files + SHA-256 (5)');
  const chrome = chromePath();
  if (!chrome) throw new Error('未找到 Google Chrome / Install Chrome or set ASTER_CHROME to its absolute executable path.');
  if (doctor) console.log('[OK] Google Chrome');
  const py = pythonPath();
  if (!py) throw new Error('请检查 PATH 中的 python.exe 及依赖 / Need Python 3.10+ with PyMuPDF >=1.26.5,<1.29 and Pillow >=10.\npython -m pip install "PyMuPDF>=1.26.5,<1.29" "Pillow>=10"');
  if (doctor) {
    console.log(`[OK] ${py.versions}`);
    checkWorkbench(py.exe);
    console.log('[OK] Workbench Python modules');
    checkPorts(py.exe);
    console.log('[OK] 127.0.0.1:28750, 28751\n本机预检通过 / Local checks passed.');
    return 0;
  }
  const child = spawnSync(py.exe, [...flags, entry], {
    cwd: root, stdio: 'inherit', env: { ...process.env, ASTER_NODE: process.execPath, ASTER_CHROME: chrome },
  });
  if (child.error) throw new Error('无法启动工作台 / Could not start the workbench.');
  return child.status ?? 1;
}

try { process.exitCode = main(process.argv.slice(2)); }
catch (error) { console.error(`Aster: ${error.message}`); process.exitCode = 1; }
