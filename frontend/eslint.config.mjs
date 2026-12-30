import nextVitals from "eslint-config-next/core-web-vitals";

const config = [
  ...nextVitals,
  {
    // Existing loaders synchronize pending state with API requests. Surface the
    // new React 19 performance diagnostic without blocking the security upgrade.
    rules: { "react-hooks/set-state-in-effect": "warn" },
  },
];

export default config;
