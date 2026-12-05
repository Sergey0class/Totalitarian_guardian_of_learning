// Конфигурация сборки Web UI (v1.8.0). Дописана при сборке билда:
// в экспорте Google AI Studio её не было.
//
// base: "./" — собранный каталог ui/ работает из любого пути; статику
// отдаёт Python-сервер (core/ui_server.py), Node на машине ученика
// НЕ нужен.
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  base: "./",
  plugins: [react(), tailwindcss()],
  build: {
    outDir: "dist",
    emptyOutDir: true,
    chunkSizeWarningLimit: 900,
  },
});
