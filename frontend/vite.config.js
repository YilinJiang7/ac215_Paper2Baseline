import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

// In development the browser calls /api/*, and Vite forwards it to the backend,
// the same job nginx does in the Docker image. Set BACKEND_URL to point elsewhere.
const backend = process.env.BACKEND_URL || 'http://127.0.0.1:8000';
const proxy = { '/api': { target: backend, changeOrigin: true, rewrite: (path) => path.replace(/^\/api/, '') } };

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy },
  preview: { port: 4173, proxy },
  test: { environment: 'node', include: ['src/**/*.test.js'] },
});
