import next from "eslint-config-next";

const config = [
  ...next,
  { ignores: [".next/**", "node_modules/**", "coverage/**", "bench-results/**"] },
  {
    files: ["src/app/api/**", "src/services/**", "src/infra/**"],
    rules: { "no-console": "error" },
  },
];

export default config;
