import React from "react";
import ReactDOM from "react-dom/client";
import "@/index.css";
import App from "@/App";
import { initErrorReporting } from "@/lib/errorReporting";

// Only when REACT_APP_SENTRY_DSN is set. Opening any page with ?sentry-test=1 throws one test error,
// to check that website errors reach Sentry (a short code, because long numbers are filtered out).
if (initErrorReporting() && new URLSearchParams(window.location.search).has("sentry-test")) {
  setTimeout(() => { throw new Error(`Sentry test error ${Math.random().toString(16).slice(2, 8)}`); }, 0);
}

const root = ReactDOM.createRoot(document.getElementById("root"));
root.render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
