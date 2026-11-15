/* dotbot-lake live view: a swarm of DotBots running LAKE / EDHOC (lakers) against the host Responder.
 *
 * Data: the responder (host/responder.py --publish, see host/events.py) publishes one JSON event per
 * step on dotbot-lake/<swarm>/events, the last finished handshake on .../last (retained), its own
 * status on .../responder (retained, LWT) and the robots it knows of on .../robots (retained). The
 * robots wait idle until asked: "Run handshake" publishes {"cmd": "handshake", "target": <dev>|"all"}
 * on .../cmd, and the responder sends the robot a trigger (rate-limited there). This page uses the
 * web login from data/viewer.json (written on the server, not in git): read dotbot-lake/#, write
 * dotbot-lake/+/cmd, nothing else.
 *
 * All text and settings live in APP below. The robot drawing is ported from PyDotBot console-web
 * BotGlyph.tsx (Inria, BSD-3-Clause), with the dotbot-v3 board record from PyDotBot dotbot/robots.py.
 */
"use strict";

const APP = {
  text: {
    title: "DotBot <b>LAKE</b> <small>EDHOC</small> live",
    subtitle: "The LAKE handshake (EDHOC, RFC 9528) in Rust with lakers on each robot, a lakers-python Responder on the server",
    server: "LAKE <small>EDHOC</small> Responder",
    serverSub: { live: "lakers-python · server", demo: "simulated" },
    broker: { on: "Broker connected", off: "Broker offline", wait: "Broker connecting" },
    responder: { on: "Responder online", off: "Responder offline", wait: "Responder unknown", demo: "Responder simulated" },
    demoBanner: "<b>DEMO</b> Replay of simulated data: 5 robots, no hardware. Switch to Live for the real swarm.",
    hintNoData: "No robot seen yet.",
    hintOffline: "The responder is offline, so no robot can finish a handshake.",
    hintButton: "Play the replay demo",
    empty: { live: "Waiting for a robot to join", demo: "Starting the demo swarm" },
    run: "Run handshake",
    runAll: "Run all",
    runWait: "Sent",
    runHint: "Robots wait idle until you press Run.",
    // shared turn lock (host/turnlock.py): with 2+ viewers, one action per turn
    lock: {
      you: "You are",
      viewers: (n) => `${n} viewer${n === 1 ? "" : "s"}`,
      free: "free mode, no lock",
      grab: "Grab the lock",
      queued: "In the queue",
      yourTurn: "Your turn!",
      oneAction: "one Run, Run all or drag",
      holds: (name, s) => `<b>${name}</b> has the lock, ${s} s`,
      nobody: "Lock is free",
      pos: (i, n) => `you are #${i} · ${n} waiting`,
      waiting: (n) => `${n} waiting`,
      rejected: "Not your turn: grab the lock first",
    },
    feedTitle: "Recent handshakes",
    feedNone: "Finished handshakes appear here.",
    stats: ["robots", "OK now", "success", "median"],
    state: { idle: "idle", running: "handshake", ok: "OK", fail: "FAIL", quiet: "quiet", waiting: "triggered" },
    legend: [
      ["blue", "blue: idle, waiting for Run"],
      ["purple", "purple: handshake running"],
      ["green", "green: OK, keys derived"],
      ["red", "red: failed"],
      ["off", "off: not joined"],
    ],
    bind: { ok: "kid = radio address", mismatch: "kid is not the radio address", off: "address check off", unknown: "unknown credential" },
    footer:
      'LAKE handshake (EDHOC, <a href="https://www.rfc-editor.org/rfc/rfc9528" target="_blank" rel="noopener">RFC 9528</a>) with ' +
      '<a href="https://github.com/lake-rs/lakers" target="_blank" rel="noopener">lakers</a> on ' +
      '<a href="https://pydotbot.readthedocs.io/" target="_blank" rel="noopener">DotBots</a> (Inria AIO), ' +
      "inside the swarmit TrustZone sandbox, over the Mari radio. Message sizes in bytes. " +
      "The key fingerprint is the first 4 bytes of SHA-256(OSCORE master secret || salt). " +
      "For this demo the responder also publishes the raw messages and the derived secrets (Sequence view): " +
      "every key here is public demo material, never a real one.",
    seqLink: "Open in the Sequence view: every byte of the LAKE handshake →",
    seq: {
      pickWait: "No robot yet.",
      robot: "Robot", robotSub: "U · LAKE Initiator",
      server: "Server", serverSub: "LAKE Responder",
      none: "No handshake seen for this robot yet. Press Run handshake and it draws here, byte by byte.",
      demo: "<b>DEMO</b> sample bytes: one recorded lakers-python handshake, replayed for every simulated robot. Not real traffic.",
      follow: "Follows this robot's latest LAKE handshake (EDHOC, RFC 9528), live.",
      resent: "resent",
      header: "frame",
      robotLog: "robot log",
      results: "Result",
      notPublished: "not published by the responder",
      secretsNote: "Published only because every key in this demo is public demo material.",
    },
    msgName: { 1: "message_1", 2: "message_2", 3: "message_3", 4: "message_4", 15: "error", 16: "trigger" },
    map: {
      simBanner: "<b>Positions simulated</b> (drag robots). Real positions come from Lighthouse.",
      charger: "Charging station",
      tray: "No position: drag onto the map",
      sim: "sim",
      lh2: "LH2",
      charging: "charging, billed to",
      refused: "refused",
      intrusion: "⚠ intrusion",
      billingTitle: "Charging sessions",
      billingNone: "No charging session yet. Drag a robot into the charging station.",
      allowed: "Allowed",
      nobody: "nobody",
      cols: ["robot", "billed to", "start", "duration"],
      open: "charging",
      why: { left: "carried out", status: "seen outside", superseded: "asked again" },
      noDrag: "Real LH2 position: not draggable",
    },
    errCode: { 1: "host rejected message_1", 2: "robot rejected message_2", 3: "host rejected message_3", 4: "robot rejected message_4" },
  },
  broker: {
    viewer: "data/viewer.json", // { path, username, password }, served from the server's data folder
    topics: ["dotbot-lake/+/events", "dotbot-lake/+/last", "dotbot-lake/+/last/+", "dotbot-lake/+/responder", "dotbot-lake/+/robots", "dotbot-lake/+/seq/+", "dotbot-lake/+/pos/+", "dotbot-lake/+/zones", "dotbot-lake/+/lock", "dotbot-lake/+/lockev"],
    keepaliveS: 5, // the broker publishes our will ({"cmd": "bye"}) about 5 to 8 s after an abrupt drop
    helloMs: 30000, // presence re-sent this often (the responder drops a silent viewer after 75 s)
    idleS: 20, // the responder passes the lock after this long without an action
    cmdGapMs: 2000, // per robot; the responder enforces its own limits too
    cmdAllGapMs: 5000,
    setposGapMs: 250, // while dragging: at most one setpos per robot this often (the responder allows 5/s)
    reconnectMs: 4000,
  },
  timing: {
    pulseMs: 620, // one message travelling between a robot and the server
    quietAfterMs: 20000, // a robot the responder no longer lists, silent this long: quiet, LED shown off
    hintAfterMs: 6000,
    historyMax: 40,
    feedMax: 8,
    seqStepMs: 420, // Sequence tab: live arrows appear at least this far apart, so m1 and m2 (2 ms apart) read in order
    seqNewMs: 900,
    triggerFreshMs: 10000, // a trigger this recent opens the next handshake's sequence
  },
  map: {
    lh2FreshMs: 5000, // a real (LH2) position this recent: the robot is not draggable, the real position wins
    dragPx: 6, // a tap that moves less than this opens the sheet instead of dragging
    maxArenaH: 560,
    echoMs: 1500, // after a drop, ignore sim positions this long unless they match the drop (late echoes)
  },
  layout: { pad: 16, gap: 14, serverY: 42, maxCellOne: 230, maxCell: 200, minCellNarrow: 96, narrowBelow: 560 },
  led: { off: "#161616", blue: "#3b82f6", purple: "#a855f7", green: "#22c55e", red: "#ef4444" },
  body: { idle: "var(--idle)", running: "var(--run)", ok: "var(--ok)", fail: "var(--err)" },
  msg: { up: "var(--msg-up)", down: "var(--msg-down)", resend: "var(--warn)", fail: "var(--err)", trigger: "#3b82f6" },
  demo: {
    robots: ["35DDE85B43ECA461", "8C2F19D04B7E3A12", "1B9E64C2A05FD873", "E4710A9C3D28B556", "5A03CF7E91B4D2E0"],
    // map scenario: start positions in mm (null: no position, in the tray); robots[1] is not on the allow list
    pos: [[350, 400], [350, 1100], [700, 1650], [800, 600], null],
    zones: {
      field: { x: 0, y: 0, w: 2000, h: 2000 },
      zones: [{ name: "charger", id: 1, rect: { x: 1100, y: 900, w: 800, h: 1000 }, margin_mm: 100, hysteresis_mm: 50 }],
    },
    periodMs: [5200, 6400], // pause between two simulated button presses for one robot
    m2LossRate: 0.12, // message_2 lost once: the robot resends message_1 after 3 s
    failRate: 0.04, // the host rejects message_3
    sizes: [37, 45, 28, 9],
    // DEMO sample bytes for the Sequence tab: one handshake recorded with host/test_offline.py (lakers-python
    // initiator with the identity of 35DDE85B43ECA461, host responder). Shown labelled as demo only.
    sample: {
      m1: "03025820f91e8f5c820f837d5e2ae641d1db7b630a0b5463f41faed59805830ccde06edf24",
      m2: "582bafc433f47e15798c7d803ba4524180e00fe2273675ad2d7bef85e447d573fcbdfac7519f5539904b61e2a3",
      m3: "581a6cffeed48a4fbaee8a68943ad8aa949b57153b250615f3535500",
      m4: "4834c7097d132c52d7",
      prk_out: "da2850854c14910879d1d00065128514c6d2c1d5f8c4e31f79e68defba901b20",
      oscore_secret: "8c2ee658d7b705cc29ca3de233db6289",
      oscore_salt: "cdacc55555f07826",
      key: "0712dbec",
    },
  },
};

/* ------------------------------------------------------------------ DotBot glyph
 * Ported from PyDotBot console-web BotGlyph.tsx (Inria, BSD-3-Clause), the "board" level: tyres under
 * the board, the board in the body colour with a dark outline, the white axle dot, and the sensor mark
 * in the LED colour on the photodiode (white rim inside a dark one). Geometry: dotbot-v3, bd1.3a, from
 * PyDotBot dotbot/robots.py, in mm relative to the photodiode D17 at (75, 71), nose up (board frame).
 * Added here: a soft glow around the LED when it is lit. */
const DOTBOT_V3 = (() => {
  const P = (x, y) => [x - 75, y - 71];
  const outline = [
    P(118, 60.5), P(122, 60.5), P(122, 98.5), P(103.5, 98.5), P(103.5, 147.5), P(46.5, 147.5),
    P(46.5, 98.5), P(28, 98.5), P(28, 60.5), P(32, 60.5), P(33, 59.5), P(33, 52.5), P(117, 52.5), P(117, 59.5),
  ];
  const axle = P(75, 124.5);
  const rect = (cx, cy, w, l) => [[cx - w / 2, cy - l / 2], [cx + w / 2, cy - l / 2], [cx + w / 2, cy + l / 2], [cx - w / 2, cy + l / 2]];
  const track = 78, wheelD = 43, tyreW = 17.5;
  const wheels = [rect(axle[0] - track / 2, axle[1], tyreW, wheelD), rect(axle[0] + track / 2, axle[1], tyreW, wheelD)];
  return { outline, wheels, axle, spanMm: 95, view: [-56, -27, 112, 112] };
})();
const WHITE = "rgba(255,255,255,.95)";
const DARK = "rgba(0,0,0,.7)";
const SVGNS = "http://www.w3.org/2000/svg";

function el(tag, attrs, parent) {
  const n = document.createElementNS(SVGNS, tag);
  for (const k in attrs) n.setAttribute(k, attrs[k]);
  if (parent) parent.appendChild(n);
  return n;
}
const pts = (poly) => poly.map((p) => p.join(",")).join(" ");
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));

/** One DotBot as an SVG `sizePx` across; returns { svg, set(bodyColor, ledColor, lit) }. */
function botGlyph(sizePx, uid) {
  const g = DOTBOT_V3;
  const k = sizePx / g.view[2]; // px per mm
  const footprintPx = g.spanMm * k;
  const mm = (px) => px / k;
  const stroke = mm(Math.max(0.6, footprintPx / 40));
  const svg = el("svg", { viewBox: g.view.join(" "), width: sizePx, height: sizePx, role: "img" });
  const defs = el("defs", {}, svg);
  const grad = el("radialGradient", { id: `glow-${uid}` }, defs);
  const s0 = el("stop", { offset: "0%", "stop-opacity": "0.85" }, grad);
  const s1 = el("stop", { offset: "100%", "stop-opacity": "0" }, grad);
  for (const w of g.wheels) el("polygon", { points: pts(w), fill: "var(--tyre)", stroke: "rgba(0,0,0,.45)", "stroke-width": stroke }, svg);
  const board = el("polygon", { points: pts(g.outline), stroke: "rgba(0,0,0,.45)", "stroke-width": stroke, "stroke-linejoin": "round" }, svg);
  el("circle", { cx: g.axle[0], cy: g.axle[1], r: mm(clamp(footprintPx * 0.03, 1.5, 3.5)), fill: WHITE, stroke: DARK, "stroke-width": stroke }, svg);
  const r = mm(clamp(footprintPx * 0.085, 2.6, 12));
  const glow = el("circle", { r: r * 3.4, fill: `url(#glow-${uid})` }, svg);
  const rim = Math.max(mm(0.6), r / 3);
  const halo = Math.max(mm(0.5), rim * 0.8);
  el("circle", { r: r + rim / 2 + halo, fill: DARK }, svg);
  const led = el("circle", { r, stroke: WHITE, "stroke-width": rim }, svg);
  return {
    svg,
    set(bodyColor, ledColor, lit, blink) {
      board.setAttribute("fill", bodyColor);
      led.setAttribute("fill", ledColor);
      s0.setAttribute("stop-color", ledColor);
      s1.setAttribute("stop-color", ledColor);
      glow.style.display = lit ? "" : "none";
      led.classList.toggle("led-blink", !!blink);
    },
  };
}

/* ------------------------------------------------------------------ state */
const S = {
  mode: "live",
  layout: "grid",
  broker: "wait",
  responder: {}, // swarm -> bool
  robots: new Map(), // dev -> robot
  order: [],
  selected: null,
  startedAt: Date.now(),
  client: null,
  demoTimers: [],
  demoRun: new Map(), // dev -> run one simulated handshake now
  swarms: new Set(), // swarms seen on the broker (lower case)
  cmdAt: new Map(), // dev or "all" -> last Run press (ms)
  pulses: [],
  geom: null,
  view: "swarm", // "swarm" | "sequence" (URL hash: #swarm, #sequence-<dev>)
  seqDev: null, // the robot the Sequence view shows
  sheetKey: null,
  zones: null, // retained .../zones: { field, zones, open, closed, intruding, refused } (demo: local)
  setpos: new Map(), // dev -> { last, timer, pending } (throttle while dragging)
  demoZone: new Map(), // demo only: dev -> "free" | "requesting" | "in"
  demoZoneRun: new Map(), // demo only: dev -> run a zone request
  demoSession: new Map(),
  cid: Math.random().toString(36).slice(2, 12) + Math.random().toString(36).slice(2, 6), // this page, for the turn lock
  name: `${["Otter", "Heron", "Lynx", "Gecko", "Puffin", "Tapir", "Koala", "Marten", "Ibis", "Capybara", "Toucan", "Bison"][Math.floor(Math.random() * 12)]} ${10 + Math.floor(Math.random() * 90)}`,
  lockSwarm: null, // the swarm our will message and presence go to
  lock: null, // retained .../lock: { viewers, holder: {cid, name, expires}, queue: [{cid, name}] }
  lockAt: 0, // local time the holder last changed (fallback for a skewed clock)
  lockKey: "",
  lockUsed: "", // holder key whose one action this page already spent
  rejectedAt: 0,
};

function robot(dev) {
  let r = S.robots.get(dev);
  if (!r) {
    r = { dev, hs: [], lastT: 0, pos: null, queue: Promise.resolve(), fresh: true, present: null, swarm: null, ident: {}, triggered: 0, trig: null, showAt: 0, zoneLeftT: 0, dragging: false, dropAt: 0, dropPos: null };
    S.robots.set(dev, r);
    S.order.push(dev);
    layout();
  }
  return r;
}

function findHs(r, s, create, t) {
  for (let i = r.hs.length - 1; i >= Math.max(0, r.hs.length - 4); i--) if (r.hs[i].s === s) return r.hs[i];
  if (!create) return null;
  const hs = { s, t0: t, t1: null, status: "running", sizes: [null, null, null, null], hostDup: 0, robotResends: 0, steps: [], stepKeys: new Set(), derived: null };
  r.hs.push(hs);
  if (r.hs.length > APP.timing.historyMax) r.hs.shift();
  return hs;
}

const duration = (hs) => (hs.robotMs != null ? hs.robotMs : hs.hostMs);
const resends = (hs) => Math.max(hs.hostDup || 0, hs.robotResends || 0);

/* One entry of the Sequence tab: an arrow (dir up = robot to server, down = server to robot, with the frame
 * in hex) or a note on a lifeline (a robot log line). Steps are keyed so a retained .../seq/<dev> replay
 * does not add them twice. Live steps get a showAt at least seqStepMs after the previous one. */
function addStep(r, hs, ev, seed, step) {
  const key = `${ev.ev}|${ev.t}|${ev.msg || ""}|${ev.n || ""}|${step.part || ""}`;
  if (hs.stepKeys.has(key)) return;
  if (r.trig && !r.trig.used && step.t >= r.trig.t && step.t - r.trig.t < APP.timing.triggerFreshMs && !hs.steps.some((x) => x.label === "trigger")) {
    r.trig.used = true;
    hs.steps.push({ ...r.trig.step, showAt: seed ? 0 : r.trig.step.showAt });
  }
  hs.stepKeys.add(key);
  hs.steps.push({ ...step, showAt: seed ? 0 : nextShow(r) });
  // Retained topics arrive in any order (last/<dev> before seq/<dev>): keep seeded steps in time order,
  // and let the Sequence view redraw (hs.rev is part of its panel key).
  if (seed) { hs.steps.sort((a, b) => a.t - b.t); hs.rev = (hs.rev || 0) + 1; }
}
function nextShow(r) {
  const now = Date.now();
  r.showAt = Math.max(now, r.showAt + APP.timing.seqStepMs);
  return r.showAt;
}
const isHex = (h) => typeof h === "string" && /^([0-9a-f]{2})*$/i.test(h);

function handle(ev, seed, swarm) {
  if (!ev || typeof ev.dev !== "string" || !/^[0-9A-F]{16}$/i.test(ev.dev)) return;
  const now = Date.now();
  const t = typeof ev.t === "number" ? ev.t : now;
  const r = robot(ev.dev.toUpperCase());
  if (swarm) r.swarm = swarm;
  if (typeof ev.kid === "string") r.ident.kid = ev.kid;
  if (typeof ev.pk === "string") r.ident.pk = ev.pk;
  if (typeof ev.bind === "string") r.ident.bind = ev.bind;
  if (typeof ev.derive_ms === "number") r.ident.derive_ms = ev.derive_ms;
  if (ev.ev === "trigger") {
    if (isHex(ev.frame)) r.trig = { t, used: false, step: { t, dir: "down", frame: ev.frame, label: "trigger", showAt: seed ? 0 : nextShow(r) } };
    r.lastT = Math.max(r.lastT, now);
    if (!seed) { r.triggered = now; pulse(r, "down", "run", "trigger"); }
    return render();
  }
  if (ev.ev === "pos" || ev.ev === "robot_pos") {
    if (typeof ev.x === "number" && typeof ev.y === "number") setPos(r, ev, t);
    return;
  }
  if (["zone_request", "session_open", "refused", "session_close", "intrusion", "zone_left"].includes(ev.ev)) {
    zoneEvent(r, ev, t);
    return render();
  }
  r.lastT = Math.max(r.lastT, seed ? t : now);
  const s = ev.s;
  const kind = ev.ev;
  if (typeof kind !== "string" || typeof ev.s !== "string") return;
  const startKinds = ["m1", "robot_resend", "robot_trigger"];
  const hs = findHs(r, s, startKinds.includes(kind) || kind.startsWith("robot_") || kind === "ok" || kind === "fail" || kind === "m2", t);
  if (!hs) return render();
  const wasFinal = hs.status !== "running";
  if (kind === "m1" || kind === "robot_trigger") r.triggered = 0;
  const arrow = (extra) => isHex(ev.frame) && addStep(r, hs, ev, seed, { t, dir: ev.dir === "down" ? "down" : "up", frame: ev.frame, ...extra });
  switch (kind) {
    case "m1": case "m2": case "m3": case "m4": arrow({}); break;
    case "resend":
      if (isHex(ev.frame)) addStep(r, hs, ev, seed, { t, dir: "up", frame: ev.frame, resend: ev.n, part: "a" });
      if (isHex(ev.reply)) addStep(r, hs, ev, seed, { t, dir: "down", frame: ev.reply, resend: ev.n, part: "b" });
      break;
    case "fail": arrow({}); break;
    case "robot_resend": addStep(r, hs, ev, seed, { t, note: `no m${ev.msg + 1}, resend m${ev.msg} (${ev.n}/${ev.of})`, warn: true }); break;
    case "robot_trigger": addStep(r, hs, ev, seed, { t, note: `trigger ${ev.nonce}, session ${ev.s}, run ${ev.run}` }); break;
    case "robot_ok": addStep(r, hs, ev, seed, { t, note: `OK ${ev.t_ms} ms, cpu ${ev.cpu_ms} ms, tx ${ev.tx}, key ${ev.key}` }); break;
    case "robot_fail": addStep(r, hs, ev, seed, { t, note: `FAIL ${ev.reason || ""}`, warn: true }); break;
  }
  if (kind === "ok" && isHex(ev.prk_out)) hs.derived = { prk_out: ev.prk_out, oscore_secret: ev.oscore_secret, oscore_salt: ev.oscore_salt };
  switch (kind) {
    case "m1": hs.sizes[0] = ev.size; if (!seed) pulse(r, "up", `m1 · ${ev.size} B`); break;
    case "m2": hs.sizes[1] = ev.size; if (!seed) pulse(r, "down", `m2 · ${ev.size} B`); break;
    case "m3": hs.sizes[2] = ev.size; if (!seed) pulse(r, "up", `m3 · ${ev.size} B`); break;
    case "m4": hs.sizes[3] = ev.size; if (!seed) pulse(r, "down", `m4 · ${ev.size} B`); break;
    case "resend":
      hs.hostDup = Math.max(hs.hostDup, (ev.n || 2) - 1);
      if (!seed) { pulse(r, "up", `m${ev.msg} again`, "resend"); pulse(r, "down", `m${ev.msg + 1} again`, "resend"); }
      break;
    case "robot_resend":
      hs.robotResends = Math.max(hs.robotResends, (ev.n || 2) - 1);
      break;
    case "ok":
      Object.assign(hs, { status: "ok", t1: t, hostMs: ev.ms, hostCpu: ev.host_cpu_ms, key: ev.key });
      if (Array.isArray(ev.sizes)) hs.sizes = ev.sizes.slice(0, 4);
      if (typeof ev.resent_m1 === "number") hs.hostDup = Math.max(hs.hostDup, ev.resent_m1);
      break;
    case "robot_ok":
      Object.assign(hs, { status: "ok", t1: hs.t1 || t, robotMs: ev.t_ms, robotCpu: ev.cpu_ms, tx: ev.tx, keyRobot: ev.key, run: ev.run });
      if (Array.isArray(ev.sizes)) hs.sizes = ev.sizes.slice(0, 4);
      break;
    case "fail":
    case "robot_fail":
      if (hs.status !== "ok") Object.assign(hs, { status: "fail", t1: t, reason: hs.reason || ev.reason });
      if (ev.run) hs.run = ev.run;
      if (!seed) pulse(r, "up", "error", "fail");
      break;
  }
  if (!seed && !wasFinal && hs.status !== "running") burst(r, hs.status);
  render();
}

/* ------------------------------------------------------------------ derived */
function robotState(r, now) {
  const last = r.hs[r.hs.length - 1];
  // present: listed by the responder (joined, or heard recently). The robot holds its LED: blue until the
  // first result, then green or red until the next Run.
  const quiet = r.present === false || (r.present == null && now - r.lastT > APP.timing.quietAfterMs);
  const waiting = r.triggered && now - r.triggered < 4000;
  if (!last) return { state: waiting ? "waiting" : "idle", led: quiet ? "off" : "blue", quiet };
  if (quiet) return { state: last.status === "running" ? "idle" : last.status, led: "off", quiet: true };
  if (last.status === "running" && now - r.lastT > APP.timing.quietAfterMs) return { state: "idle", led: "blue", quiet: false };
  // carried out of the charging zone: the robot turned blue again until its next handshake
  if (last.status !== "running" && r.zoneLeftT && r.zoneLeftT >= (last.t1 || last.t0)) return { state: waiting ? "waiting" : "idle", led: "blue", quiet: false };
  const led = { running: "purple", ok: "green", fail: "red" }[last.status];
  return { state: waiting && last.status !== "running" ? "waiting" : last.status, led, quiet: false };
}

function stats(now) {
  const done = [];
  let okNow = 0;
  for (const r of S.robots.values()) {
    for (const hs of r.hs) if (hs.status !== "running") done.push(hs);
    const st = robotState(r, now);
    if (st.state === "ok" && !st.quiet) okNow++;
  }
  const ok = done.filter((h) => h.status === "ok");
  const times = ok.map(duration).filter((v) => typeof v === "number").sort((a, b) => a - b);
  const median = times.length ? (times.length % 2 ? times[(times.length - 1) / 2] : (times[times.length / 2 - 1] + times[times.length / 2]) / 2) : null;
  return {
    seen: S.robots.size,
    okNow,
    rate: done.length ? Math.round((100 * ok.length) / done.length) : null,
    median,
    n: done.length,
  };
}

const fmtMs = (v) => (v == null ? "–" : v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${Math.round(v)} ms`);
const shortId = (dev) => dev.slice(-4);
function ago(t, now) {
  const s = Math.max(0, Math.round((now - t) / 1000));
  if (s < 60) return `${s} s ago`;
  const m = Math.round(s / 60);
  return m < 60 ? `${m} min ago` : `${Math.round(m / 60)} h ago`;
}
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

/* ------------------------------------------------------------------ layout
 * Each robot gets a centre (x, y) and a glyph size in stage pixels. "grid" is the fallback; "map" places
 * robots by their LH2 position (r.pos, metres) and is enabled once any robot reports one. */
function gridLayout(devs, W) {
  const L = APP.layout;
  const n = devs.length;
  const narrow = W < L.narrowBelow;
  let cols;
  if (n <= 1) cols = 1;
  else if (narrow) cols = n === 2 ? 2 : n === 4 ? 2 : Math.min(n, Math.max(3, Math.floor((W - 2 * L.pad) / (L.minCellNarrow + L.gap))));
  else cols = Math.min(n, Math.max(1, Math.floor((W - 2 * L.pad + L.gap) / (150 + L.gap))));
  const maxCell = n <= 1 ? L.maxCellOne : L.maxCell;
  const cell = Math.min(maxCell, (W - 2 * L.pad - (cols - 1) * L.gap) / cols);
  const size = Math.round(cell * (n <= 2 ? 0.86 : 0.9));
  const rowH = size + 50;
  const top = L.serverY + (n <= 2 ? 120 : 96);
  const pos = {};
  const rows = Math.ceil(n / cols);
  devs.forEach((dev, i) => {
    const row = Math.floor(i / cols);
    const inRow = row === rows - 1 ? n - row * cols : cols;
    const col = i - row * cols;
    const rowW = inRow * cell + (inRow - 1) * L.gap;
    const x0 = (W - rowW) / 2;
    pos[dev] = { x: x0 + col * (cell + L.gap) + cell / 2, y: top + row * rowH + size / 2, size };
  });
  const H = n ? top + rows * rowH + 6 : 300;
  return { pos, H, server: { x: W / 2, y: L.serverY } };
}

/* Map: the arena to scale from the charging zones' field (retained .../zones, mm, x right, y down), each
 * robot at its position (r.pos, mm). Robots without one wait in a "no position" tray under the arena. */
function mapField() {
  if (S.zones && S.zones.field) return S.zones.field;
  const ps = [...S.robots.values()].filter((r) => r.pos).map((r) => r.pos);
  if (!ps.length) return { x: 0, y: 0, w: 2000, h: 2000 };
  const x0 = Math.min(...ps.map((p) => p.x)) - 300, y0 = Math.min(...ps.map((p) => p.y)) - 300;
  return { x: x0, y: y0, w: Math.max(600, Math.max(...ps.map((p) => p.x)) + 300 - x0), h: Math.max(600, Math.max(...ps.map((p) => p.y)) + 300 - y0) };
}

function mapLayout(devs, W) {
  const L = APP.layout;
  const f = mapField();
  const size = Math.round(clamp(W / 8, 46, 84));
  const maxW = W - 2 * L.pad;
  const k = Math.min(maxW / f.w, Math.min(APP.map.maxArenaH, maxW) / f.h); // px per mm
  const aw = f.w * k, ah = f.h * k;
  const ox = (W - aw) / 2, oy = L.serverY + 46;
  const trayDevs = devs.filter((d) => !S.robots.get(d).pos);
  const step = size * 1.5;
  const perRow = Math.max(1, Math.floor(maxW / step));
  const trayY = oy + ah + 30;
  const pos = {};
  let ti = 0;
  devs.forEach((d) => {
    const p = S.robots.get(d).pos;
    if (p) pos[d] = { x: ox + (clamp(p.x, f.x, f.x + f.w) - f.x) * k, y: oy + (clamp(p.y, f.y, f.y + f.h) - f.y) * k, size };
    else {
      const i = ti++, row = Math.floor(i / perRow), col = i % perRow;
      pos[d] = { x: L.pad + step / 2 + col * step, y: trayY + size / 2 + 6 + row * (size + 54), size, tray: true };
    }
  });
  const trayRows = Math.ceil(trayDevs.length / perRow);
  const H = trayRows ? trayY + 6 + trayRows * (size + 54) + 10 : oy + ah + 56;
  return { pos, H, server: { x: W / 2, y: L.serverY }, map: { ox, oy, k, aw, ah, f, trayY, trayRows, trayH: trayRows * (size + 54) + 2, size } };
}

const growRect = (r, d) => ({ x: r.x - d, y: r.y - d, w: r.w + 2 * d, h: r.h + 2 * d });
const inRect = (r, x, y) => x >= r.x && x < r.x + r.w && y >= r.y && y < r.y + r.h;

function drawArena(m) {
  const svg = $("arena");
  if (!m) { svg.style.display = "none"; return; }
  svg.style.display = "";
  svg.innerHTML = "";
  const T = APP.text.map;
  const f = m.f;
  const X = (x) => m.ox + (x - f.x) * m.k, Y = (y) => m.oy + (y - f.y) * m.k;
  el("rect", { class: "field", x: m.ox, y: m.oy, width: m.aw, height: m.ah, rx: 8 }, svg);
  for (let v = Math.ceil(f.x / 500) * 500; v < f.x + f.w; v += 500) if (v > f.x) el("line", { class: "fgrid", x1: X(v), y1: m.oy, x2: X(v), y2: m.oy + m.ah }, svg);
  for (let v = Math.ceil(f.y / 500) * 500; v < f.y + f.h; v += 500) if (v > f.y) el("line", { class: "fgrid", x1: m.ox, y1: Y(v), x2: m.ox + m.aw, y2: Y(v) }, svg);
  for (const z of (S.zones && S.zones.zones) || []) {
    const r = z.rect, g = growRect(r, z.margin_mm || 0);
    el("rect", { class: "zmargin", x: X(g.x), y: Y(g.y), width: g.w * m.k, height: g.h * m.k, rx: 6 }, svg);
    el("rect", { class: "zone", x: X(r.x), y: Y(r.y), width: r.w * m.k, height: r.h * m.k, rx: 4 }, svg);
    const lx = X(r.x) + 7, ly = Y(r.y + r.h) - 21; // bottom left: robots dropped in the zone cover its top
    const icon = el("g", { class: "zicon", transform: `translate(${lx},${ly})` }, svg);
    el("path", { d: "M7.5 0 L1 8.5 H5.5 L4 14 L10.5 5.5 H6 Z" }, icon);
    const t = el("text", { class: "zlabel", x: lx + 15, y: ly + 11 }, svg);
    t.textContent = T.charger;
  }
  const scale = el("text", { class: "fscale", x: m.ox + m.aw - 6, y: m.oy + m.ah - 6, "text-anchor": "end" }, svg);
  scale.textContent = `${+(f.w / 1000).toFixed(1)} × ${+(f.h / 1000).toFixed(1)} m`;
  if (m.trayRows) {
    el("rect", { class: "tray", x: m.ox, y: m.trayY - 6, width: m.aw, height: m.trayH + 12, rx: 8 }, svg);
    const t = el("text", { class: "fscale", x: m.ox + 8, y: m.trayY + 8 }, svg);
    t.textContent = T.tray;
  }
}

let layoutQueued = false;
function layoutSoon() {
  if (layoutQueued) return;
  layoutQueued = true;
  requestAnimationFrame(() => { layoutQueued = false; layout(); });
}

/* A position event (pos from the host, robot_pos from the robot's log): src "sim" (dragged on a page) or
 * "lh2" (the robot's Lighthouse fix). Late echoes of a drag must not pull the robot back. */
function setPos(r, ev, t) {
  const src = ev.pos_src === "lh2" ? "lh2" : "sim";
  if (r.dragging && src === "sim") return;
  const now = Date.now();
  if (src === "sim" && r.dropPos && now - r.dropAt < APP.map.echoMs && (Math.abs(ev.x - r.dropPos.x) > 5 || Math.abs(ev.y - r.dropPos.y) > 5)) return;
  r.pos = { x: Math.round(ev.x), y: Math.round(ev.y), src, t };
  layoutSoon();
}

/* Charger events update the zones state at once; the retained .../zones that follows replaces it. */
function zoneEvent(r, ev, t) {
  if (ev.ev === "zone_left") r.zoneLeftT = t;
  const Z = S.zones;
  if (!Z) return;
  const dev = r.dev;
  const drop = (k) => { Z[k] = Z[k].filter((x) => x.dev !== dev); };
  switch (ev.ev) {
    case "session_open":
      drop("open"); drop("refused"); drop("intruding");
      Z.open.push({ dev, kid: ev.kid || dev, zone: ev.zone, s: ev.s, start_ms: t });
      break;
    case "refused":
      drop("refused");
      Z.refused.push({ dev, zone: ev.zone, t });
      break;
    case "session_close": {
      const o = Z.open.find((x) => x.dev === dev);
      drop("open");
      if (!Z.closed.some((c) => c.dev === dev && c.s === ev.s && Math.abs((c.end_ms || 0) - t) < 10000)) {
        Z.closed.push({ dev, kid: ev.kid || (o && o.kid) || dev, zone: ev.zone, s: ev.s, start_ms: o ? o.start_ms : t - (ev.dur_s || 0) * 1000, end_ms: t, dur_s: ev.dur_s, why: ev.why });
        Z.closed = Z.closed.slice(-20);
      }
      break;
    }
    case "intrusion":
      if (!Z.intruding.some((x) => x.dev === dev)) Z.intruding.push({ dev, zone: ev.zone });
      break;
    case "zone_left":
      drop("refused"); drop("intruding");
      break;
  }
}

const listOf = (v) => (Array.isArray(v) ? v.filter((x) => x && typeof x.dev === "string") : []);
function handleZones(swarm, msg) {
  if (!msg || !msg.field || !Array.isArray(msg.zones)) return;
  const n = (v) => (typeof v === "number" && isFinite(v) ? v : 0);
  const f = msg.field;
  S.zones = {
    swarm,
    field: { x: n(f.x), y: n(f.y), w: Math.max(1, n(f.w)), h: Math.max(1, n(f.h)) },
    zones: msg.zones.filter((z) => z && z.rect).map((z) => ({ ...z, rect: { x: n(z.rect.x), y: n(z.rect.y), w: n(z.rect.w), h: n(z.rect.h) }, allow: Array.isArray(z.allow) ? z.allow.map(String) : [] })),
    open: listOf(msg.open).map((o) => ({ ...o, dev: o.dev.toUpperCase() })),
    closed: listOf(msg.closed).slice(-20),
    intruding: listOf(msg.intruding).map((o) => ({ ...o, dev: o.dev.toUpperCase() })),
    refused: listOf(msg.refused).map((o) => ({ ...o, dev: o.dev.toUpperCase() })),
  };
  // zone_left events are not retained: a page opened later learns from here that a robot is out (LED blue)
  for (const o of listOf(msg.left)) {
    if (typeof o.t !== "number" || !/^[0-9A-F]{16}$/i.test(o.dev)) continue;
    const r = robot(o.dev.toUpperCase());
    r.zoneLeftT = Math.max(r.zoneLeftT || 0, o.t);
  }
  layoutSoon();
}

/* What the charger says about one robot: { cls, html } or null. */
function zoneBadge(dev, now) {
  const Z = S.zones;
  if (!Z) return null;
  const T = APP.text.map;
  const o = Z.open.find((x) => x.dev === dev);
  if (o) return { cls: "ok", html: `<b>⚡ ${T.charging} ${esc(shortId(String(o.kid)))}</b><span>${fmtDur((now - o.start_ms) / 1000)}</span>` };
  if (Z.intruding.some((x) => x.dev === dev)) return { cls: "warn", html: `<b>${T.intrusion}</b>` };
  if (Z.refused.some((x) => x.dev === dev)) return { cls: "fail", html: `<b>${T.refused}</b>` };
  return null;
}
function fmtDur(sec) {
  const v = Math.max(0, Math.round(sec || 0));
  return v < 60 ? `${v} s` : `${Math.floor(v / 60)}:${String(v % 60).padStart(2, "0")}`;
}

function renderBilling(now) {
  const box = $("billing");
  const Z = S.zones;
  box.hidden = !Z;
  if (!Z) return;
  const T = APP.text.map;
  const allow = [...new Set(Z.zones.flatMap((z) => z.allow || []))].map((k) => shortId(k.toUpperCase())).join(", ") || T.nobody;
  const hms = (ms) => new Date(ms).toLocaleTimeString("en-GB", { hour12: false });
  const row = (cls, c, durHtml) => `<tr class="${cls}"><td>${esc(shortId(c.dev))}</td><td>${esc(shortId(String(c.kid || c.dev).toUpperCase()))}</td><td>${typeof c.start_ms === "number" ? hms(c.start_ms) : "–"}</td><td>${durHtml}</td></tr>`;
  const rows = [
    ...Z.open.map((o) => row("open", o, `<b class="ok">${T.open}</b> ${fmtDur((now - o.start_ms) / 1000)}`)),
    ...Z.closed.slice().reverse().map((c) => row("", c, `${fmtDur(c.dur_s)}${c.why ? ` <span class="muted">· ${esc(T.why[c.why] || c.why)}</span>` : ""}`)),
  ];
  setHtml(box, `
    <h2>${T.billingTitle}</h2>
    <p class="allow muted">${T.allowed}: <span class="mono">${esc(allow)}</span></p>
    ${rows.length ? `<table class="bill"><thead><tr>${T.cols.map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table>` : `<p class="none muted">${T.billingNone}</p>`}`);
}

/* ------------------------------------------------------------------ drag (map layout)
 * A robot is moved with pointer events (mouse and touch). While dragging, setpos goes out at most every
 * setposGapMs per robot, and the drop position always goes out last. A robot with a fresh LH2 position is
 * not draggable: the real position wins. */
function draggable(r, now) {
  return canAct() && !(r.pos && r.pos.src === "lh2" && now - r.pos.t < APP.map.lh2FreshMs);
}

function dragStart(e, dev) {
  const g = S.geom;
  if (S.view !== "swarm" || !g || !g.map || e.button > 0) return;
  const r = S.robots.get(dev), n = nodes.get(dev);
  if (!r || !n || !draggable(r, Date.now())) return;
  const d = { x0: e.clientX, y0: e.clientY, moved: false, id: e.pointerId };
  try { n.el.setPointerCapture(e.pointerId); } catch (err) { /* synthetic pointer */ }
  const move = (ev) => {
    if (ev.pointerId !== d.id) return;
    if (!d.moved && Math.hypot(ev.clientX - d.x0, ev.clientY - d.y0) < APP.map.dragPx) return;
    const m = S.geom && S.geom.map;
    if (!m) return;
    if (!d.moved) { d.moved = true; r.dragging = true; n.el.classList.add("dragging"); }
    ev.preventDefault();
    const box = $("stage").getBoundingClientRect(), f = m.f;
    const x = Math.round(clamp(f.x + (ev.clientX - box.left - m.ox) / m.k, f.x, f.x + f.w));
    const y = Math.round(clamp(f.y + (ev.clientY - box.top - m.oy) / m.k, f.y, f.y + f.h));
    r.pos = { x, y, src: "sim", t: Date.now() };
    const px = m.ox + (x - f.x) * m.k, py = m.oy + (y - f.y) * m.k;
    n.el.style.left = `${px - n.size / 2}px`;
    n.el.style.top = `${py - n.size / 2}px`;
    S.geom.pos[dev] = { x: px, y: py, size: n.size };
    drawLinks();
    sendSetpos(r, x, y);
  };
  const up = (ev) => {
    if (ev.pointerId !== d.id) return;
    n.el.removeEventListener("pointermove", move);
    n.el.removeEventListener("pointerup", up);
    n.el.removeEventListener("pointercancel", up);
    if (!d.moved) return;
    r.dragging = false;
    n.el.classList.remove("dragging");
    r.dropAt = Date.now();
    r.dropPos = { x: r.pos.x, y: r.pos.y };
    n.el._dragged = Date.now(); // the click that follows is not a tap
    sendSetpos(r, r.pos.x, r.pos.y, true); // the drop: in lock mode, this is the turn's one action
    layout();
  };
  n.el.addEventListener("pointermove", move);
  n.el.addEventListener("pointerup", up);
  n.el.addEventListener("pointercancel", up);
}

function sendSetpos(r, x, y, final) {
  let st = S.setpos.get(r.dev);
  if (!st) { st = { last: 0, timer: null, pending: null }; S.setpos.set(r.dev, st); }
  st.pending = { x, y, final: !!final };
  const flush = () => {
    st.timer = null;
    if (!st.pending) return;
    const p = st.pending;
    st.pending = null;
    st.last = Date.now();
    if (S.mode === "demo") demoSetpos(r.dev, p.x, p.y);
    else if (S.client && S.client.connected) {
      const swarms = r.swarm ? [r.swarm] : S.zones && S.zones.swarm ? [S.zones.swarm] : [...S.swarms];
      const body = { cmd: "setpos", target: r.dev, x: p.x, y: p.y, cid: S.cid, t: Date.now() };
      if (p.final) { body.final = true; spendTurn(); }
      for (const sw of swarms) S.client.publish(`dotbot-lake/${sw}/cmd`, JSON.stringify(body));
    }
  };
  const wait = st.last + APP.broker.setposGapMs - Date.now();
  if (wait <= 0) flush();
  else if (!st.timer) st.timer = setTimeout(flush, wait);
}

const $ = (id) => document.getElementById(id);
const nodes = new Map(); // dev -> { el, glyph, size }

function layout() {
  if (S.view === "sequence") return render(); // the stage is hidden; laid out again on the way back
  const stage = $("stage");
  const W = stage.clientWidth;
  const mapOk = !!S.zones || S.order.some((d) => S.robots.get(d).pos);
  $("layout-map").disabled = !mapOk;
  // S.layout is the choice; without zones or positions yet (live page just opened) the grid stands in
  const g = S.layout === "map" && mapOk ? mapLayout(S.order, W) : gridLayout(S.order, W);
  S.geom = g;
  stage.dataset.layout = g.map ? "map" : "grid";
  drawArena(g.map);
  stage.style.height = `${g.H}px`;
  const srv = $("server");
  srv.style.left = `${g.server.x}px`;
  srv.style.top = `${g.server.y}px`;
  for (const dev of S.order) {
    const p = g.pos[dev];
    let n = nodes.get(dev);
    if (!n) {
      const b = document.createElement("button");
      b.className = "node bot new";
      b.setAttribute("aria-label", `Robot ${dev}`);
      b.innerHTML = '<div class="glyph"><div class="ring"></div><span class="ptag"></span></div><div class="lbl"></div><div class="sub"></div><div class="zb"></div>';
      b.onclick = (e) => { e.stopPropagation(); if (Date.now() - (b._dragged || 0) < 400) return; select(dev); };
      b.addEventListener("pointerdown", (e) => dragStart(e, dev));
      setTimeout(() => b.classList.remove("new"), 700);
      stage.appendChild(b);
      n = { el: b, glyph: null, size: 0 };
      nodes.set(dev, n);
    }
    if (n.size !== p.size) {
      const glyphBox = n.el.querySelector(".glyph");
      glyphBox.style.width = glyphBox.style.height = `${p.size}px`;
      if (n.glyph) n.glyph.svg.remove();
      n.glyph = botGlyph(p.size, dev);
      glyphBox.appendChild(n.glyph.svg);
      n.size = p.size;
      n.el.style.width = `${p.size}px`;
    }
    n.el.style.transform = "none";
    n.el.dataset.tray = p.tray ? "1" : "0";
    n.el.style.left = `${p.x - p.size / 2}px`;
    n.el.style.top = `${p.y - p.size / 2}px`;
  }
  drawLinks();
  render();
}

function drawLinks() {
  const svg = $("links");
  const g = S.geom;
  if (!g) return;
  svg.querySelectorAll(".link").forEach((l) => l.remove());
  for (const dev of S.order) {
    const p = g.pos[dev];
    const l = el("line", { class: "link", x1: g.server.x, y1: g.server.y + 18, x2: p.x, y2: p.y, stroke: "var(--link)", "stroke-width": 1.5, "stroke-dasharray": "2 5", "stroke-linecap": "round" });
    svg.insertBefore(l, svg.firstChild);
  }
}

/* ------------------------------------------------------------------ pulses */
function pulse(r, dir, label, tone) {
  const color = tone ? APP.msg[tone] : APP.msg[dir];
  // one robot's messages travel one after another, so m1 and m2 published 2 ms apart still read in order
  if (document.hidden) return; // a background tab never builds a backlog to replay on return
  r.queue = r.queue.then(() => new Promise((done) => {
    if (document.hidden) { done(); return; }
    S.pulses.push({ dev: r.dev, dir, label, color, t0: performance.now(), done });
    if (dir === "up") setTimeout(() => flashServer(), APP.timing.pulseMs - 60);
    if (S.pulses.length === 1) requestAnimationFrame(frame);
  }));
}

function frame(now) {
  const svg = $("links");
  svg.querySelectorAll(".pulse").forEach((p) => p.remove());
  const g = S.geom;
  S.pulses = S.pulses.filter((p) => {
    const k = (now - p.t0) / APP.timing.pulseMs;
    if (k >= 1 || !g || !g.pos[p.dev]) { p.done(); return false; }
    const e = k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
    const a = { x: g.server.x, y: g.server.y + 18 }, b = g.pos[p.dev];
    const from = p.dir === "up" ? b : a, to = p.dir === "up" ? a : b;
    const x = from.x + (to.x - from.x) * e, y = from.y + (to.y - from.y) * e;
    const grp = el("g", { class: "pulse" }, svg);
    el("line", { x1: from.x + (to.x - from.x) * Math.max(0, e - 0.18), y1: from.y + (to.y - from.y) * Math.max(0, e - 0.18), x2: x, y2: y, stroke: p.color, "stroke-width": 3, "stroke-linecap": "round", opacity: 0.55 }, grp);
    el("circle", { cx: x, cy: y, r: 5.5, fill: p.color, stroke: "var(--canvas)", "stroke-width": 1.5 }, grp);
    const t = el("text", { x: x + 9, y: y - 7, class: "pulse-label", fill: p.color }, grp);
    t.textContent = p.label;
    return true;
  });
  if (S.pulses.length) requestAnimationFrame(frame);
}

// leaving the tab drops pulses in flight: rAF stops in the background, so they would replay on return
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) return;
  S.pulses.forEach((p) => p.done());
  S.pulses = [];
  const svg = $("links");
  if (svg) svg.querySelectorAll(".pulse").forEach((p) => p.remove());
});

function flashServer() {
  const s = $("server");
  s.classList.remove("flash");
  void s.offsetWidth;
  s.classList.add("flash");
}

function burst(r, status) {
  const n = nodes.get(r.dev);
  if (!n) return;
  // wait for this robot's pulses to land, then celebrate or shake
  if (document.hidden) return;
  r.queue = r.queue.then(() => {
    if (document.hidden) return;
    const cls = status === "ok" ? "burst-ok" : "burst-fail";
    n.el.classList.remove(cls);
    void n.el.offsetWidth;
    n.el.classList.add(cls);
    setTimeout(() => n.el.classList.remove(cls), 950);
  });
}

/* ------------------------------------------------------------------ render */
function render() {
  const now = Date.now();
  // robots
  for (const dev of S.order) {
    const r = S.robots.get(dev);
    const n = nodes.get(dev);
    if (!n || !n.glyph) continue;
    const st = robotState(r, now);
    const last = r.hs[r.hs.length - 1];
    n.el.dataset.state = st.quiet ? "quiet" : st.state;
    n.el.dataset.quiet = st.quiet ? "1" : "0";
    n.el.setAttribute("aria-selected", S.selected === dev ? "true" : "false");
    n.glyph.set(APP.body[st.state] || APP.body.idle, APP.led[st.led], st.led !== "off", st.led === "purple");
    n.el.querySelector(".lbl").textContent = shortId(dev);
    let sub = "";
    if (st.quiet) sub = `<b>${APP.text.state.quiet}</b>${r.lastT ? ` · ${ago(r.lastT, now)}` : ""}`;
    else if (st.state === "waiting") sub = `<b class="running">${APP.text.state.waiting}</b>`;
    else if (last && last.status === "running") sub = `<b class="running">${APP.text.state.running}</b>`;
    else if (last && last.status === "ok") sub = `<b class="ok">OK</b> ${fmtMs(duration(last))}`;
    else if (last && last.status === "fail") sub = `<b class="fail">FAIL</b>`;
    else if (!last) sub = APP.text.state.idle;
    n.el.querySelector(".sub").innerHTML = sub;
    const onMap = !!(S.geom && S.geom.map);
    const ptag = n.el.querySelector(".ptag");
    const tag = onMap && r.pos ? APP.text.map[r.pos.src] : "";
    if (ptag.textContent !== tag) ptag.textContent = tag;
    ptag.dataset.src = r.pos ? r.pos.src : "";
    const zb = zoneBadge(dev, now);
    const zbEl = n.el.querySelector(".zb");
    zbEl.className = `zb${zb ? ` ${zb.cls}` : ""}`;
    setHtml(zbEl, onMap && zb ? zb.html : "");
    n.el.dataset.drag = onMap && draggable(r, now) ? "1" : "0";
    n.el.title = onMap && !draggable(r, now) && r.pos && r.pos.src === "lh2" ? APP.text.map.noDrag : "";
  }
  const simShown = !!(S.geom && S.geom.map) && S.view === "swarm" && [...S.robots.values()].some((r) => r.pos && r.pos.src === "sim");
  $("sim-banner").classList.toggle("show", simShown);
  renderBilling(now);
  $("empty").textContent = S.robots.size ? "" : APP.text.empty[S.mode];
  const allBtn = $("run-all");
  allBtn.disabled = !canAct() || !S.robots.size || now - (S.cmdAt.get("all") || 0) < APP.broker.cmdAllGapMs;
  allBtn.textContent = now - (S.cmdAt.get("all") || 0) < APP.broker.cmdAllGapMs ? APP.text.runWait : APP.text.runAll;

  // stats
  const st = stats(now);
  const tiles = [
    [st.seen, ""],
    [st.okNow, st.seen ? `/${st.seen}` : ""],
    [st.rate == null ? "–" : st.rate, st.rate == null ? "" : "%"],
    [st.median == null ? "–" : (st.median / 1000).toFixed(2), st.median == null ? "" : "s"],
  ];
  $("stats").innerHTML = tiles.map(([v, u], i) => `<div class="stat"><div class="v">${v}<small>${u}</small></div><div class="k">${APP.text.stats[i]}${i === 2 && st.n ? ` · ${st.n}` : ""}</div></div>`).join("");

  // pills and server
  const live = S.mode === "live";
  const respOn = live ? Object.values(S.responder) : [true];
  const resp = !live ? "demo" : respOn.length === 0 ? "wait" : respOn.some(Boolean) ? "on" : "off";
  setPill("pill-broker", live ? S.broker : "on", APP.text.broker[live ? S.broker : "on"]);
  setPill("pill-responder", resp === "demo" ? "1" : resp, APP.text.responder[resp]);
  const srvOn = resp === "on" || resp === "demo";
  $("server").dataset.on = srvOn ? "1" : "0";
  $("srv-led1").setAttribute("fill", srvOn ? "var(--ok)" : resp === "off" ? "var(--err)" : "var(--idle)");
  $("srv-led2").setAttribute("fill", live && S.broker === "on" ? "var(--ok)" : live ? "var(--idle)" : "var(--ok)");
  $("srv-sub").textContent = APP.text.serverSub[S.mode];

  // hint: live, nothing seen after a while
  const showHint = live && !S.robots.size && now - S.startedAt > APP.timing.hintAfterMs;
  $("hint").classList.toggle("show", showHint);
  if (showHint) $("hint-text").textContent = resp === "off" ? `${APP.text.hintNoData} ${APP.text.hintOffline}` : APP.text.hintNoData;

  renderLock(now);
  renderFeed(now);
  if (S.selected) renderSheet(now);
  if (S.view === "sequence") renderSeqView(now);
}

function setPill(id, on, text) {
  const p = $(id);
  p.dataset.on = on === "on" ? "1" : on === "off" ? "0" : on === "1" ? "1" : "wait";
  p.querySelector("span").textContent = text;
}

function renderFeed(now) {
  const items = [];
  for (const r of S.robots.values()) for (const hs of r.hs) if (hs.status !== "running") items.push([r, hs]);
  items.sort((a, b) => b[1].t1 - a[1].t1);
  const feed = $("feed");
  if (!items.length) { feed.innerHTML = `<li class="none">${APP.text.feedNone}</li>`; return; }
  feed.innerHTML = items.slice(0, APP.timing.feedMax).map(([r, hs]) => {
    const ok = hs.status === "ok";
    const bits = ok
      ? [`OK ${fmtMs(duration(hs))}`, hs.robotCpu != null ? `robot cpu ${hs.robotCpu} ms` : null, resends(hs) ? `resent ×${resends(hs)}` : null, hs.key || hs.keyRobot ? `key ${hs.key || hs.keyRobot}` : null]
      : [`FAIL ${hs.reason || ""}`];
    return `<li data-dev="${r.dev}"><span class="dot" style="background:${ok ? "var(--ok)" : "var(--err)"}"></span><span class="who">${shortId(r.dev)}</span><span class="what">${esc(bits.filter(Boolean).join(" · "))}</span><span class="when">${ago(hs.t1, now)}</span></li>`;
  }).join("");
}

/* ------------------------------------------------------------------ details */
function select(dev) {
  if (S.selected !== dev) S.sheetKey = null;
  S.selected = dev;
  $("sheet").classList.add("open");
  $("sheet-bg").classList.add("open");
  render();
}
function closeSheet() {
  S.selected = null;
  S.sheetKey = null;
  $("sheet").classList.remove("open");
  $("sheet-bg").classList.remove("open");
  render();
}

function renderSheet(now) {
  const r = S.robots.get(S.selected);
  if (!r) return;
  const body = $("sheet-body");
  if (S.sheetKey !== r.dev) {
    S.sheetKey = r.dev;
    body.innerHTML = `
      <div class="head" id="sh-head"></div>
      <button class="run" id="sheet-run"></button>
      <a class="seq-link" id="sheet-seq" href="#sequence-${r.dev}">${APP.text.seqLink}</a>
      <div id="sh-panel"></div>`;
    $("sheet-run").onclick = () => runHandshake(r.dev);
    $("sheet-seq").onclick = (e) => { e.preventDefault(); closeSheet(); setView("sequence", r.dev); };
  }
  const st = robotState(r, now);
  setHtml($("sh-head"), `
      <div class="title"><b>${r.dev}</b><span>${st.quiet ? APP.text.state.quiet : APP.text.state[st.state]} · LED ${st.led} · ${r.pos ? `x ${r.pos.x}, y ${r.pos.y} mm · ${r.pos.src}` : "no position"}</span></div>
      <button class="close" id="sheet-close" aria-label="Close">×</button>`);
  $("sheet-close").onclick = closeSheet;
  setRun($("sheet-run"), r, now);
  setHtml($("sh-panel"), summaryHtml(r, now));
}

function setRun(btn, r, now) {
  const cool = now - (S.cmdAt.get(r.dev) || 0) < APP.broker.cmdGapMs;
  btn.disabled = !(canAct() && !cool && robotState(r, now).state !== "running");
  btn.textContent = cool ? APP.text.runWait : APP.text.run;
}

function setHtml(node, html) {
  if (node._html !== html) { node.innerHTML = html; node._html = html; }
}

function summaryHtml(r, now) {
  const done = r.hs.filter((h) => h.status !== "running");
  const last = done[done.length - 1];
  const okN = done.filter((h) => h.status === "ok").length;
  const keyTag = last && last.key && last.keyRobot ? (last.key === last.keyRobot ? '<span class="tag ok">robot and host match</span>' : '<span class="tag fail">mismatch</span>') : "";
  const fact = (k, v) => `<dt>${k}</dt><dd>${v}</dd>`;
  const id = r.ident || {};
  const bindTag = id.bind ? `<span class="tag ${id.bind === "ok" ? "ok" : id.bind === "mismatch" ? "fail" : ""}">${esc(APP.text.bind[id.bind] || id.bind)}</span>` : "";
  const maxT = Math.max(1, ...done.map((h) => duration(h) || 0));
  const bars = done.slice(-20).map((h) => `<div title="${h.status} ${fmtMs(duration(h))}" style="height:${h.status === "ok" ? Math.max(8, (100 * (duration(h) || 0)) / maxT) : 100}%;background:${h.status === "ok" ? "var(--ok)" : "var(--err)"}"></div>`).join("");
  const list = done.slice(-8).reverse().map((h) => `<li><span class="dot" style="background:${h.status === "ok" ? "var(--ok)" : "var(--err)"}"></span>s=${h.s} ${h.status === "ok" ? `OK ${fmtMs(duration(h))}${h.key || h.keyRobot ? ` · ${h.key || h.keyRobot}` : ""}` : `FAIL ${esc(h.reason || "")}`}<span class="r">${ago(h.t1, now)}</span></li>`).join("");
  return `
    <dl class="facts">
      ${fact("Last handshake", last ? `${last.status === "ok" ? "OK" : "FAIL"} · ${ago(last.t1, now)}${last.run ? ` · run ${last.run}` : ""}` : "–")}
      ${last && last.status === "fail" ? fact("Reason", esc(last.reason || "–")) : ""}
      ${fact("Time on robot", last ? fmtMs(last.robotMs) : "–")}
      ${fact("m1 → m3 on host", last ? fmtMs(last.hostMs) : "–")}
      ${fact("Robot cpu", last && last.robotCpu != null ? `${last.robotCpu} ms` : "–")}
      ${fact("Host cpu", last && last.hostCpu != null ? `${last.hostCpu} ms` : "–")}
      ${fact("Key fingerprint", last && (last.key || last.keyRobot) ? `${last.key || last.keyRobot}${keyTag}` : "–")}
      ${fact("Messages", last && last.sizes.some((v) => v) ? `${last.sizes.map((v) => v ?? "?").join(" · ")} B <span class="muted">(m1 to m4)</span>` : "–")}
      ${fact("Resends", last ? `${resends(last)}${last.tx ? ` (robot tx ${last.tx})` : ""}` : "–")}
      ${fact("Identity", id.kid ? `kid ${esc(id.kid)}${bindTag}` : id.bind ? bindTag : "–")}
      ${fact("Public key", id.pk ? `${esc(id.pk)}… <span class="muted">(x, first 4 bytes)</span>` : "–")}
      ${id.derive_ms != null ? fact("Key derived at boot", `${id.derive_ms} ms`) : ""}
      ${fact("History", `${okN} OK of ${done.length}`)}
    </dl>
    <div class="hist">${bars}</div>
    <ul class="hist-list">${list}</ul>`;
}

/* ------------------------------------------------------------------ Sequence tab
 * A tiny CBOR decoder (RFC 8949) for the few item types EDHOC messages use: unsigned and negative
 * integers, byte and text strings, arrays and simple values, with 0 to 4 length bytes. */
function cborItem(b, i) {
  if (i >= b.length) throw new Error("end of data");
  const ib = b[i], major = ib >> 5, ai = ib & 31;
  let n = 1, val;
  if (ai < 24) val = ai;
  else if (ai === 24) { val = b[i + 1]; n = 2; }
  else if (ai === 25) { val = (b[i + 1] << 8) | b[i + 2]; n = 3; }
  else if (ai === 26) { val = ((b[i + 1] << 24) >>> 0) + ((b[i + 2] << 16) | (b[i + 3] << 8) | b[i + 4]); n = 5; }
  else throw new Error(`unsupported length ${ai}`);
  if (i + n > b.length) throw new Error("truncated header");
  const item = { start: i, hdr: n, major, end: i + n };
  if (major === 0) item.value = val;
  else if (major === 1) item.value = -1 - val;
  else if (major === 2 || major === 3) {
    item.end = i + n + val;
    if (item.end > b.length) throw new Error("truncated string");
    item.len = val;
  } else if (major === 4) {
    item.items = [];
    let j = i + n;
    for (let k = 0; k < val; k++) { const it = cborItem(b, j); item.items.push(it); j = it.end; }
    item.end = j;
  } else if (major === 7) item.value = { 20: "false", 21: "true", 22: "null" }[ai] || `simple(${val})`;
  else throw new Error(`unsupported major type ${major}`);
  return item;
}
function cborSeq(b) {
  const out = [];
  for (let i = 0; i < b.length; ) { const it = cborItem(b, i); out.push(it); i = it.end; }
  return out;
}
const hexBytes = (h) => (h.match(/../g) || []).map((x) => parseInt(x, 16));
const hx = (b, a, z) => b.slice(a, z).map((v) => v.toString(16).padStart(2, "0")).join(" ");
const typeName = (it) => it.major === 0 ? "uint" : it.major === 1 ? "nint" : it.major === 2 ? `bstr ${it.len}` : it.major === 3 ? `tstr ${it.len}` : it.major === 4 ? `array ${it.items.length}` : "simple";

/* The fields of one frame: [{ name, note, hdr (hex of the CBOR head), body (hex), sub }] in byte order. */
function frameFields(hex) {
  const b = hexBytes(hex);
  const kind = b[1], sess = b[2];
  const fields = [{ name: APP.text.seq.header, cls: "hdr", body: hx(b, 0, 3), note: `0xED · ${APP.text.msgName[kind] || `kind ${kind}`} · session ${hx(b, 2, 3).toUpperCase()}` }];
  const m = b.slice(3);
  const item = (name, it, note) => ({ name, hdr: hx(m, it.start, it.start + it.hdr), body: hx(m, it.start + it.hdr, it.end), note: note || typeName(it) });
  const intNote = (it) => `${typeName(it)} · ${it.value}`;
  try {
    if (kind === 1) {
      const items = cborSeq(m);
      if (items.length < 4) throw new Error("short message_1");
      const [method, suites, gx, ci] = items;
      fields.push(item("METHOD", method, intNote(method)));
      fields.push(item("SUITES_I", suites, suites.items ? `array · ${suites.items.map((x) => x.value).join(", ")}` : intNote(suites)));
      fields.push(item("G_X", gx, `${typeName(gx)} · ephemeral public key x`));
      fields.push(item("C_I", ci, ci.major <= 1 ? `${intNote(ci)} (connection id)` : `${typeName(ci)} (connection id)`));
      for (const it of items.slice(4)) fields.push(item("EAD_1", it, it.major <= 1 ? intNote(it) : typeName(it)));
    } else if (kind === 2) {
      const [it] = cborSeq(m);
      const a = it.start + it.hdr;
      fields.push({ name: "G_Y_CIPHERTEXT_2", hdr: hx(m, it.start, a), body: "", note: typeName(it), head: true });
      fields.push({ name: "G_Y", body: hx(m, a, a + 32), note: "32 B · ephemeral public key y", sub: true });
      fields.push({ name: "CIPHERTEXT_2", body: hx(m, a + 32, it.end), note: `${it.end - a - 32} B · encrypted (C_R, ID_CRED_R, MAC_2)`, sub: true });
    } else if (kind === 3 || kind === 4) {
      const [it] = cborSeq(m);
      fields.push(item(kind === 3 ? "CIPHERTEXT_3" : "CIPHERTEXT_4", it, `${typeName(it)} · ${kind === 3 ? "AEAD (ID_CRED_I, Signature_or_MAC_3)" : "AEAD (EAD_4), key confirmation"}`));
    } else if (kind === 15) {
      fields.push({ name: "code", body: hx(m, 0, 1), note: APP.text.errCode[m[0]] || `error ${m[0]}` });
      if (m.length > 1) fields.push({ name: "text", body: hx(m, 1, m.length), note: "ASCII" });
    } else if (kind === 16) {
      fields[0].note = `0xED · trigger · nonce ${hx(b, 2, 3).toUpperCase()}`;
    } else if (m.length) fields.push({ name: "payload", body: hx(m, 0, m.length), note: "unknown kind" });
  } catch (e) {
    fields.push({ name: "raw", body: hx(m, 0, m.length), note: `not decoded: ${e.message}` });
  }
  return { kind, sess, size: m.length, fields };
}

function stepHtml(step, t0, now) {
  const rel = `+${Math.max(0, Math.round(step.t - t0))} ms`;
  if (step.note) {
    return `<div class="seq-note${step.warn ? " warn" : ""}"><span>${APP.text.seq.robotLog}</span> ${esc(step.note)}<em>${rel}</em></div>`;
  }
  const f = frameFields(step.frame);
  const name = APP.text.msgName[f.kind] || `kind ${f.kind}`;
  const fail = f.kind === 15;
  const tone = fail ? "fail" : step.resend ? "resend" : f.kind === 16 ? "trigger" : step.dir;
  const fresh = step.showAt && now - step.showAt < APP.timing.seqNewMs ? " new" : "";
  /* short fields pack side by side; one with no short neighbour keeps its full-width row */
  /* the transport frame header is not LAKE, so it never shares a row with the LAKE fields */
  const small = f.fields.map((x) => x.cls !== "hdr" && !x.head && !x.sub && ((x.hdr || "") + " " + (x.body || "")).trim().split(/\s+/).length <= 8);
  const isShort = (i) => small[i] && (small[i - 1] || small[i + 1]);
  const rows = f.fields.map((x, i) => `
      <div class="fld${x.cls ? ` ${x.cls}` : ""}${x.sub ? " sub" : ""}${isShort(i) ? " short" : " long"}">
        <div class="fk"><b>${esc(x.name)}</b><span>${esc(x.note || "")}</span></div>
        <code>${x.hdr ? `<i>${x.hdr}</i>${x.body ? " " : ""}` : ""}${x.body}</code>
      </div>`).join("");
  return `
    <div class="seq-msg ${step.dir} t-${tone}${fresh}">
      <div class="arrow"><span class="lbl">${name}${step.resend ? ` <em class="rs">${APP.text.seq.resent}</em>` : ""} <small>${f.kind <= 4 ? `${f.size} B` : ""}</small></span><span class="when">${rel}</span></div>
      <div class="bytes">${rows}</div>
    </div>`;
}

function resultsHtml(r, hs) {
  const T = APP.text.seq;
  const fact = (k, v) => `<dt>${k}</dt><dd>${v}</dd>`;
  const sec = (h) => (isHex(h) && h ? `<code>${hx(hexBytes(h), 0, h.length / 2)}</code>` : `<span class="muted">${T.notPublished}</span>`);
  const d = hs.derived || {};
  const id = r.ident || {};
  const match = hs.key && hs.keyRobot ? (hs.key === hs.keyRobot ? '<span class="tag ok">robot and host match</span>' : '<span class="tag fail">mismatch</span>') : "";
  const status = hs.status === "ok" ? '<span class="tag ok">OK</span>' : hs.status === "fail" ? `<span class="tag fail">FAIL</span> ${esc(hs.reason || "")}` : '<span class="muted">running…</span>';
  return `
    <h3>${T.results} ${status}</h3>
    <dl class="facts seq-res">
      ${fact("PRK_out", sec(d.prk_out))}
      ${fact("OSCORE master secret", sec(d.oscore_secret))}
      ${fact("OSCORE master salt", sec(d.oscore_salt))}
      ${fact("Key fingerprint", hs.key || hs.keyRobot ? `${hs.key || hs.keyRobot}${match}` : "–")}
      ${fact("kid", id.kid ? esc(id.kid) : "–")}
      ${fact("pk", id.pk ? `${esc(id.pk)}… <span class="muted">(x, first 4 bytes)</span>` : "–")}
      ${fact("m1 → m3 on host", fmtMs(hs.hostMs))}
      ${fact("Host cpu", hs.hostCpu != null ? `${hs.hostCpu} ms` : "–")}
      ${fact("Time on robot", fmtMs(hs.robotMs))}
      ${fact("Robot cpu", hs.robotCpu != null ? `${hs.robotCpu} ms` : "–")}
      ${fact("Resends", `${resends(hs)}${hs.tx ? ` (robot tx ${hs.tx})` : ""}`)}
    </dl>
    ${hs.derived ? `<p class="muted seq-fine">${T.secretsNote}</p>` : ""}`;
}

/* Live: rebuilt when the robot's latest handshake changes, then steps are appended as they become due. */
function renderSequence(panel, r, now) {
  const T = APP.text.seq;
  const hs = r.hs[r.hs.length - 1];
  const id = `${S.mode}|${r.dev}|${hs ? `${hs.s}|${hs.t0}|${hs.rev || 0}` : "none"}`;
  if (panel.dataset.hs !== id) {
    panel.dataset.hs = id;
    panel._html = null;
    panel.innerHTML = `
      ${S.mode === "demo" ? `<div class="seq-demo">${T.demo}</div>` : ""}
      <p class="muted seq-fine">${T.follow}${hs ? ` Session ${esc(hs.s)}.` : ""}</p>
      <div class="seq">
        <div class="seq-heads">
          <div><b>${T.robot}</b><span>${T.robotSub}</span></div>
          <div><b>${T.server}</b><span>${T.serverSub}</span></div>
        </div>
        <div class="seq-body" id="seq-body">${hs ? "" : `<p class="seq-none">${T.none}</p>`}</div>
      </div>
      <div id="seq-res"></div>`;
    panel._shown = 0;
  }
  if (!hs) return;
  const list = $("seq-body");
  const t0 = hs.steps.length ? hs.steps[0].t : hs.t0;
  let added = null;
  while (panel._shown < hs.steps.length) {
    const step = hs.steps[panel._shown];
    if (step.showAt > now) { clearTimeout(S.seqTimer); S.seqTimer = setTimeout(render, step.showAt - now + 5); break; }
    list.insertAdjacentHTML("beforeend", stepHtml(step, t0, now));
    added = list.lastElementChild;
    panel._shown++;
  }
  // the result shows once every arrow is drawn
  const res = $("seq-res");
  if (panel._shown >= hs.steps.length) setHtml(res, resultsHtml(r, hs));
  if (added && hs.steps[panel._shown - 1].showAt && S.view === "sequence") added.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

/* ------------------------------------------------------------------ Sequence view
 * Replaces the swarm stage. Shows one robot: the one in the URL hash, else the robot of the most recent
 * handshake, else the first known. The picker switches robot; the hash follows (#sequence-<dev>). */
function latestDev() {
  let best = null, bt = -1;
  for (const r of S.robots.values()) {
    const hs = r.hs[r.hs.length - 1];
    const t = hs ? (hs.t1 || hs.t0 || 0) : -1;
    if (t > bt) { bt = t; best = r.dev; }
  }
  return best || S.order[0] || null;
}

function seqRobot() {
  if (S.seqDev && S.robots.has(S.seqDev)) return S.robots.get(S.seqDev);
  const d = latestDev();
  return d ? S.robots.get(d) : null;
}

function renderSeqView(now) {
  const r = seqRobot();
  if (r && !S.seqDev) { S.seqDev = r.dev; writeHash(); } // pin the default, so "Run all" does not switch robots
  const dot = (d) => APP.led[robotState(S.robots.get(d), now).led];
  setHtml($("seq-pick"), S.order.length
    ? S.order.map((d) => `<button data-dev="${d}" aria-pressed="${r && r.dev === d}"><i style="background:${dot(d)}"></i>${d}</button>`).join("")
    : `<span class="muted">${APP.text.seq.pickWait}</span>`);
  const run = $("seq-run");
  if (r) setRun(run, r, now); else { run.disabled = true; run.textContent = APP.text.run; }
  if (r) renderSequence($("seq-panel"), r, now);
  else setHtml($("seq-panel"), `<p class="seq-none">${APP.text.empty[S.mode]}</p>`);
}

function setView(view, dev) {
  S.view = view === "sequence" ? "sequence" : "swarm";
  if (S.view === "sequence") S.seqDev = dev || S.seqDev || latestDev();
  document.body.dataset.view = S.view;
  $("view-swarm").setAttribute("aria-pressed", S.view === "swarm");
  $("view-seq").setAttribute("aria-pressed", S.view === "sequence");
  writeHash();
  if (S.view === "swarm") layout(); else render();
}

function writeHash() {
  const h = S.view === "sequence" ? `#sequence${S.seqDev ? `-${S.seqDev}` : ""}` : S.layout === "map" ? "#map" : "";
  if (location.hash !== h) history.replaceState(null, "", h || location.pathname + location.search);
}

function readHash() {
  const m = /^#(swarm|sequence|map)(?:-([0-9A-Fa-f]{16}))?$/.exec(location.hash);
  if (!m) return;
  if (m[1] === "map") { setLayout("map"); return setView("swarm"); }
  if (m[1] === "sequence") S.seqDev = m[2] ? m[2].toUpperCase() : null;
  setView(m[1], S.seqDev);
}

/* ------------------------------------------------------------------ Run buttons */
function canRun() {
  return S.mode === "demo" || (S.broker === "on" && S.client && S.client.connected);
}

function sendCmd(swarm, target) {
  S.client.publish(`dotbot-lake/${swarm}/cmd`, JSON.stringify({ cmd: "handshake", target, cid: S.cid, t: Date.now() }));
}

/* ------------------------------------------------------------------ turn lock (host/turnlock.py)
 * One viewer: free mode. Two or more: only the lock holder's commands go through, one action per turn.
 * The cid is not authenticated (public page): the responder's rate limits stay the real protection. */
function lockOn() {
  return S.mode === "live" && !!S.lock && S.lock.viewers >= 2;
}

function holderKey() {
  const h = S.lock && S.lock.holder;
  return h ? `${h.cid}:${h.expires}` : "";
}

function iHold() {
  const h = S.lock && S.lock.holder;
  return !!h && h.cid === S.cid && S.lockUsed !== holderKey();
}

function canAct() {
  return canRun() && (!lockOn() || iHold());
}

function spendTurn() {
  if (lockOn()) S.lockUsed = holderKey();
}

function lockLeft(now) {
  const h = S.lock && S.lock.holder;
  if (!h) return 0;
  let left = (h.expires - now) / 1000;
  if (left > APP.broker.idleS + 2 || left < -5) left = APP.broker.idleS - (now - S.lockAt) / 1000; // skewed clock
  return Math.max(0, Math.ceil(left));
}

function sendLock(cmd) {
  if (!S.client || !S.client.connected || !S.lockSwarm) return;
  const body = { cmd, cid: S.cid };
  if (cmd === "hello") body.name = S.name;
  S.client.publish(`dotbot-lake/${S.lockSwarm}/cmd`, JSON.stringify(body));
}

function handleLock(swarm, kind, msg) {
  if (swarm !== S.lockSwarm || !msg) return;
  if (kind === "lockev") {
    if (msg.ev === "rejected" && msg.cid === S.cid) { S.rejectedAt = Date.now(); render(); }
    return;
  }
  S.lock = msg;
  const key = holderKey();
  if (key !== S.lockKey) { S.lockKey = key; S.lockAt = Date.now(); }
  render();
}

function renderLock(now) {
  const bar = $("lockbar");
  const T = APP.text.lock, L = S.lock;
  const show = S.mode === "live" && !!L && S.client && S.client.connected;
  bar.hidden = !show;
  if (!show) return;
  const on = lockOn(), mine = on && iHold();
  const queue = Array.isArray(L.queue) ? L.queue : [];
  const qi = queue.findIndex((q) => q.cid === S.cid);
  const h = L.holder;
  const esc = (t) => String(t).replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);
  let main, side = "";
  if (!on) main = `${T.free}`;
  else if (mine) main = `<b class="turn">${T.yourTurn}</b> ${lockLeft(now)} s · ${T.oneAction}`;
  else if (h) main = T.holds(esc(h.name), lockLeft(now));
  else main = T.nobody;
  if (on && !mine) side = qi >= 0 ? T.pos(qi + 1, queue.length) : queue.length ? T.waiting(queue.length) : "";
  bar.dataset.state = !on ? "free" : mine ? "mine" : "locked";
  const rejected = now - S.rejectedAt < 4000;
  setHtml($("lock-text"), `<span class="who">${T.you} <b>${esc(S.name)}</b> · ${T.viewers(L.viewers || 0)}</span>` +
    `<span class="main">${main}${side ? ` · ${side}` : ""}</span>` + (rejected ? `<span class="rej">${T.rejected}</span>` : ""));
  const btn = $("lock-grab");
  const held = !!h && h.cid === S.cid;
  btn.hidden = !on || held;
  btn.disabled = qi >= 0;
  btn.textContent = qi >= 0 ? T.queued : T.grab;
}

function runHandshake(dev) {
  const now = Date.now();
  if (!canAct() || now - (S.cmdAt.get(dev) || 0) < APP.broker.cmdGapMs) return;
  S.cmdAt.set(dev, now);
  spendTurn();
  if (S.mode === "demo") { const go = S.demoRun.get(dev); if (go) go(); }
  else {
    const r = S.robots.get(dev);
    const swarms = r && r.swarm ? [r.swarm] : [...S.swarms];
    swarms.forEach((sw) => sendCmd(sw, dev));
  }
  render();
}

function runAll() {
  const now = Date.now();
  if (!canAct() || now - (S.cmdAt.get("all") || 0) < APP.broker.cmdAllGapMs) return;
  S.cmdAt.set("all", now);
  spendTurn();
  for (const dev of S.order) S.cmdAt.set(dev, now);
  if (S.mode === "demo") S.demoRun.forEach((go) => go());
  else S.swarms.forEach((sw) => sendCmd(sw, "all"));
  render();
}

/* ------------------------------------------------------------------ MQTT */
async function connectBroker(swarm) {
  const q = new URLSearchParams(location.search);
  let viewer;
  try {
    const res = await fetch(q.get("viewer") || APP.broker.viewer, { cache: "no-store" });
    viewer = await res.json();
  } catch (e) {
    S.broker = "off";
    render();
    setTimeout(connectBroker, 10000);
    return;
  }
  const url = q.get("broker") || `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${viewer.path || "/mqtt"}`;
  // The will needs the swarm's cmd topic: unknown on the very first connect, so the page reconnects once
  // with it as soon as the responder's retained message names the swarm.
  S.lockSwarm = swarm || null;
  const opts = {
    username: viewer.username,
    password: viewer.password,
    clientId: `lake-view-${Math.random().toString(16).slice(2, 10)}`,
    reconnectPeriod: APP.broker.reconnectMs,
    connectTimeout: 8000,
    keepalive: APP.broker.keepaliveS,
    clean: true,
  };
  if (swarm) opts.will = { topic: `dotbot-lake/${swarm}/cmd`, payload: JSON.stringify({ cmd: "bye", cid: S.cid }), qos: 0, retain: false };
  const c = mqtt.connect(url, opts);
  S.client = c;
  c.on("connect", () => {
    if (S.client !== c) return;
    S.broker = "on";
    if (S.mode === "live") sendLock("hello");
    if (S.mode === "live") c.subscribe(APP.broker.topics);
    else c.subscribe("dotbot-lake/+/responder");
    render();
  });
  c.on("close", () => { if (S.client !== c) return; S.broker = "off"; render(); });
  c.on("error", (err) => {
    // the server may have rotated the web login: fetch viewer.json again
    if (err && (err.code === 4 || err.code === 5 || err.code === 134 || err.code === 135)) {
      c.end(true);
      S.client = null;
      S.broker = "off";
      render();
      setTimeout(connectBroker, 5000);
    }
  });
  c.on("offline", () => { if (S.client !== c) return; S.broker = "off"; render(); });
  c.on("message", (topic, payload) => {
    if (S.client !== c) return;
    let msg;
    try { msg = JSON.parse(payload.toString()); } catch (e) { return; }
    const [, swarm, kind] = topic.split("/");
    if (kind === "responder") {
      S.responder[swarm] = !!msg.online;
      if (msg.online) S.swarms.add(swarm);
      if (msg.online && !S.lockSwarm) { S.client = null; c.end(true); connectBroker(swarm); return; } // now with the will
      render();
      return;
    }
    if (S.mode !== "live") return;
    if (kind === "lock" || kind === "lockev") return handleLock(swarm, kind, msg);
    S.swarms.add(swarm);
    if (kind === "robots") return handleRobots(swarm, msg);
    if (kind === "seq") return handleSeq(swarm, msg);
    if (kind === "zones") return handleZones(swarm, msg);
    if (kind === "pos") return handle(msg, true, swarm);
    handle(msg, kind === "last", swarm);
  });
}

/* Retained .../seq/<dev>: every event of the robot's last handshake, for a page opened afterwards.
 * Replayed as seed events; steps already drawn live are skipped (addStep keys). */
function handleSeq(swarm, msg) {
  if (!msg || !Array.isArray(msg.events)) return;
  for (const e of msg.events.slice(0, 60)) handle(e, true, swarm);
}

function handleRobots(swarm, msg) {
  const list = msg && typeof msg.robots === "object" && msg.robots ? msg.robots : {};
  for (const [dev, id] of Object.entries(list)) {
    if (!/^[0-9A-F]{16}$/i.test(dev)) continue;
    const r = robot(dev.toUpperCase());
    r.present = true;
    r.swarm = swarm;
    if (id && typeof id === "object") for (const k of ["kid", "pk", "derive_ms"]) if (id[k] != null) r.ident[k] = id[k];
  }
  for (const r of S.robots.values()) if (r.swarm === swarm && !(r.dev in list)) r.present = false;
  render();
}

/* ------------------------------------------------------------------ demo: 5 simulated robots */
function demoAt(ms, fn) { S.demoTimers.push(setTimeout(fn, ms)); }

function demoRobot(dev, delay, startPos) {
  const D = APP.demo;
  let session = Math.floor(Math.random() * 200);
  let run = 1;
  const emit = (e) => handle({ v: 1, t: Date.now(), dev, ...e });
  const rnd = (a, b) => a + Math.random() * (b - a);
  let busy = false;
  // zone: a zone request for that zone (the robot was dragged to its line), else a Run trigger
  const one = (zone) => {
    if (!zone && (S.demoZone.get(dev) || "free") !== "free") return; // Run is ignored inside the zone
    if (busy) { if (zone) demoAt(600, () => one(zone)); return; }
    busy = true;
    const s = (session++ & 0xff).toString(16).toUpperCase().padStart(2, "0");
    const hostCpu1 = +rnd(1.8, 2.6).toFixed(2), hostCpu2 = +rnd(0.6, 1.2).toFixed(2);
    const allowed = !zone || (S.zones && S.zones.zones[0].allow.includes(dev));
    const lost = !zone && Math.random() < D.m2LossRate;
    const fail = zone ? !allowed : !lost && Math.random() < D.failRate;
    const robotCpu = Math.round(rnd(398, 408));
    // DEMO sample bytes (APP.demo.sample), framed with this simulated session byte
    const X = D.sample;
    const fr = (kind, body) => `ed0${kind}${s.toLowerCase()}${body}`;
    const nonce = s;
    let t = 0;
    if (zone) {
      // robot side: purple at once (the zone request), then message_1 in a zone frame [0xED, 0x11, s, zone id, ...]
      emit({ s, ev: "zone_request", zone });
      demoAt((t += 300), () => emit({ s, ev: "m1", size: D.sizes[0], dir: "up", frame: `ed11${s.toLowerCase()}01${X.m1}` }));
    } else {
      emit({ ev: "trigger", nonce, all: false, dir: "down", frame: `ed10${nonce.toLowerCase()}` });
      demoAt((t += 300), () => emit({ s, run, ev: "robot_trigger", nonce }));
      demoAt((t += 120), () => emit({ s, ev: "m1", size: D.sizes[0], dir: "up", frame: fr(1, X.m1) }));
    }
    demoAt((t += 4), () => emit({ s, ev: "m2", size: D.sizes[1], cpu_ms: hostCpu1, dir: "down", frame: fr(2, X.m2) }));
    if (lost) {
      demoAt((t += 3000), () => emit({ s, run, ev: "robot_resend", msg: 1, n: 2, of: 4 }));
      demoAt((t += 260), () => emit({ s, ev: "resend", msg: 1, n: 2, size: D.sizes[0], frame: fr(1, X.m1), reply: fr(2, X.m2) }));
    }
    const m3 = (t += Math.round(rnd(860, 940)));
    demoAt(m3, () => emit({ s, ev: "m3", size: D.sizes[2], dir: "up", frame: fr(3, X.m3) }));
    const hostMs = m3 - 420 - (lost ? 3264 : 0);
    if (fail) {
      demoAt((t += 2), () => emit({ s, ev: "fail", reason: zone ? "not on the allow list" : "message_3 rejected", at: 3, dir: "down", frame: `ed0f${s.toLowerCase()}03`, kid: dev, bind: "ok" }));
      if (zone) demoAt((t += 1), () => emit({ s, ev: "refused", zone, reason: "not on the allow list", kid: dev }));
      demoAt((t += 520), () => emit({ s, run, ev: "robot_fail", reason: "host error 3" }));
      if (zone) demoAt(t + 10, () => demoZoneResult(dev, false));
    } else {
      const key = X.key;
      demoAt((t += 2), () => emit({ s, ev: "m4", size: D.sizes[3], dir: "down", frame: fr(4, X.m4) }));
      demoAt((t += 1), () => emit({ s, ev: "ok", sizes: D.sizes, ms: hostMs, host_cpu_ms: +(hostCpu1 + hostCpu2).toFixed(2), resent_m1: lost ? 1 : 0, key, kid: dev, pk: dev.slice(0, 8).toLowerCase(), bind: "ok", prk_out: X.prk_out, oscore_secret: X.oscore_secret, oscore_salt: X.oscore_salt }));
      const robotT = Math.round(m3 + rnd(480, 600));
      if (zone) demoAt((t += 1), () => emit({ s, ev: "session_open", zone, kid: dev }));
      demoAt((t += Math.round(rnd(500, 600))), () => emit({ s, run, ev: "robot_ok", sizes: D.sizes, tx: lost ? "2/1" : "1/1", t_ms: robotT, cpu_ms: robotCpu, key }));
      if (zone) demoAt(t + 10, () => demoZoneResult(dev, true, s));
    }
    run++;
    demoAt(t + 50, () => { busy = false; });
  };
  S.demoRun.set(dev, one);
  // join, then one press each to start, then a simulated press now and then
  S.demoZoneRun.set(dev, (zone) => one(zone));
  demoAt(delay, () => {
    const r = robot(dev);
    r.present = true;
    r.ident = { kid: dev, pk: dev.slice(0, 8).toLowerCase(), derive_ms: 93 };
    if (startPos) setPos(r, { x: startPos[0], y: startPos[1], pos_src: "sim" }, Date.now());
    render();
  });
  demoAt(delay + 900, one);
  const again = () => { one(); demoAt(rnd(D.periodMs[0], D.periodMs[1]) * 2, again); };
  demoAt(delay + 900 + rnd(D.periodMs[0], D.periodMs[1]) * 2, again);
}

/* Demo map scenario: the zones of APP.demo.zones, every demo robot allowed except robots[1]. A robot dragged
 * to the zone line runs a simulated zone handshake (purple, then green and a billed session, or red and
 * refused); dragged out, it closes the session (a billing row) and turns blue. */
function demoSetpos(dev, x, y) {
  const r = S.robots.get(dev);
  if (!r || !S.zones) return;
  handle({ v: 1, t: Date.now(), dev, ev: "pos", x, y, pos_src: "sim" });
  const z = S.zones.zones[0];
  const state = S.demoZone.get(dev) || "free";
  if (state === "free" && inRect(growRect(z.rect, z.margin_mm), x, y)) {
    S.demoZone.set(dev, "requesting");
    const go = S.demoZoneRun.get(dev);
    if (go) go(z.name);
  } else if (state === "in" && !inRect(growRect(z.rect, z.margin_mm + z.hysteresis_mm), x, y)) demoLeave(dev);
}

function demoZoneResult(dev, ok, s) {
  S.demoZone.set(dev, "in");
  S.demoSession.set(dev, s);
  const r = S.robots.get(dev), z = S.zones && S.zones.zones[0];
  if (!r || !z || !r.pos) return;
  if (!inRect(growRect(z.rect, z.margin_mm + z.hysteresis_mm), r.pos.x, r.pos.y)) return demoLeave(dev); // carried out meanwhile
  // refused and still sitting in the station: the charger flags an intrusion a few seconds later
  if (!ok) demoAt(3000, () => {
    const p = r.pos;
    if (S.demoZone.get(dev) === "in" && p && inRect(z.rect, p.x, p.y)) handle({ v: 1, t: Date.now(), dev, ev: "intrusion", zone: z.name, x: p.x, y: p.y });
  });
}

function demoLeave(dev) {
  const t = Date.now();
  const o = S.zones.open.find((x) => x.dev === dev);
  if (o) handle({ v: 1, t, dev, ev: "session_close", s: o.s, zone: o.zone, kid: o.kid, why: "left", dur_s: +((t - o.start_ms) / 1000).toFixed(1) });
  handle({ v: 1, t, dev, ev: "zone_left", zone: S.zones.zones[0].name });
  S.demoZone.set(dev, "free");
}

function startDemo() {
  const D = APP.demo;
  S.zones = {
    swarm: null,
    field: { ...D.zones.field },
    zones: D.zones.zones.map((z) => ({ ...z, allow: D.robots.filter((_, i) => i !== 1) })),
    open: [], closed: [], intruding: [], refused: [],
  };
  D.robots.forEach((dev, i) => demoRobot(dev, 400 + i * 1100 + Math.random() * 500, D.pos[i]));
  layout();
}
function stopDemo() {
  S.demoTimers.forEach(clearTimeout);
  S.demoTimers = [];
  S.demoRun.clear();
  S.demoZoneRun.clear();
  S.demoZone.clear();
  S.demoSession.clear();
}

function resetSwarm() {
  S.zones = null;
  for (const st of S.setpos.values()) clearTimeout(st.timer);
  S.setpos.clear();
  S.robots.clear();
  S.order = [];
  S.pulses.forEach((p) => p.done());
  S.pulses = [];
  for (const n of nodes.values()) n.el.remove();
  nodes.clear();
  if (S.selected) closeSheet();
  S.startedAt = Date.now();
  layout();
}

function setMode(mode) {
  if (mode === S.mode) return;
  S.mode = mode;
  document.body.dataset.mode = mode;
  $("mode-live").setAttribute("aria-pressed", mode === "live");
  $("mode-demo").setAttribute("aria-pressed", mode === "demo");
  stopDemo();
  S.seqDev = null; // other robots: the Sequence view picks its default again
  resetSwarm();
  const c = S.client;
  sendLock(mode === "demo" ? "bye" : "hello");
  if (mode === "demo") {
    S.lock = null;
    if (c && c.connected) c.unsubscribe(APP.broker.topics.filter((t) => !t.endsWith("/responder")));
    startDemo();
  } else if (c && c.connected) {
    c.unsubscribe(APP.broker.topics, () => c.subscribe(APP.broker.topics)); // resubscribe: retained "last" again
  }
  const u = new URL(location.href);
  if (mode === "demo") u.searchParams.set("demo", "1"); else u.searchParams.delete("demo");
  history.replaceState(null, "", u);
}

function setLayout(l) {
  S.layout = l;
  $("layout-grid").setAttribute("aria-pressed", l === "grid");
  $("layout-map").setAttribute("aria-pressed", l === "map");
  if (S.view === "swarm") writeHash();
  if (S.geom) layout();
}

/* ------------------------------------------------------------------ boot */
function boot() {
  const T = APP.text;
  $("title").innerHTML = T.title;
  $("subtitle").textContent = T.subtitle;
  $("srv-name").innerHTML = T.server;
  $("demo-banner").innerHTML = T.demoBanner;
  $("sim-banner").innerHTML = T.map.simBanner;
  $("hint-demo").textContent = T.hintButton;
  $("feed-title").textContent = T.feedTitle;
  $("footer").innerHTML = T.footer;
  $("legend").innerHTML = T.legend.map(([c, txt]) => `<span><i style="background:${APP.led[c]}"></i>${txt}</span>`).join("");
  $("mode-live").onclick = () => setMode("live");
  $("mode-demo").onclick = () => setMode("demo");
  $("hint-demo").onclick = () => setMode("demo");
  $("layout-grid").onclick = () => setLayout("grid");
  $("layout-map").onclick = () => setLayout("map");
  $("run-all").onclick = runAll;
  $("view-swarm").onclick = () => setView("swarm");
  $("view-seq").onclick = () => setView("sequence");
  $("seq-pick").onclick = (e) => {
    const b = e.target.closest("button[data-dev]");
    if (b) { S.seqDev = b.dataset.dev; writeHash(); render(); }
  };
  $("seq-run").onclick = () => { const r = seqRobot(); if (r) runHandshake(r.dev); };
  window.addEventListener("hashchange", readHash);
  $("sheet-bg").onclick = closeSheet;
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && S.selected) closeSheet(); });
  $("feed").onclick = (e) => { const li = e.target.closest("li[data-dev]"); if (li) select(li.dataset.dev); };
  let rt;
  window.addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(layout, 80); });
  layout();
  setInterval(render, 1000);
  setInterval(() => { if (S.mode === "live") sendLock("hello"); }, APP.broker.helloMs);
  $("lock-grab").onclick = () => sendLock("grab");
  window.addEventListener("pagehide", () => sendLock("bye"));
  if (typeof mqtt !== "undefined") connectBroker(); else { S.broker = "off"; render(); }
  if (new URLSearchParams(location.search).has("demo")) setMode("demo");
  readHash();
}
boot();
