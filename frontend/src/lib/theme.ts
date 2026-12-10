"use client";

import { useTheme } from "next-themes";

/**
 * JS-side mirror of the design tokens in globals.css, for places that cannot use CSS variables or Tailwind classes:
 * Recharts props, react-hot-toast styles and the global error shell (which renders without the app stylesheet).
 * Keep the values in sync with the :root block in globals.css.
 */
export const theme = {
  primary: "#4682A9",
  primaryStrong: "#356A8D",
  primaryHover: "#2B5877",
  primarySoft: "#E8F0F6",
  accent: "#6A5ACD",
  accentSoft: "#F1EFFB",
  ink: "#171923",
  inkMuted: "#687386",
  canvas: "#F4F6F9",
  panel: "#FFFFFF",
  line: "#E5EAF1",
  success: "#198754",
  successSoft: "#E8F5EE",
  warning: "#D99A32",
  warningSoft: "#FDF6E7",
  danger: "#D64545",
  dangerSoft: "#FDECEC",
  dangerText: "#962E2E",
} as const;

/** Ordered categorical series for charts: steel blue leads, violet only as the AI/secondary series. */
/** Dark-mode counterpart of `theme` (same keys). */
export const darkTheme = {
  ...theme,
  primary: "#4682A9",
  primarySoft: "#17293A",
  accent: "#8B7CF6",
  accentSoft: "#211E42",
  ink: "#F1F5F9",
  inkMuted: "#A0AEC0",
  canvas: "#090C12",
  panel: "#141C28",
  line: "#283547",
  successSoft: "#113026",
  warningSoft: "#342A18",
  dangerSoft: "#3A1E24",
  dangerText: "#EC8E8E",
} as const;

export type ThemeColors = { [K in keyof typeof theme]: string };

/** Colours for the active theme. For Recharts props, toasts and other places CSS variables cannot reach. */
export function useThemeColors(): ThemeColors {
  const { resolvedTheme } = useTheme();
  return resolvedTheme === "dark" ? darkTheme : theme;
}

export const chartSeries = [theme.primary, theme.accent, theme.success, theme.warning, theme.danger, theme.inkMuted] as const;

export function chartAxisFor(colors: ThemeColors) {
  return { stroke: colors.inkMuted, grid: colors.line };
}
