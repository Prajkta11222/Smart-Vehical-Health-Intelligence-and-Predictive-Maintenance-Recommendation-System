const { spawn } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
const frontend = path.join(root, 'frontend');
const viteEntry = path.join(frontend, 'node_modules', 'vite', 'bin', 'vite.js');
const healthUrl = 'http://127.0.0.1:8000/api/v1/health';
const startupTimeoutMs = 120000;

async function waitForApi() {
  const startedAt = Date.now();
  while (Date.now() - startedAt < startupTimeoutMs) {
    try {
      const response = await fetch(healthUrl, { signal: AbortSignal.timeout(1500) });
      if (response.ok) {
        const health = await response.json();
        if (health.data?.status === 'healthy') return;
        if (health.data?.status === 'degraded') {
          throw new Error(
            `FastAPI is degraded (artifacts_loaded=${health.data.artifacts_loaded}, ` +
            `vehicle_mapping_available=${health.data.vehicle_mapping_available}, database=${health.data.database}).`
          );
        }
      }
    } catch (error) {
      if (error instanceof Error && error.message.startsWith('FastAPI is degraded')) throw error;
      await new Promise((resolve) => setTimeout(resolve, 750));
    }
  }
  throw new Error('FastAPI did not become ready within 120 seconds.');
}

async function start() {
  if (!fs.existsSync(viteEntry)) {
    throw new Error('Frontend dependencies are missing. Run npm --prefix frontend install once.');
  }

  await waitForApi();
  console.log('FastAPI is ready; starting Vite on http://localhost:5173');

  const vite = spawn(process.execPath, [viteEntry, '--host', '127.0.0.1', '--port', '5173', '--strictPort'], {
    cwd: frontend,
    env: process.env,
    stdio: 'inherit',
  });

  process.on('SIGINT', () => vite.kill('SIGINT'));
  process.on('SIGTERM', () => vite.kill('SIGTERM'));
  vite.on('error', (error) => {
    console.error(`Unable to start Vite: ${error.message}`);
    process.exitCode = 1;
  });
  vite.on('exit', (code, signal) => {
    if (signal) {
      process.exitCode = signal === 'SIGINT' ? 130 : 143;
    } else {
      process.exitCode = code ?? 1;
    }
  });
}

start().catch((error) => {
  console.error(error.message);
  process.exitCode = 1;
});
