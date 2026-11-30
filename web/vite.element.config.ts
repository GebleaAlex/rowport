import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The custom element: one file with React inside and the CSS injected into its shadow root.
export default defineConfig({
  plugins: [react()],
  define: { "process.env.NODE_ENV": JSON.stringify("production") },
  build: {
    emptyOutDir: false,
    lib: {
      entry: "src/element.tsx",
      formats: ["iife"],
      name: "Rowport",
      fileName: () => "rowport.element.js",
    },
  },
});
