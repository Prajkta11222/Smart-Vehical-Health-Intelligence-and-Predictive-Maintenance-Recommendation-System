const { spawn } = require('node:child_process');
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
const candidates = [
  process.env.PYTHON,
  path.join(root, '.venv-1', 'Scripts', 'python.exe'),
  path.join(root, '.venv', 'Scripts', 'python.exe'),
  path.join(root, 'backend', '.venv', 'Scripts', 'python.exe'),
  path.join(root, '.venv-1', 'bin', 'python'),
  path.join(root, '.venv', 'bin', 'python'),
  'python',
].filter(Boolean);

const requiredImports = 'import fastapi, uvicorn, pandas, numpy, sklearn, joblib, sqlalchemy, shap, dotenv';
const python = candidates.find((candidate) => {
  if (path.isAbsolute(candidate) && !fs.existsSync(candidate)) return false;
  const check = spawnSync(candidate, ['-c', requiredImports], { cwd: root, stdio: 'ignore' });
  return !check.error && check.status === 0;
});

if (!python) {
  console.error('No Python environment has the required backend packages. Install backend/requirements-dev.txt in a virtual environment.');
  process.exit(1);
}

console.log(`Using Python: ${python}`);

const child = spawn(python, process.argv.slice(2), {
  cwd: path.join(root, 'backend'),
  env: process.env,
  stdio: 'inherit',
});

process.on('SIGINT', () => child.kill('SIGINT'));
process.on('SIGTERM', () => child.kill('SIGTERM'));

child.on('error', (error) => {
  console.error(`Unable to start Python: ${error.message}`);
  process.exitCode = 1;
});

child.on('exit', (code, signal) => {
  if (signal) {
    process.exitCode = signal === 'SIGINT' ? 130 : 143;
  } else {
    process.exitCode = code ?? 1;
  }
});
