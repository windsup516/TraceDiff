import { defineConfig } from '@playwright/test'

const port = Number(process.env.TRACEDIFF_E2E_PORT || 18768)
const baseURL = 'http://127.0.0.1:' + port
export default defineConfig({
  testDir: './tests',
  timeout: 20_000,
  fullyParallel: false,
  workers: 1,
  reporter: 'list',
  use: {
    baseURL,
    viewport: { width: 1440, height: 960 },
    reducedMotion: 'reduce',
    launchOptions: { executablePath: process.env.TRACEDIFF_CHROME || undefined },
    trace: 'retain-on-failure',
  },
  webServer: {
    command: 'cd .. && python3 -m tracediff demo --no-open --port ' + port,
    url: baseURL + '/api/health',
    reuseExistingServer: false,
    timeout: 15_000,
  },
})
