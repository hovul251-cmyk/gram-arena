import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// На GitHub Pages проект открывается по адресу /<имя-репозитория>/.
// Для локальной разработки используется корень и proxy на локальный backend.
export default defineConfig(({ command }) => ({
  plugins: [react()],
  base: command === 'build' ? '/gram-arena/' : '/',
  server: {
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
}));
