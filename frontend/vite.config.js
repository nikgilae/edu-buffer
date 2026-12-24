import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const target = process.env.EDU_BUFFER_API_URL || "http://127.0.0.1:8000";
const publicHost = process.env.EDU_BUFFER_PUBLIC_ORIGIN ? new URL(process.env.EDU_BUFFER_PUBLIC_ORIGIN).hostname : null;
const securityHeaders = {
  "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'",
  "X-Content-Type-Options": "nosniff",
  "X-Frame-Options": "DENY",
  "Referrer-Policy": "no-referrer",
  "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
  "Cache-Control": "no-store",
};
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, strictPort: true, proxy: { "/api": { target, changeOrigin: false } } },
  preview: { headers: securityHeaders, allowedHosts: publicHost ? [publicHost] : [], port: 5173, strictPort: true, proxy: { "/api": { target, changeOrigin: false } } },
});
