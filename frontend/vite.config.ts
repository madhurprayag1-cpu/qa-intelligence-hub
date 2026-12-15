/// <reference types="vitest/config" />
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  test: {
    // Unit tests run in a simulated browser DOM; no network or backend.
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
    restoreMocks: true,
    unstubGlobals: true,
    coverage: {
      provider: 'v8',
      // Measure every source file, not only the ones a test happens to import,
      // so untested views count against the floor.
      include: ['src/**/*.{ts,tsx}'],
      exclude: ['src/**/*.test.{ts,tsx}', 'src/test/**', 'src/main.tsx', 'src/**/*.d.ts'],
      reporter: ['text-summary', 'text'],
      // Floor = today's numbers rounded down. Raise it as tests are added;
      // never lower it.
      thresholds: {
        statements: 74,
        branches: 66,
        functions: 62,
        lines: 75,
      },
    },
  },
})
