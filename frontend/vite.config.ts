import path from 'path';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // The short form changes the host, and then the API can't tell its own page from another.
    proxy: { '/api': { target: 'http://127.0.0.1:8000', changeOrigin: false } },
  },
  resolve: {
    alias: { '@': path.resolve(import.meta.dirname, './src') },
  },
  build: {
    // The files load from this PC, so splitting them wouldn't make it faster.
    chunkSizeWarningLimit: 1000,
    // Everything the interface is made of asks to have its license go along with it.
    license: { fileName: 'licenses.txt' },
  },
  test: {
    environment: 'jsdom',
    // The test of the color schemes reads them from their file.
    css: true,
    restoreMocks: true,
    unstubGlobals: true,
  },
});
