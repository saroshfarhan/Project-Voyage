import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        // Palantir-inspired dark palette
        surface: {
          900: "#0a0b0d",
          800: "#0f1117",
          700: "#151921",
          600: "#1c2333",
          500: "#242d3d",
        },
        accent: {
          blue: "#1e90ff",
          cyan: "#00d4ff",
          green: "#00c896",
          amber: "#f5a623",
          red: "#ff4757",
        },
      },
      fontFamily: {
        mono: ["var(--font-mono)", "JetBrains Mono", "monospace"],
        sans: ["var(--font-sans)", "Inter", "sans-serif"],
      },
    },
  },
  plugins: [],
};
export default config;
