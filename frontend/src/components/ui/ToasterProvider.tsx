"use client";

import { Toaster } from "react-hot-toast";
import { useThemeColors } from "@/lib/theme";

export function ToasterProvider() {
  const theme = useThemeColors();
  return (
    <Toaster
      position="bottom-right"
      toastOptions={{
        style: {
          background: theme.panel,
          color: theme.ink,
          border: `1px solid ${theme.line}`,
          boxShadow: "0 4px 14px rgba(0, 0, 0, 0.12)",
        },
        success: { iconTheme: { primary: theme.success, secondary: theme.panel } },
        error: { iconTheme: { primary: theme.danger, secondary: theme.panel } },
        loading: { iconTheme: { primary: theme.primary, secondary: theme.line } },
      }}
    />
  );
}
