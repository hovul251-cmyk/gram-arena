import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// На GitHub Pages проект открывается по адресу /<имя-репозитория>/.
// Для локальной разработки используется корень.
export default defineConfig(({ command }) => ({
  plugins: [react()],
  base: command === 'build' ? '/gram-arena/' : '/',
}));
