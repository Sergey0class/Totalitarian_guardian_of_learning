// Точка входа Web UI Хранителя (v1.8.0). Дописана при сборке билда:
// в экспорте Google AI Studio её не было.
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App.tsx";
// Глобальные стили (Tailwind + тема Хранителя).
import "./index.css";

// Единственная точка монтирования: #root из index.html (StrictMode включён).
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
