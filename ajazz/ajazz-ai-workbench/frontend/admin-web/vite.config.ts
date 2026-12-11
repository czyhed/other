import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: { proxy: { '/api/admin/': 'http://127.0.0.1:8000', '/api/v1/bootstrap/admin': 'http://127.0.0.1:8000' } },
});
