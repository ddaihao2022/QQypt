import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import Components from 'unplugin-vue-components/vite'
import { AntDesignVueResolver } from 'unplugin-vue-components/resolvers'
import { resolve } from 'path'

export default defineConfig({
  plugins: [
    vue(),
    Components({
      resolvers: [
        AntDesignVueResolver({
          importStyle: false,
        }),
      ],
    }),
  ],
  resolve: {
    alias: {
      '@': resolve(__dirname, 'src'),
    },
  },
  server: {
    port: 3000,
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      },
    },
    watch: {
      // tools/ 下是校验脚本（会写临时文件）；
      // 编辑器/工具写入时会在源目录里留下 `.<name>.<pid>.<uuid>.tmpdir/`，
      // Vite 监听到这些临时目录会抛 EBUSY 直接带崩 dev server
      ignored: ['**/tools/**', '**/dist/**', '**/*.tmpdir/**'],
    },
  },
  build: {
    outDir: 'dist',
    assetsDir: 'assets',
  },
})
