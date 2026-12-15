import { defineConfig, type Plugin } from 'vite'
import { gzipSync } from 'node:zlib'
import react from '@vitejs/plugin-react'

// MapLibre ships its renderer and worker as a single prebuilt JS module.
// Keep the standard size limit for every other chunk, and check both the
// raw size and actual network cost of the on-demand map engine.
const chunkBudgets: Plugin = {
  name: 'geosorter-chunk-budgets',
  apply: 'build',
  generateBundle(_, bundle) {
    for (const item of Object.values(bundle)) {
      if (item.type !== 'chunk') continue
      const isMap = item.isDynamicEntry && item.moduleIds.some(
        (id) => /[/\\]maplibre-gl[/\\]dist[/\\]maplibre-gl\.js$/.test(id),
      )
      const bytes = Buffer.byteLength(item.code)
      const limit = isMap ? 1_060_000 : 500_000
      if (bytes > limit) {
        this.error(item.fileName + ' exceeds its JS budget of ' + limit + ' bytes')
      }
      if (isMap && gzipSync(item.code, { level: 5 }).length > 310_000) {
        this.error('The compressed map engine exceeds 310 kB')
      }
    }
  },
}

// The build output goes straight into the Python package's SPA mount point
// (api.create_app serves src/geosorter/webui when it exists). The dev server
// proxies /api to the running `geosorter serve` backend. Vitest config lives in
// vitest.config.ts to avoid a vite/vitest plugin-type version clash.
export default defineConfig({
  plugins: [react(), chunkBudgets],
  build: {
    outDir: '../src/geosorter/webui',
    emptyOutDir: true,
    chunkSizeWarningLimit: 1060, // per-chunk limits enforced above
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            { name: 'three-core', test: /[/\\]three[/\\]build[/\\]three\.core\.js$/ },
          ],
        },
      },
    },
  },
  server: {
    proxy: { '/api': 'http://127.0.0.1:8000' },
  },
})
