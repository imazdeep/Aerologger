"use strict";
/**
 * Starts/stops the logger and works out what it is doing - without changing it.
 *
 *   running?  The logger holds control/logger.lock locked while it runs, so
 *             reading that file fails with EBUSY. This works however the
 *             logger was started (this plugin, Start_Logger.cmd, by hand).
 *   doing?    The latest lines of telemetry_logger.log (waiting for the sim,
 *             logging, flight phase, paused, saving...).
 *   start     Runs the logger script (hidden, or in a window via Start_Logger.cmd).
 *   stop      Creates control/STOP - exactly what Stop_Logger.cmd does. The
 *             logger then saves the flight log and exits.
 *
 * Each status check is one small file read plus a stat; the log tail is only
 * re-read when the log file changes.
 */
const fs = require("node:fs");
const path = require("node:path");
const { spawn } = require("node:child_process");

const LOG_TAIL_BYTES = 32 * 1024;
const STARTING_GRACE_MS = 20000;   // how long "starting" may last before giving up
const ERROR_SHOWN_MS = 30000;      // how long a failed start stays on the key
const NOSIM_SHOWN_MS = 120000;     // how long "MSFS not running - logger quit" stays on the key

const LINE = /^(\d{4})-(\d\d)-(\d\d) (\d\d):(\d\d):(\d\d),(\d{3})\s+(\w+)\s+(.*)$/;

function parseLine(line) {
  const m = LINE.exec(line);
  if (!m) return null;
  // asctime is the PC's local time.
  const time = new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6], +m[7]).getTime();
  return { time, level: m[8], message: m[9] };
}

/** What the latest logger session in the log says it is doing. */
function parseLog(text) {
  const lines = text.split(/\r?\n/);
  let start = 0;
  for (let i = lines.length - 1; i >= 0; i--) {
    if (lines[i].includes("Using SimConnect from") || lines[i].includes("INFO  Logger started.")) {
      start = i;
      break;
    }
  }
  const info = { state: "unknown", phase: null, rateHz: null, paused: false, sessionStart: null,
                 recordingStart: null, simName: null, lastError: null, savedFile: null, noSimAt: null };
  for (const line of lines.slice(start)) {
    const entry = parseLine(line);
    if (!entry) continue;
    const msg = entry.message;
    if (entry.level === "ERROR") info.lastError = msg;
    if (msg.startsWith("Logger started.")) {
      Object.assign(info, { state: "starting", sessionStart: entry.time, phase: null, rateHz: null,
                            paused: false, recordingStart: null, lastError: null, savedFile: null,
                            noSimAt: null });
    } else if (msg.startsWith("Using SimConnect from")) {
      info.state = "starting";
      info.sessionStart = info.sessionStart ?? entry.time;
    } else if (msg.startsWith("MSFS is not running")) {
      // The logger quits (or saves what it has) when MSFS isn't running.
      info.state = "nosim";
      info.noSimAt = entry.time;
    } else if (msg.startsWith("Waiting for a flight to start") || msg.startsWith("MSFS left the flight")) {
      info.state = "waiting_flight";
    } else if (msg.startsWith("A flight is running in MSFS")) {
      info.state = info.recordingStart ? "logging" : "connected";
    } else if (msg.startsWith("Waiting for Microsoft Flight Simulator")) {
      info.state = "waiting";
    } else if (msg.startsWith("Connected to ")) {
      info.state = "connected";
      info.simName = msg.slice("Connected to ".length);
    } else if (msg.startsWith("Logging....!")) {
      info.state = "logging";
      info.recordingStart = info.recordingStart ?? entry.time;
      // The logger starts in this phase and only logs changes, so until a
      // "Flight phase:" line appears this is the phase it is in.
      if (!info.phase) {
        info.phase = "Stationary preparation";
        info.rateHz = 2;
      }
    } else if (msg.startsWith("Flight phase: ") || msg.startsWith("Sampling mode: ")) {
      const m = /:\s(.*)\s\(([\d.]+) Hz\)$/.exec(msg);
      if (m) {
        info.phase = m[1];
        info.rateHz = Number(m[2]);
      }
      if (info.state === "connected") info.state = "logging";
    } else if (msg === "Sim paused.") {
      info.paused = true;
    } else if (msg === "Sim resumed.") {
      info.paused = false;
    } else if (msg.startsWith("Lost the connection")) {
      info.state = "reconnecting";
    } else if (msg.startsWith("Connection to the sim restored")) {
      info.state = "logging";
    } else if (msg.startsWith("Stop requested") || msg === "Stopping..." ||
               msg.startsWith("Saving the flight log") || msg.startsWith("The simulator has closed")) {
      info.state = "saving";
      info.noSimAt = null;
    } else if (msg.startsWith("Saved ")) {
      const m = /to (.*)$/.exec(msg);
      info.savedFile = m ? path.basename(m[1]) : null;
    } else if (msg === "Logger stopped." || msg.startsWith("No telemetry was recorded")) {
      if (info.state !== "nosim") info.state = "stopped";
    }
  }
  return info;
}

class LoggerMonitor {
  constructor(config) {
    this.config = config;
    this.child = null;
    this.startedAt = 0;
    this.stopRequestedAt = 0;
    this.error = null;
    this.errorAt = 0;
    this.logCache = { size: -1, mtimeMs: -1, info: parseLog("") };
  }

  /** True while the logger is running (it keeps control/logger.lock locked). */
  isRunning() {
    const { lockFile } = this.config;
    if (!lockFile) return false;
    let fd;
    try {
      fd = fs.openSync(lockFile, "r");
      fs.readSync(fd, Buffer.alloc(1), 0, 1, 0);
      return false;
    } catch (e) {
      return e.code === "EBUSY";
    } finally {
      if (fd !== undefined) fs.closeSync(fd);
    }
  }

  readLog() {
    const { logFile } = this.config;
    try {
      const st = fs.statSync(logFile);
      if (st.size === this.logCache.size && st.mtimeMs === this.logCache.mtimeMs) {
        return this.logCache.info;
      }
      const length = Math.min(st.size, LOG_TAIL_BYTES);
      const buffer = Buffer.alloc(length);
      const fd = fs.openSync(logFile, "r");
      try {
        fs.readSync(fd, buffer, 0, length, st.size - length);
      } finally {
        fs.closeSync(fd);
      }
      this.logCache = { size: st.size, mtimeMs: st.mtimeMs, info: parseLog(buffer.toString("utf8")) };
    } catch {
      // No log yet - keep the last known information.
    }
    return this.logCache.info;
  }

  /**
   * Current status: { state, phase, rateHz, recordingStart, simName, message, savedFile }
   * state: off | starting | waiting | waiting_flight | connected | logging | paused | reconnecting |
   *        saving | nosim | error | setup
   */
  status() {
    const cfg = this.config;
    if (!cfg.projectDir) return { state: "setup", message: "Logger script not found" };
    const now = Date.now();
    const log = this.readLog();
    const base = { phase: log.phase, rateHz: log.rateHz, recordingStart: log.recordingStart,
                   simName: log.simName, savedFile: log.savedFile, message: null };

    if (!this.isRunning()) {
      this.stopRequestedAt = 0;
      // Quit because MSFS isn't running: say so for a while (only for a quit after the last start).
      if (log.state === "nosim" && log.noSimAt && now - log.noSimAt < NOSIM_SHOWN_MS &&
          (!this.startedAt || log.noSimAt >= this.startedAt - 2000)) {
        this.startedAt = 0;
        return { ...base, state: "nosim", message: "MSFS is not running - the logger has quit" };
      }
      const justStarted = this.startedAt && now - this.startedAt < STARTING_GRACE_MS;
      if (justStarted && !this.error) return { ...base, state: "starting" };
      if (this.error && now - this.errorAt < ERROR_SHOWN_MS) {
        return { ...base, state: "error", message: this.error };
      }
      this.startedAt = 0;
      return { ...base, state: "off" };
    }
    this.startedAt = 0;
    if (this.stopRequestedAt || fs.existsSync(cfg.stopFile) || log.state === "saving") {
      return { ...base, state: "saving" };
    }
    switch (log.state) {
      case "waiting":
      case "waiting_flight":
      case "connected":
      case "reconnecting":
        return { ...base, state: log.state };
      case "logging":
        return { ...base, state: log.paused ? "paused" : "logging" };
      default:
        return { ...base, state: "starting" };
    }
  }

  /** Start the logger. Returns { ok, message }. */
  start() {
    const cfg = this.config;
    if (!cfg.projectDir || !fs.existsSync(cfg.script)) {
      return { ok: false, message: "scripts/msfs_telemetry_logger.py not found - set projectDir in config.json" };
    }
    if (this.isRunning()) return { ok: false, message: "The logger is already running" };
    this.error = null;

    try {
      if (cfg.showLoggerWindow) {
        // Start_Logger.cmd in its own console window, exactly as if double-clicked.
        const child = spawn("cmd.exe",
          ["/c", `start "MSFS Telemetry Logger" /D "${cfg.projectDir}" "${cfg.startCmd}"`],
          { detached: true, stdio: "ignore", windowsHide: true, windowsVerbatimArguments: true });
        child.unref();
      } else {
        if (!cfg.python) return { ok: false, message: "Python not found - set python in config.json" };
        // Hidden: no console window. The logger keeps running if Stream Deck closes.
        const child = spawn(cfg.python.cmd, [...cfg.python.args, cfg.script],
          { cwd: cfg.projectDir, detached: true, stdio: "ignore", windowsHide: true });
        child.on("error", (e) => this.fail(`Couldn't start Python (${e.code || e.message})`));
        child.on("exit", (code) => {
          if (code) this.fail(`Logger exited with code ${code}`);
          this.child = null;
          this.startedAt = 0;   // it has ended - stop showing "starting"
        });
        child.unref();
        this.child = child;
      }
    } catch (e) {
      return { ok: false, message: `Couldn't start the logger: ${e.message}` };
    }
    this.startedAt = Date.now();
    return { ok: true };
  }

  fail(message) {
    const detail = this.readLog().lastError;
    this.error = detail ? `${message}: ${detail}` : message;
    this.errorAt = Date.now();
    this.startedAt = 0;
  }

  /** Ask the logger to stop and save (same as Stop_Logger.cmd). Returns { ok, message }. */
  stop() {
    const cfg = this.config;
    if (!this.isRunning()) return { ok: false, message: "The logger isn't running" };
    try {
      fs.mkdirSync(path.dirname(cfg.stopFile), { recursive: true });
      fs.writeFileSync(cfg.stopFile, "stop\r\n");
    } catch (e) {
      return { ok: false, message: `Couldn't request a stop: ${e.message}` };
    }
    this.stopRequestedAt = Date.now();
    return { ok: true };
  }
}

module.exports = { LoggerMonitor, parseLog };
