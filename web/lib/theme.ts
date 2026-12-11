/**
 * Design tokens (PwC-inspired design language; neutral wordmark, open fonts, no PwC marks).
 * CSS uses the same values through the @theme block in app/globals.css.
 */
export const tokens = {
  color: {
    accent: "#FD5108",
    accentDark: "#D04A02",
    text: "#2D2D2D",
    textMuted: "#7D7D7D",
    border: "#DEDEDE",
    surface: "#FFFFFF",
    surfaceAlt: "#F5F7F8",
    risk: { HIGH: "#E0301E", MEDIUM: "#EB8C00", LOW: "#7D7D7D" } as Record<string, string>,
    graph: { entity: "#2D2D2D", context: "#DB536A", decision: "#FFB600", sanctioned: "#E0301E" } as Record<
      string,
      string
    >,
  },
} as const;
