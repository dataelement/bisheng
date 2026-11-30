import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vitest/config';

export default defineConfig({
  resolve: { alias: { '~': fileURLToPath(new URL('../src', import.meta.url)) }, dedupe: ['react', 'react-dom'] },
  esbuild: { jsx: 'automatic' },
  // vite.config.ts injects __APP_ENV__ at build time; without it every module
  // that reads the app base URL throws before a single test file loads.
  define: { __APP_ENV__: JSON.stringify({ BASE_URL: '/workspace' }) },
  test: { environment: 'jsdom', include: ['test/f026*.test.tsx'] },
});
