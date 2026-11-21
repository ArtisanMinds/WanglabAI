import { createRequire } from 'node:module';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = new URL('../../../', import.meta.url);

export async function launchChromium({ executablePath = process.env.ACCEPTANCE_CHROMIUM, args = [] } = {}) {
  const locations = [
    [fileURLToPath(new URL('package.json', root)), 'playwright-core'],
    [fileURLToPath(new URL('wangh/dsh/apps/web/package.json', root)), 'playwright'],
    ['/tmp/wanglab020-browser/package.json', 'playwright-core']
  ];
  for (const [location, name] of locations) {
    let resolved;
    try {
      resolved = createRequire(location).resolve(name);
    } catch (error) {
      if (error.code === 'MODULE_NOT_FOUND') continue;
      throw error;
    }
    const loaded = await import(pathToFileURL(resolved).href);
    const { chromium } = loaded.chromium ? loaded : loaded.default;
    return chromium.launch({ executablePath, headless: true, args: ['--no-sandbox', ...args] });
  }
  throw new Error('Install the repository Playwright dependencies before running Chromium acceptance.');
}
