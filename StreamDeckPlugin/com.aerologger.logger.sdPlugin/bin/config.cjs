"use strict";
/**
 * Works out where the logger lives and how to run it.
 *
 * Everything is detected automatically; config.json (next to manifest.json)
 * can override it:
 *   projectDir        project folder (the one containing scripts/msfs_telemetry_logger.py)
 *                     (default: two folders above this plugin)
 *   python            command used to run the logger, e.g. "py -3"
 *                     (default: "py -3" if the Windows launcher exists, else "python")
 *   showLoggerWindow  true = open the logger in a console window via Start_Logger.cmd
 *   confirmStop       true = press the key twice to stop (avoids stopping by accident)
 */
const fs = require("node:fs");
const path = require("node:path");
const { execFileSync } = require("node:child_process");

const LOGGER_SCRIPT = path.join("scripts", "msfs_telemetry_logger.py");
const PLUGIN_DIR = path.resolve(__dirname, "..");

function readUserConfig() {
  try {
    return JSON.parse(fs.readFileSync(path.join(PLUGIN_DIR, "config.json"), "utf8"));
  } catch {
    return {};
  }
}

function findProjectDir(configured) {
  if (configured) return path.resolve(configured);
  // The plugin is installed as a link, so resolve it back to its real folder:
  // <project>/StreamDeckPlugin/com.aerologger.logger.sdPlugin
  let dir;
  try {
    dir = fs.realpathSync(PLUGIN_DIR);
  } catch {
    dir = PLUGIN_DIR;
  }
  for (let i = 0; i < 4; i++) {
    if (fs.existsSync(path.join(dir, LOGGER_SCRIPT))) return dir;
    dir = path.dirname(dir);
  }
  return null;
}

function expandWindowsVars(text) {
  return text.replace(/%([^%]+)%/g, (whole, name) => process.env[name] ?? whole);
}

/** LOG_DIRECTORY as set in the logger script (read only - the script isn't changed). */
function readLogDirectory(projectDir) {
  try {
    const source = fs.readFileSync(path.join(projectDir, LOGGER_SCRIPT), "utf8");
    const match = source.match(/^LOG_DIRECTORY\s*=\s*r?(["'])(.*?)\1/m);
    if (match && match[2] && !match[2].includes("{location}")) {
      return path.resolve(expandWindowsVars(match[2]));
    }
  } catch {
    // fall through to the default
  }
  return projectDir;
}

function commandExists(name) {
  try {
    execFileSync("where", [name], { stdio: "ignore", windowsHide: true });
    return true;
  } catch {
    return false;
  }
}

function pythonCommand(configured) {
  if (configured) {
    const parts = configured.trim().split(/\s+/);
    return { cmd: parts[0], args: parts.slice(1) };
  }
  if (commandExists("py")) return { cmd: "py", args: ["-3"] };
  if (commandExists("python")) return { cmd: "python", args: [] };
  return null;
}

function loadConfig() {
  const user = readUserConfig();
  const projectDir = findProjectDir(user.projectDir);
  const logDir = projectDir ? readLogDirectory(projectDir) : null;
  return {
    projectDir,
    script: projectDir && path.join(projectDir, LOGGER_SCRIPT),
    startCmd: projectDir && path.join(projectDir, "Start_Logger.cmd"),
    // Same files the logger and Stop_Logger.cmd use (<project>/control).
    lockFile: projectDir && path.join(projectDir, "control", "logger.lock"),
    stopFile: projectDir && path.join(projectDir, "control", "STOP"),
    logDir,
    logFile: logDir && path.join(logDir, "telemetry_logger.log"),
    python: pythonCommand(user.python),
    showLoggerWindow: user.showLoggerWindow === true,
    confirmStop: user.confirmStop !== false,
  };
}

module.exports = { loadConfig };
