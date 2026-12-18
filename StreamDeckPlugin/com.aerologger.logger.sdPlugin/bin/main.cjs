"use strict";
/**
 * Aerologger Stream Deck plugin.
 *
 * Talks to Stream Deck over its plugin WebSocket (Node's built-in WebSocket,
 * so no packages are needed) and drives two keys:
 *   Start / Stop Logger  press to start; press twice to stop and save
 *   Logger Status        flight phase, sample rate, recording time; press to open the log folder
 *
 * Status is checked once a second, and only while at least one key is visible.
 */
const fs = require("node:fs");
const path = require("node:path");
const { spawn } = require("node:child_process");

// Stream Deck discards a plugin's console output, so startup and fatal errors
// go to logs/plugin.log in the plugin folder (kept small: overwritten each start).
const LOG_FILE = path.join(__dirname, "..", "logs", "plugin.log");
function fileLog(message) {
  try {
    fs.mkdirSync(path.dirname(LOG_FILE), { recursive: true });
    fs.appendFileSync(LOG_FILE, `${new Date().toISOString()}  ${message}\n`);
  } catch {
    // nowhere else to report it
  }
}
try { fs.rmSync(LOG_FILE, { force: true }); } catch { /* ignore */ }
fileLog(`started: node ${process.version}, args ${JSON.stringify(process.argv.slice(2))}`);
process.on("uncaughtException", (e) => {
  fileLog(`crash: ${e && e.stack ? e.stack : e}`);
  process.exit(1);
});

const { loadConfig } = require("./config.cjs");
const { LoggerMonitor } = require("./monitor.cjs");
const { renderToggle, renderStatus } = require("./render.cjs");

const TOGGLE = "com.aerologger.logger.toggle";
const STATUS = "com.aerologger.logger.status";
const CONFIRM_WINDOW_MS = 3000;
const TICK_MS = 1000;

function readArgs(argv) {
  const args = {};
  for (let i = 2; i < argv.length - 1; i++) {
    if (argv[i].startsWith("-")) args[argv[i].slice(1)] = argv[i + 1];
  }
  return args;
}

const args = readArgs(process.argv);
const config = loadConfig();
const monitor = new LoggerMonitor(config);
const contexts = new Map();        // context -> { action, lastImage }
let confirmUntil = 0;
let stopPending = false;           // we asked the logger to stop; tick the key once it has saved
let lastState = null;
let timer = null;
let blinkOn = true;

const ws = new WebSocket(`ws://127.0.0.1:${args.port}`);

function send(message) {
  if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(message));
}

function log(message) {
  send({ event: "logMessage", payload: { message: `[Aerologger] ${message}` } });
}

function render() {
  const now = Date.now();
  const status = monitor.status();
  blinkOn = !blinkOn;
  const confirming = now < confirmUntil && ["logging", "paused", "waiting", "waiting_flight", "connected",
                                             "reconnecting"]
    .includes(status.state);

  // A finished save: flash a tick on the start/stop keys.
  if (status.state === "off" && (stopPending || lastState === "saving")) {
    for (const [context, entry] of contexts) {
      if (entry.action === TOGGLE) send({ event: "showOk", context });
    }
  }
  if (status.state === "off" || status.state === "error") stopPending = false;
  if (status.state === "error" && lastState !== "error" && status.message) log(status.message);
  if (status.state === "nosim" && lastState !== "nosim") log(status.message);
  lastState = status.state;

  for (const [context, entry] of contexts) {
    const image = entry.action === TOGGLE
      ? renderToggle(status, { confirming, blinkOn, now })
      : renderStatus(status, { blinkOn, now });
    if (image !== entry.lastImage) {
      send({ event: "setImage", context, payload: { image, target: 0 } });
      entry.lastImage = image;
    }
  }
}

function updateTimer() {
  if (contexts.size && !timer) {
    timer = setInterval(render, TICK_MS);
  } else if (!contexts.size && timer) {
    clearInterval(timer);
    timer = null;
  }
}

function onToggle(context) {
  const status = monitor.status();
  const now = Date.now();
  let result = { ok: true };

  switch (status.state) {
    case "off":
    case "error":
    case "nosim":
      confirmUntil = 0;
      result = monitor.start();
      break;
    case "setup":
      result = { ok: false, message: "Logger script not found - set projectDir in config.json" };
      break;
    case "starting":
    case "saving":
      result = { ok: false, message: `The logger is ${status.state}, please wait` };
      break;
    default:
      // Running (waiting for the sim, logging, paused...): stop - twice if confirmation is on.
      if (config.confirmStop && now >= confirmUntil) {
        confirmUntil = now + CONFIRM_WINDOW_MS;
      } else {
        confirmUntil = 0;
        result = monitor.stop();
        stopPending = result.ok;
      }
  }
  if (!result.ok) {
    send({ event: "showAlert", context });
    log(result.message);
  }
  render();
}

function onStatus(context) {
  if (!config.logDir) {
    send({ event: "showAlert", context });
    return;
  }
  spawn("explorer.exe", [config.logDir], { detached: true, stdio: "ignore" }).unref();
}

ws.addEventListener("open", () => {
  send({ event: args.registerEvent, uuid: args.pluginUUID });
  log(config.projectDir ? `Logger folder: ${config.projectDir}` : "Logger script not found");
  log(config.python ? `Python (no window): ${config.python.cmd}` : "pythonw.exe not found - set python in config.json");
});

ws.addEventListener("message", (message) => {
  let data;
  try {
    data = JSON.parse(message.data);
  } catch {
    return;
  }
  const { event, action, context } = data;
  switch (event) {
    case "willAppear":
      contexts.set(context, { action, lastImage: null });
      updateTimer();
      render();
      break;
    case "willDisappear":
      contexts.delete(context);
      updateTimer();
      break;
    case "keyDown":
      if (action === TOGGLE) onToggle(context);
      else if (action === STATUS) onStatus(context);
      break;
    case "systemDidWakeUp":
      for (const entry of contexts.values()) entry.lastImage = null;
      render();
      break;
  }
});

ws.addEventListener("close", (e) => {
  fileLog(`connection closed (code ${e.code})`);
  process.exit(0);
});
ws.addEventListener("error", (e) => {
  fileLog(`connection error: ${e && (e.message || (e.error && e.error.message)) || "unknown"}`);
  process.exit(1);
});
