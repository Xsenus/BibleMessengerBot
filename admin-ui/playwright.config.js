import { defineConfig, devices } from '@playwright/test';

// Smoke-тесты панели на моках API: сервер и база не нужны.
// Браузер: `npx playwright install chromium` или готовый Chromium через PW_CHROMIUM_PATH.
// В CI smoke проверяет именно ту сборку, которая затем попадёт в production-panel.
const preview = 'npx vite preview --host 127.0.0.1 --port 4173 --strictPort';
const prebuilt = process.env.PANEL_PREBUILT === '1';
const executablePath = process.env.PW_CHROMIUM_PATH || undefined;
const use = { ...devices['Desktop Chrome'], locale: 'ru-RU', timezoneId: 'Europe/Moscow', launchOptions: { executablePath } };

export default defineConfig({
  testDir: './tests',
  fullyParallel: true,
  forbidOnly: Boolean(process.env.CI),
  retries: 0,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: { baseURL: 'http://127.0.0.1:4173/panel/', trace: 'retain-on-failure' },
  projects: [
    { name: 'smoke', testIgnore: /screenshots\.spec\.js/, use },
    { name: 'screenshots', testMatch: /screenshots\.spec\.js/, use },
  ],
  webServer: {
    command: prebuilt ? preview : 'npm run build && ' + preview,
    url: 'http://127.0.0.1:4173/panel/',
    reuseExistingServer: !process.env.CI && !prebuilt,
    timeout: 120000,
  },
});
