import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import legacy, { cspHashes } from '@vitejs/plugin-legacy'

// Content-Security-Policy of the built page, delivered as a <meta> tag so the
// hashes of the small inline scripts @vitejs/plugin-legacy adds (browser
// detection and the legacy loader) can be allowed exactly. No other inline
// script is allowed, so an `onerror=` attribute or <script> that slipped into
// note content cannot run. Applied at build time only: the dev server injects
// its own inline helpers. Directives a <meta> tag cannot carry
// (frame-ancestors) are sent as a header by main.py.
function cspMeta() {
  var policy = [
    "default-src 'self'",
    "script-src 'self' " + cspHashes.map(function (h) { return "'sha256-" + h + "'" }).join(' '),
    "style-src 'self' 'unsafe-inline'",   // React inline styles and the note's own formatting
    "img-src 'self' blob: data:",         // previews, lazily loaded uploads, the placeholder gif
    "connect-src 'self'",
    "font-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-src 'none'"
  ].join('; ')
  return {
    name: 'benchlens-csp-meta',
    apply: 'build',
    transformIndexHtml: function () {
      return [{
        tag: 'meta',
        attrs: { 'http-equiv': 'Content-Security-Policy', content: policy },
        injectTo: 'head-prepend'
      }]
    }
  }
}

// https://vitejs.dev/config/
export default defineConfig({
  plugins: [
    react(),
    legacy({
      targets: ['defaults', 'not IE 11', 'chrome >= 60', 'safari >= 10', 'ios >= 10'],
      additionalLegacyPolyfills: ['regenerator-runtime/runtime'],
      modernPolyfills: true
    }),
    cspMeta()
  ],
  server: {
    host: true,
    port: 5173,
    proxy: {
      // Proxy API requests to the FastAPI backend during development
      '/api': {
        target: 'http://localhost:8081',
        changeOrigin: false,
        secure: false,
      },
      '/health': {
        target: 'http://localhost:8081',
        changeOrigin: true,
        secure: false,
      }
    }
  },
  build: {
    outDir: 'dist',
    assetsDir: 'assets',
    // Ensure proper base path for production
    base: '/'
  }
})
