import type { Config } from "tailwindcss";

const config: Config = {
  content: [
    "./pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./components/**/*.{js,ts,jsx,tsx,mdx}",
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        // Dark navy base
        bg: "#070b16",
        surface: "#0c1322",
        "surface-2": "#111a2e",
        border: "#1c2740",
        muted: "#7d8aa3",
        // Gold accent system
        accent: "#e9c46a",
        "accent-dim": "#caa53d",
        "accent-deep": "#9c7d28",
        gold: "#e9c46a",
        // Semantic
        green: { 400: "#34d399", 500: "#10b981" },
        red: { 400: "#fb7185", 500: "#f43f5e" },
        yellow: { 400: "#facc15" },
      },
      fontFamily: {
        mono: ["'JetBrains Mono'", "monospace"],
        sans: ["Outfit", "Inter", "sans-serif"],
      },
      animation: {
        "pulse-slow": "pulse 3s cubic-bezier(0.4, 0, 0.6, 1) infinite",
        "fade-in": "fadeIn 0.3s ease-in-out",
      },
      keyframes: {
        fadeIn: { "0%": { opacity: "0", transform: "translateY(4px)" }, "100%": { opacity: "1", transform: "translateY(0)" } },
      },
    },
  },
  plugins: [],
};

export default config;
