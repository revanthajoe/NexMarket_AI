/** @type {import('tailwindcss').Config} */
module.exports = {
  darkMode: "class",
  content: [
    "./src/pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/components/**/*.{js,ts,jsx,tsx,mdx}",
    "./src/app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        // ── Semantic tokens: the values live in globals.css (:root) so there is one source of truth. ──
        primary: {
          DEFAULT: "rgb(var(--primary) / <alpha-value>)",       // #4682A9 icons, rings, indicators, chart series
          strong:  "rgb(var(--primary-strong) / <alpha-value>)", // #356A8D resting fill for buttons (white text 5.8:1)
          hover:   "rgb(var(--primary-hover) / <alpha-value>)",  // #2B5877
          soft:    "rgb(var(--primary-soft) / <alpha-value>)",
          text:    "rgb(var(--primary-text) / <alpha-value>)",   // readable steel blue for text on tints / dark surfaces
        },
        accent: {
          DEFAULT: "rgb(var(--accent) / <alpha-value>)",         // #6A5ACD AI actions and AI-generated content only
          hover:   "rgb(var(--accent-hover) / <alpha-value>)",
          soft:    "rgb(var(--accent-soft) / <alpha-value>)",
          text:    "rgb(var(--accent-text) / <alpha-value>)",
        },
        hero: "rgb(var(--hero) / <alpha-value>)",
        ink: {
          DEFAULT: "rgb(var(--ink) / <alpha-value>)",            // #171923
          muted:   "rgb(var(--ink-muted) / <alpha-value>)",      // #687386
        },
        canvas: "rgb(var(--canvas) / <alpha-value>)",            // #F4F6F9
        panel:  "rgb(var(--panel) / <alpha-value>)",             // #FFFFFF
        line:   "rgb(var(--line) / <alpha-value>)",              // #E5EAF1
        success: { DEFAULT: "rgb(var(--success) / <alpha-value>)", soft: "rgb(var(--success-soft) / <alpha-value>)", text: "rgb(var(--success-text) / <alpha-value>)" },
        warning: { DEFAULT: "rgb(var(--warning) / <alpha-value>)", soft: "rgb(var(--warning-soft) / <alpha-value>)", text: "rgb(var(--warning-text) / <alpha-value>)" },
        danger:  { DEFAULT: "rgb(var(--danger) / <alpha-value>)",  soft: "rgb(var(--danger-soft) / <alpha-value>)",  text: "rgb(var(--danger-text) / <alpha-value>)" },

        // ── Legacy palette names are remapped onto the identity so existing classes follow it. ──
        // Neutrals: ink-steel ramp (50 = canvas, 200 = border, 500 = secondary text, 900 = ink).
        slate: {
          50: "rgb(var(--slate-50) / <alpha-value>)", 100: "rgb(var(--slate-100) / <alpha-value>)", 200: "rgb(var(--slate-200) / <alpha-value>)", 300: "rgb(var(--slate-300) / <alpha-value>)", 400: "rgb(var(--slate-400) / <alpha-value>)",
          500: "rgb(var(--slate-500) / <alpha-value>)", 600: "rgb(var(--slate-600) / <alpha-value>)", 700: "rgb(var(--slate-700) / <alpha-value>)", 800: "rgb(var(--slate-800) / <alpha-value>)", 900: "rgb(var(--slate-900) / <alpha-value>)", 950: "rgb(var(--slate-950) / <alpha-value>)",
        },
        // Steel blue (primary). 500 = brand, 600 = button fill, 700 = hover.
        blue: {
          50: "rgb(var(--blue-50) / <alpha-value>)", 100: "rgb(var(--blue-100) / <alpha-value>)", 200: "rgb(var(--blue-200) / <alpha-value>)", 300: "rgb(var(--blue-300) / <alpha-value>)", 400: "#6C9DBF",
          500: "#4682A9", 600: "#356A8D", 700: "#2B5877", 800: "#234860", 900: "#1C384B", 950: "#12252F",
        },
        // Blue-violet (AI).
        violet: {
          50: "rgb(var(--violet-50) / <alpha-value>)", 100: "rgb(var(--violet-100) / <alpha-value>)", 200: "rgb(var(--violet-200) / <alpha-value>)", 300: "rgb(var(--violet-300) / <alpha-value>)", 400: "#8A7DDB",
          500: "#6A5ACD", 600: "#5A4AB8", 700: "#4A3C99", 800: "#3A2F78", 900: "#2B2358",
        },
        // Semantic ramps.
        green: {
          50: "rgb(var(--green-50) / <alpha-value>)", 100: "rgb(var(--green-100) / <alpha-value>)", 200: "rgb(var(--green-200) / <alpha-value>)", 300: "rgb(var(--green-300) / <alpha-value>)", 400: "#3AA173",
          500: "#198754", 600: "#146C43", 700: "#0F5132", 800: "#0C4128", 900: "#0A331F",
        },
        amber: {
          50: "rgb(var(--amber-50) / <alpha-value>)", 100: "rgb(var(--amber-100) / <alpha-value>)", 200: "rgb(var(--amber-200) / <alpha-value>)", 300: "rgb(var(--amber-300) / <alpha-value>)", 400: "#E2AB4D",
          500: "#D99A32", 600: "#946510", 700: "#8A5A0A", 800: "#6B470A", 900: "#4D3308",
        },
        red: {
          50: "rgb(var(--red-50) / <alpha-value>)", 100: "rgb(var(--red-100) / <alpha-value>)", 200: "rgb(var(--red-200) / <alpha-value>)", 300: "rgb(var(--red-300) / <alpha-value>)", 400: "#E06666",
          500: "#D64545", 600: "#B83A3A", 700: "#962E2E", 800: "#772626", 900: "#5A1D1D",
        },
        brand: {
          50: "rgb(var(--blue-50) / <alpha-value>)", 100: "rgb(var(--blue-100) / <alpha-value>)", 200: "rgb(var(--blue-200) / <alpha-value>)", 300: "rgb(var(--blue-300) / <alpha-value>)", 400: "#6C9DBF",
          500: "#4682A9", 600: "#356A8D", 700: "#2B5877", 800: "#234860", 900: "#1C384B", 950: "#12252F",
        },
        surface: {
          DEFAULT: "rgb(var(--canvas) / <alpha-value>)",
          card:    "rgb(var(--panel) / <alpha-value>)",
          border:  "rgb(var(--line) / <alpha-value>)",
          muted:   "rgb(var(--canvas-muted) / <alpha-value>)",
        },
        sidebar: {
          DEFAULT: "rgb(var(--sidebar) / <alpha-value>)",
          text:    "rgb(var(--ink-muted) / <alpha-value>)",
          active:  "rgb(var(--primary-soft) / <alpha-value>)",
        },
      },
      fontFamily: {
        sans: ["Inter", "system-ui", "sans-serif"],
        mono: ["JetBrains Mono", "monospace"],
      },
      backgroundImage: {
        "gradient-radial": "radial-gradient(var(--tw-gradient-stops))",
        "gradient-conic":  "conic-gradient(from 180deg at 50% 50%, var(--tw-gradient-stops))",
      },
      animation: {
        "fade-in":    "fadeIn 0.4s ease-out forwards",
        "fade-in-up": "fadeInUp 0.4s cubic-bezier(0.16, 1, 0.3, 1) forwards",
        "slide-up":   "slideUp 0.4s ease-out forwards",
        "scale-up":   "scaleUp 0.3s cubic-bezier(0.16, 1, 0.3, 1) forwards",
        "pulse-slow": "pulse 3s cubic-bezier(0.4, 0, 0.6, 1) infinite",
        "shimmer":    "shimmer 1.5s infinite",
      },
      keyframes: {
        fadeIn:    { from: { opacity: "0" },                           to: { opacity: "1" } },
        fadeInUp:  { from: { opacity: "0", transform: "translateY(8px)" }, to: { opacity: "1", transform: "translateY(0)" } },
        slideUp:   { from: { opacity: "0", transform: "translateY(16px)" }, to: { opacity: "1", transform: "translateY(0)" } },
        scaleUp:   { from: { opacity: "0", transform: "scale(0.96)" }, to: { opacity: "1", transform: "scale(1)" } },
        shimmer:   { "0%": { backgroundPosition: "-200% 0" }, "100%": { backgroundPosition: "200% 0" } },
      },
      boxShadow: {
        "brand":      "0 1px 2px rgb(var(--ink) / 0.12)",
        "card":       "0 1px 2px rgb(var(--ink) / 0.05)",
        "card-hover": "0 4px 14px rgb(var(--ink) / 0.07)",
        "sidebar":    "1px 0 0 rgb(var(--line))",
      },
    },
  },
  plugins: [],
};

// Aliases so every palette name used in the code base resolves to the identity palette.
const palette = module.exports.theme.extend.colors;
Object.assign(palette, {
  cyan: palette.blue, sky: palette.blue, teal: palette.blue,
  purple: palette.violet, indigo: palette.violet, fuchsia: palette.violet,
  emerald: palette.green, lime: palette.green,
  yellow: palette.amber, orange: palette.amber,
  rose: palette.red, pink: palette.red,
});
