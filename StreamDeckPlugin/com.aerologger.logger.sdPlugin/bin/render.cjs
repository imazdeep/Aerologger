"use strict";
/**
 * Key images, drawn as 144x144 SVG. Colours are written as rgb() so the SVG
 * contains no "#" and can go straight into a data URL.
 */

const FONT = "Arial, Helvetica, sans-serif";

// Top-view airliner, centred in the upper part of the key.
const PLANE = "M72 18 L75 24 L75.6 42 L102 55 L102 60 L75.6 52 L74.8 68 L86 75 L86 79 " +
              "L73.5 76 L72 80 L70.5 76 L58 79 L58 75 L69.2 68 L68.4 52 L42 60 L42 55 " +
              "L68.4 42 L69 24 Z";

// Short labels for the logger's flight phases.
const PHASE_SHORT = {
  "Stationary preparation": "STAND",
  "Ground movement": "TAXI",
  "Possible takeoff": "TAKEOFF",
  "Initial climb / low-altitude flight": "INIT CLIMB",
  "Climb": "CLIMB",
  "Cruise / sustained level flight": "CRUISE",
  "Descent": "DESCENT",
  "Lower descent": "DESCENT",
  "Approach candidate": "APPROACH",
  "Near-ground flight / landing": "LANDING",
  "Landing rollout": "ROLLOUT",
  "Slow arrival taxi": "TAXI IN",
  "Go-around": "GO-AROUND",
  "Go-around / holding": "GA HOLD",
  "Airborne (unclassified)": "AIRBORNE",
  "Paused": "PAUSED",
  "Slew": "SLEW",
};

const COLORS = {
  off:          { bg: "rgb(30,36,48)",  fg: "rgb(150,160,175)" },
  setup:        { bg: "rgb(60,40,10)",  fg: "rgb(255,190,60)" },
  starting:     { bg: "rgb(45,42,20)",  fg: "rgb(255,200,70)" },
  waiting:      { bg: "rgb(58,46,10)",  fg: "rgb(255,190,40)" },
  connected:    { bg: "rgb(12,40,60)",  fg: "rgb(110,190,255)" },
  logging:      { bg: "rgb(55,10,12)",  fg: "rgb(255,70,70)" },
  paused:       { bg: "rgb(42,47,58)",  fg: "rgb(200,210,225)" },
  reconnecting: { bg: "rgb(60,40,10)",  fg: "rgb(255,170,40)" },
  saving:       { bg: "rgb(12,42,60)",  fg: "rgb(120,200,255)" },
  error:        { bg: "rgb(74,12,12)",  fg: "rgb(255,120,120)" },
  confirm:      { bg: "rgb(150,18,18)", fg: "rgb(255,255,255)" },
  nosim:        { bg: "rgb(74,40,12)",  fg: "rgb(255,160,70)" },
  waiting_flight: { bg: "rgb(58,46,10)", fg: "rgb(255,190,40)" },
};

function esc(text) {
  return String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function text(y, size, color, value, weight = "bold") {
  return `<text x="72" y="${y}" font-family="${FONT}" font-size="${size}" font-weight="${weight}" ` +
         `fill="${color}" text-anchor="middle">${esc(value)}</text>`;
}

function svg(bg, body) {
  return `<svg xmlns="http://www.w3.org/2000/svg" width="144" height="144" viewBox="0 0 144 144">` +
         `<rect width="144" height="144" fill="${bg}"/>${body}</svg>`;
}

function dataUrl(markup) {
  return `data:image/svg+xml;charset=utf8,${markup}`;
}

function elapsed(since, now) {
  if (!since) return "";
  const total = Math.max(0, Math.floor((now - since) / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}

function phaseLabel(phase) {
  return phase ? (PHASE_SHORT[phase] || phase.toUpperCase().slice(0, 10)) : "";
}

function icon(state, c, blinkOn) {
  switch (state) {
    case "logging":
      return `<circle cx="72" cy="48" r="26" fill="none" stroke="${c.fg}" stroke-width="4"/>` +
             `<circle cx="72" cy="48" r="17" fill="${blinkOn ? c.fg : "rgb(110,20,22)"}"/>`;
    case "paused":
      return `<rect x="56" y="26" width="11" height="44" rx="2" fill="${c.fg}"/>` +
             `<rect x="77" y="26" width="11" height="44" rx="2" fill="${c.fg}"/>`;
    case "confirm":
      return `<rect x="50" y="26" width="44" height="44" rx="4" fill="${c.fg}"/>`;
    case "error":
    case "setup":
    case "nosim":
      return `<path d="M72 18 L104 74 L40 74 Z" fill="none" stroke="${c.fg}" stroke-width="5" stroke-linejoin="round"/>` +
             `<rect x="69" y="36" width="6" height="22" fill="${c.fg}"/><rect x="69" y="62" width="6" height="6" fill="${c.fg}"/>`;
    case "saving":
      return `<path d="${PLANE}" fill="${c.fg}"/>` +
             `<circle cx="104" cy="28" r="10" fill="none" stroke="${c.fg}" stroke-width="3" ` +
             `stroke-dasharray="${blinkOn ? "16 47" : "47 16"}"/>`;
    default:
      return `<path d="${PLANE}" fill="${c.fg}" opacity="${state === "off" ? 0.55 : 1}"/>`;
  }
}

/** The Start / Stop key. */
function renderToggle(status, { confirming, blinkOn, now }) {
  const state = confirming ? "confirm" : status.state;
  const c = COLORS[state] || COLORS.off;
  let line1, line2;
  switch (state) {
    case "off":          [line1, line2] = ["LOGGER OFF", "press to start"]; break;
    case "setup":        [line1, line2] = ["SETUP", "see config.json"]; break;
    case "starting":     [line1, line2] = ["STARTING", "please wait"]; break;
    case "waiting":      [line1, line2] = ["WAITING", "for MSFS"]; break;
    case "waiting_flight": [line1, line2] = ["WAITING", "for a flight"]; break;
    case "nosim":        [line1, line2] = ["NO MSFS", "logger quit"]; break;
    case "connected":    [line1, line2] = ["CONNECTED", "starting log"]; break;
    case "logging":      [line1, line2] = [`REC ${elapsed(status.recordingStart, now)}`, phaseLabel(status.phase)]; break;
    case "paused":       [line1, line2] = ["PAUSED", `REC ${elapsed(status.recordingStart, now)}`]; break;
    case "reconnecting": [line1, line2] = ["SIM LOST", "reconnecting"]; break;
    case "saving":       [line1, line2] = ["SAVING", "flight log"]; break;
    case "error":        [line1, line2] = ["ERROR", "see log"]; break;
    case "confirm":      [line1, line2] = ["PRESS AGAIN", "to stop"]; break;
    default:             [line1, line2] = [state.toUpperCase(), ""];
  }
  const size1 = line1.length > 9 ? 18 : 21;
  return dataUrl(svg(c.bg, icon(state, c, blinkOn) + text(106, size1, "rgb(255,255,255)", line1) +
                 text(130, 15, c.fg, line2)));
}

/** The status key: phase, sample rate and recording time at a glance. */
function renderStatus(status, { blinkOn, now }) {
  const c = COLORS[status.state] || COLORS.off;
  const bar = `<rect width="144" height="10" fill="${c.fg}"/>`;
  const running = ["logging", "paused", "reconnecting", "saving"].includes(status.state);
  if (!running) {
    const label = { off: "OFF", setup: "SETUP", starting: "STARTING", waiting: "WAITING",
                    waiting_flight: "WAITING", connected: "CONNECTED", error: "ERROR",
                    nosim: "NO MSFS" }[status.state] || status.state.toUpperCase();
    const sub = status.state === "off" && status.savedFile ? "last log saved"
              : status.state === "waiting" ? "for MSFS"
              : status.state === "waiting_flight" ? "for a flight"
              : status.state === "nosim" ? "start MSFS first" : "";
    return dataUrl(svg(c.bg, bar + text(52, 18, c.fg, "LOGGER") + text(84, 22, "rgb(255,255,255)", label) +
                   text(116, 14, c.fg, sub, "normal")));
  }
  const phase = status.state === "logging" ? phaseLabel(status.phase) || "LOGGING"
              : { paused: "PAUSED", reconnecting: "SIM LOST", saving: "SAVING" }[status.state];
  const rate = status.state === "logging" && status.rateHz ? `${status.rateHz} Hz` : "";
  const dot = status.state === "logging" && blinkOn ? `<circle cx="20" cy="30" r="7" fill="${c.fg}"/>` : "";
  const size = phase.length > 8 ? 19 : 24;
  return dataUrl(svg(c.bg, bar + dot + text(60, size, "rgb(255,255,255)", phase) + text(90, 18, c.fg, rate) +
                 text(124, 18, "rgb(220,220,220)", elapsed(status.recordingStart, now))));
}

module.exports = { renderToggle, renderStatus, PHASE_SHORT };
