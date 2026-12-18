/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  darkMode: "class",
  // Without this, iOS latches hover: styles after a tap and leaves them stuck
  // until you tap elsewhere. Scopes every hover: variant to real pointers.
  future: { hoverOnlyWhenSupported: true },
  theme: {
    extend: {
      fontFamily: {
        sans: ['"Inter"', "system-ui", "-apple-system", "sans-serif"],
        mono: ['"JetBrains Mono"', "ui-monospace", "monospace"],
      },
      gridTemplateColumns: {
        14: "repeat(14, minmax(0, 1fr))",
        18: "repeat(18, minmax(0, 1fr))",
        22: "repeat(22, minmax(0, 1fr))",
      },
      boxShadow: {
        panel: "0 1px 2px rgba(0,0,0,0.06), 0 2px 8px rgba(0,0,0,0.04)",
        elevated: "0 2px 4px rgba(0,0,0,0.08), 0 8px 24px rgba(0,0,0,0.1)",
        dropdown: "0 4px 16px rgba(0,0,0,0.12), 0 16px 48px rgba(0,0,0,0.16)",
        "glow-accent": "0 0 20px rgba(105,115,255,0.08)",
      },
      colors: {
        pokemon: {
          red: "#E3350D",
          blue: "#3B4CCA",
          yellow: "#FFCB05",
          gold: "#B3A125",
        },
        accent: {
          DEFAULT: "rgb(var(--color-accent) / <alpha-value>)",
          hover: "rgb(var(--color-accent-hover) / <alpha-value>)",
          secondary: "rgb(var(--color-accent-secondary) / <alpha-value>)",
          tint: "rgb(var(--color-accent-tint) / <alpha-value>)",
          subtle: "rgb(var(--color-accent-subtle) / <alpha-value>)",
        },
        success: "rgb(var(--color-success) / <alpha-value>)",
        warning: "rgb(var(--color-warning) / <alpha-value>)",
        page: "rgb(var(--color-bg-page) / <alpha-value>)",
        surface: "rgb(var(--color-bg-surface) / <alpha-value>)",
        elevated: "rgb(var(--color-bg-elevated) / <alpha-value>)",
        inset: "rgb(var(--color-bg-inset) / <alpha-value>)",
        overlay: "rgb(var(--color-overlay) / <alpha-value>)",
        border: "rgb(var(--color-border) / <alpha-value>)",
        "border-input": "rgb(var(--color-border-input) / <alpha-value>)",
        "content-primary": "rgb(var(--color-text-primary) / <alpha-value>)",
        "content-secondary": "rgb(var(--color-text-secondary) / <alpha-value>)",
        "content-tertiary": "rgb(var(--color-text-tertiary) / <alpha-value>)",
        "content-muted": "rgb(var(--color-text-muted) / <alpha-value>)",
        "content-faint": "rgb(var(--color-text-faint) / <alpha-value>)",
      },
    },
  },
  plugins: [],
};
