import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The React build: ESM, React left to the host application, CSS in its own file.
export default defineConfig({
  plugins: [react()],
  build: {
    lib: {
      entry: "src/lib.ts",
      formats: ["es"],
      fileName: () => "rowport.js",
      cssFileName: "rowport",
    },
    rollupOptions: {
      external: ["react", "react-dom", "react-dom/client", "react/jsx-runtime"],
    },
    sourcemap: true,
  },
  test: {
    environment: "node",
    include: ["src/**/*.test.ts"],
  },
});
