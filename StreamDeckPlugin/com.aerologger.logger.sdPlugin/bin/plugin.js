// Entry point. Stream Deck runs plugins as ES modules, so this file is one;
// the plugin itself is CommonJS (.cjs), which Node loads the same way however
// it is started.
import { createRequire } from "node:module";
import { appendFileSync, mkdirSync } from "node:fs";

const require = createRequire(import.meta.url);
try {
  require("./main.cjs");
} catch (e) {
  // Startup failed before main.cjs could set up its own log: record why.
  const logs = new URL("../logs/", import.meta.url);
  try {
    mkdirSync(logs, { recursive: true });
    appendFileSync(new URL("plugin.log", logs), `${new Date().toISOString()}  startup failed: ${e && e.stack}\n`);
  } catch {
    // nowhere else to report it
  }
  process.exit(1);
}
