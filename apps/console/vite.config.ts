import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      output: {
        manualChunks: {
          'vendor-react': ['react', 'react-dom', '@tanstack/react-query', 'zustand', 'lucide-react'],
          'vendor-windowing': ['react-resizable-panels', 'react-rnd', '@dnd-kit/core', 'cmdk', 'motion'],
          'vendor-terminal': ['@xterm/xterm', '@xterm/addon-fit'],
          'vendor-editor': ['monaco-editor', '@monaco-editor/react'],
          'vendor-media': ['hls.js', 'uplot'],
          'vendor-uppy': ['@uppy/core', '@uppy/tus'],
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/v1': 'http://127.0.0.1:8080',
      '/s3': 'http://127.0.0.1:8080',
      '/dav': 'http://127.0.0.1:8080',
      '/images': 'http://127.0.0.1:8080',
      '/i': 'http://127.0.0.1:8080',
      '/videos': 'http://127.0.0.1:8080',
      '/sites': 'http://127.0.0.1:8080',
      '/s': 'http://127.0.0.1:8080',
      '/metrics': 'http://127.0.0.1:8080',
    },
  },
});
