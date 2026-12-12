import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { ErrorBoundary } from "./components";
import "@fontsource/inter/latin-400.css";
import "@fontsource/inter/latin-500.css";
import "@fontsource/inter/latin-600.css";
import "@fontsource/inter/latin-700.css";
import "./styles.css";
import "./visual.css";
import "./workplace.css";
// Por último: espaçamento, tema (tokens do Twenty) e, no fim, os ajustes de toque do celular.
import "./layout.css";
import "./theme.css";
import "./navigation.css";
document.documentElement.dataset.theme = "dark";
createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ErrorBoundary>
      <App />
    </ErrorBoundary>
  </React.StrictMode>,
);
