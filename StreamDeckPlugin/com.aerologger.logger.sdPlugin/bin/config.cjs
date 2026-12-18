"use strict";
/**
 * Works out where the logger lives and how to run it.
 *
 * Everything is detected automatically; config.json (next to manifest.json)
 * can override it:
 *   projectDir        project folder (the one containing scripts/msfs_telemetry_logger.py)
 *                     (default: two folders above this plugin)
 *   python            Python to run the logger with, e.g. "py -3" or a full path to python.exe
 *                     (default: "py -3" if the Windows launcher exists, else "python")
 *   confirmStop       true = press the key twice to stop (avoids stopping by accident)
 *
 * The logger always runs in the background with no window: whichever Python is
 * chosen, its pythonw.exe (the windowless twin of python.exe) is what gets started.
 * Starting python.exe through the "py" launcher made Windows open an empty console
 * window for it - and closing that window killed the logger.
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

/**
 * The windowless pythonw.exe next to the interpreter that `python` runs, or null.
 * Asks that Python where it lives (sys.executable), so launchers ("py -3") and
 * virtual environments resolve to the real interpreter folder.
 */
function windowlessPython(python) {
  if (!python) return null;
  const exe = python.cmd.toLowerCase();
  if (path.basename(exe, ".exe") === "pythonw" && fs.existsSync(python.cmd)) return python;
  let executable;
  try {
    executable = execFileSync(python.cmd, [...python.args, "-c", "import sys; print(sys.executable)"],
      { encoding: "utf8", windowsHide: true, timeout: 15000, stdio: ["ignore", "pipe", "ignore"] }).trim();
  } catch {
    return null;
  }
  const pythonw = path.join(path.dirname(executable), "pythonw.exe");
  return fs.existsSync(pythonw) ? { cmd: pythonw, args: [] } : null;
}

function loadConfig() {
  const user = readUserConfig();
  const projectDir = findProjectDir(user.projectDir);
  const logDir = projectDir ? readLogDirectory(projectDir) : null;
  const python = pythonCommand(user.python);
  return {
    projectDir,
    script: projectDir && path.join(projectDir, LOGGER_SCRIPT),
    // Same files the logger uses (<project>/control).
    lockFile: projectDir && path.join(projectDir, "control", "logger.lock"),
    stopFile: projectDir && path.join(projectDir, "control", "STOP"),
    logDir,
    logFile: logDir && path.join(logDir, "telemetry_logger.log"),
    python: windowlessPython(python),
    pythonFound: python !== null,
    confirmStop: user.confirmStop !== false,
  };
}

module.exports = { loadConfig };
