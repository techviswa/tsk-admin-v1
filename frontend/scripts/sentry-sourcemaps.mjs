// After `craco build`: send the source maps privately to Sentry so website errors show real file names and
// lines, then delete them from build/ so they are never published.
// Runs only when SENTRY_AUTH_TOKEN is set (the Vercel production build). Anywhere else it does nothing.
import { execFileSync } from 'node:child_process';
import { readdirSync, rmSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const TARGET = 'taskoora/taskoora-admin-frontend';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const jsDir = path.join(root, 'build', 'static', 'js');

if (!process.env.SENTRY_AUTH_TOKEN) {
  console.log('Sentry source maps: skipped (no SENTRY_AUTH_TOKEN).');
  process.exit(0);
}

// @sentry/cli does not export its entry file, so call it by path.
const cli = path.join(root, 'node_modules', '@sentry', 'cli', 'dist', 'bin.cjs');
const run = (...args) => execFileSync(process.execPath, [cli, ...args], { stdio: 'inherit', cwd: root });

try {
  // Debug IDs tie each published .js file to its map, so no release name has to match.
  run('sourcemaps', 'inject', jsDir);
  run('sourcemaps', 'upload', TARGET, jsDir);
} catch (error) {
  // A failed upload must not block a release; errors just stay hard to read until the next build.
  console.warn(`Sentry source maps: upload failed, continuing the build. ${error.message}`);
  process.exit(0);
}

const maps = readdirSync(jsDir).filter(name => name.endsWith('.map'));
for (const name of maps) rmSync(path.join(jsDir, name));
console.log(`Sentry source maps: uploaded, then removed ${maps.length} map files from the published build.`);
