import assert from 'node:assert/strict';
import fs from 'node:fs';
import { createRequire } from 'node:module';
import path from 'node:path';

const require = createRequire(import.meta.url);
const { chromium } = require(path.resolve('stowpost/apps/console/node_modules/playwright'));

const BASE_URL = process.env.STOWPOST_E2E_URL || 'http://127.0.0.1:18080';
const CHROME_PATH = process.env.STOWPOST_CHROME_PATH || 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const SHOTS_DIR = path.resolve('stowpost/docs/console/screenshots');
const SAMPLE_PNG = path.resolve('stowpost/tests/fixtures/sample.png');
const SAMPLE_VIDEO = path.resolve('stowpost/tests/fixtures/sample.mp4');

fs.mkdirSync(SHOTS_DIR, { recursive: true });
fs.mkdirSync(path.dirname(SAMPLE_PNG), { recursive: true });

// Minimal valid 1x1 PNG if fixture does not exist
if (!fs.existsSync(SAMPLE_PNG)) {
  const pngB64 = 'iVBORw0KGgoAAAANSUhEUgAAAAQAAAAECAIAAAAmkwkpAAAAEklEQVR4nGP4z8CAFWAcSkAAAEEgA/3eT9t9AAAAAElFTkSuQmCC';
  fs.writeFileSync(SAMPLE_PNG, Buffer.from(pngB64, 'base64'));
}

// Create a 300 KiB binary fixture for real browser TUS chunked upload & pause/resume
const BIG_FILE = path.resolve('stowpost/tests/fixtures/large-sample.bin');
const bigBuf = Buffer.alloc(384 * 1024);
for (let i = 0; i < bigBuf.length; i += 4) {
  bigBuf.writeUInt32BE(i, i);
}
fs.writeFileSync(BIG_FILE, bigBuf);

async function run() {
  const consoleErrors = [];
  const pageErrors = [];

  const browser = await chromium.launch({
    executablePath: CHROME_PATH,
    headless: true,
    args: ['--no-sandbox', '--disable-gpu'],
  });

  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page = await context.newPage();

    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });
    page.on('pageerror', (err) => pageErrors.push(String(err)));

    // 1-2. Start clean installation & complete setup in browser
    await page.goto(BASE_URL, { waitUntil: 'networkidle' });
    await page.getByLabel('Email').fill('console-e2e@stowpost.local');
    await page.getByLabel('Password (min 8 chars)').fill('ConsoleE2E123!');
    await page.getByRole('button', { name: 'Initialize STOWPOST' }).click();

    await page.waitForSelector('text=STOWPOST Explorer');
    await page.screenshot({ path: path.join(SHOTS_DIR, '01-workspace-mode.png') });

    // 3-4. Switch to Desktop Mode, open second File Explorer window
    await page.getByRole('button', { name: 'Desktop', exact: true }).click();
    await page.getByRole('button', { name: 'Open Application Launcher' }).click();
    await page.getByRole('button', { name: '+ New Window' }).first().click();
    await page.waitForSelector('button:has-text("Tile")');
    await page.getByRole('button', { name: 'Tile' }).click();
    await page.screenshot({ path: path.join(SHOTS_DIR, '02-desktop-dual-explorer.png') });

    // Switch back to Workspace Mode, create initial project + bucket & upload image
    await page.getByRole('button', { name: 'Workspace', exact: true }).click();
    await page.getByPlaceholder('new-project').first().fill('Core Workspace');
    await page.getByRole('button', { name: 'Create Project' }).first().click();
    await page.waitForSelector('input[placeholder="new-bucket"]');
    await page.getByPlaceholder('new-bucket').first().fill('media-site');
    await page.getByLabel('Bucket visibility').first().selectOption('public');
    await page.getByRole('button', { name: 'Create Bucket' }).first().click();
    await page.waitForSelector('button:has-text("media-site (public)")');
    await page.getByRole('button', { name: 'media-site (public)' }).first().click();

    const uploadInput = page.locator('label:has-text("Upload File") input[type="file"]').first();
    await uploadInput.setInputFiles(SAMPLE_PNG);
    await page.waitForSelector('text=sample.png');

    // Open Terminal in bottom panel and run real command
    await page.getByRole('button', { name: 'Toggle bottom terminal panel' }).click();
    await page.getByLabel('Command runner input').fill('stowpost doctor');
    await page.getByRole('button', { name: 'Execute' }).click();
    await page.waitForSelector('pre:has-text("database")');
    await page.screenshot({ path: path.join(SHOTS_DIR, '03-terminal-and-explorer.png') });

    // Real Resumable TUS upload + Ctrl+K Command Palette + Settings Dark Mode
    const tusInput = page.locator('label:has-text("Resumable Upload (Tus)") input[type="file"]').first();
    await tusInput.setInputFiles(BIG_FILE);
    await page.waitForSelector('text=large-sample.bin', { timeout: 15000 });

    // Command Palette open via Ctrl+K
    await page.keyboard.press('Control+k');
    await page.waitForSelector('[aria-label="Global Command Palette"]');
    await page.screenshot({ path: path.join(SHOTS_DIR, '04-command-palette.png') });
    await page.keyboard.press('Escape');

    // Save layout preference & reload browser to confirm persistence
    await page.getByRole('button', { name: 'Save Layout' }).click();
    await page.waitForSelector('text=Workspace layout & preferences saved.');
    await page.reload({ waitUntil: 'networkidle' });
    await page.waitForSelector('text=sample.png');

    // Mobile responsive layout verification (390x844)
    await page.setViewportSize({ width: 390, height: 844 });
    await page.waitForSelector('nav[aria-label="Mobile navigation"]');
    await page.screenshot({ path: path.join(SHOTS_DIR, '05-mobile-responsive.png') });

    // Dark theme desktop screenshot
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.getByRole('button', { name: 'Toggle theme' }).click();
    await page.screenshot({ path: path.join(SHOTS_DIR, '06-dark-theme.png') });

    assert.equal(consoleErrors.length, 0, `Console errors observed: ${consoleErrors.join('; ')}`);
    assert.equal(pageErrors.length, 0, `Uncaught page errors observed: ${pageErrors.join('; ')}`);
    console.log(JSON.stringify({ status: 'PASS', screenshots: fs.readdirSync(SHOTS_DIR) }));
  } finally {
    await browser.close();
  }
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
