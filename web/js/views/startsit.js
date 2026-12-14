import * as L from "../lib.js";

const st = { mode: null, league: null, roster: null, ids: [], slots: 1, example: false, init: false, strategy: "balanced" };
const SLOT_LABEL = { FLEX: "FLEX", SUPER_FLEX: "SFLEX", WRRB_FLEX: "W/R", REC_FLEX: "W/T" };
const STRATEGIES = [["balanced", "Most points"], ["safe", "Safe floor"], ["upside", "Chase ceiling"]];
const STRATEGY_NOTE = {
  balanced: "Ranking by expected points: the best choice most weeks.",
  safe: "Ranking by floor (a bad-but-realistic week, 20th percentile): use it when you're the favorite and just need to avoid a dud.",
  upside: "Ranking by ceiling (a great-but-realistic week, 80th percentile): use it when you're a big underdog and need a big week to win.",
};
let modelInfo = null;

export async function render(root) {
  if (!L.auth.me && L.auth.accounts === false) await L.loadMe();
  const connected = L.allLeagues().length > 0;
  st.mode ??= connected ? "team" : "compare";
  root.innerHTML = `
    ${L.pageHead("Start / Sit", st.mode === "team"
      ? "Imports your roster from Sleeper, scores every player with your league's exact settings, and builds your best lineup for the week."
      : `Head-to-head lineup calls in ${L.esc(L.scoringLabel())}.`,
      `${L.seg("ssmode", [["team", "My Sleeper team"], ["compare", "Compare players"]], st.mode)}`)}
    <div class="toolbar">${L.seg("strategy", STRATEGIES, st.strategy)}<span class="small muted">${STRATEGY_NOTE[st.strategy]}</span></div>
    <div id="ss-body" style="display:grid;gap:16px">${L.loading()}</div>
    <div id="ss-how"></div>`;
  L.onSeg(root, {
    ssmode: (v) => { st.mode = v; render(root); },
    strategy: (v) => { st.strategy = v; render(root); },
  });
  const body = root.querySelector("#ss-body");
  if (st.mode === "team") await renderTeam(body, root);
  else await renderCompare(body);
  renderHow(root.querySelector("#ss-how"));
}

// ------------------------------------------------------------------ shared bits
const pctTxt = (v) => (v == null ? "–" : `${Math.round(v * 100)}%`);

function rangeBar(p, max) {
  if (!p || p.ceiling == null || !max) return "–";
  const x = (v) => Math.max(0, Math.min(100, (100 * v) / max));
  return `<div class="range" title="Floor ${L.n(p.floor)} · expected ${L.n(p.score)} · ceiling ${L.n(p.ceiling)}">
    <i style="left:${x(p.floor)}%;width:${Math.max(1, x(p.ceiling) - x(p.floor))}%"></i><b style="left:${x(p.score)}%"></b></div>
    <div class="range-l small muted"><span>${L.n(p.floor)}</span><span>${L.n(p.ceiling)}</span></div>`;
}

function boomBust(p) {
  if (!p || p.boom == null) return "–";
  return `<span class="pill good" title="Chance of a top-6 QB/TE or top-12 RB/WR week">Boom ${pctTxt(p.boom)}</span>
    <span class="pill bad" title="Chance of finishing outside the top 18 QB/TE or top 36 RB/WR (or not playing)">Bust ${pctTxt(p.bust)}</span>`;
}

function wxPill(p) {
  const w = p?.weather;
  if (!w || !w.exposed || !w.source) return "";
  const bits = [];
  if ((w.wind || 0) >= 15) bits.push(`${Math.round(w.wind)} mph wind`);
  if (w.snow) bits.push("snow");
  else if (w.rain) bits.push(w.precip_prob != null ? `${Math.round(w.precip_prob)}% rain` : "rain");
  if (w.temp != null && w.temp <= 25) bits.push(`${Math.round(w.temp)}°F`);
  if (!bits.length) return "";
  const eff = w.effect ? ` ${w.effect > 0 ? "+" : "−"}${Math.abs(Math.round(w.effect * 100))}%` : "";
  return `<span class="pill warn" title="${w.source === "forecast" ? "Kickoff forecast" : "Game-day weather"}">${bits.join(", ")}${eff}</span>`;
}

function matchup(p) {
  if (!p) return "";
  if (!p.opp) return `<span class="pill bad">Bye</span>`;
  const line = `${p.home === false ? "@" : "vs"} ${L.esc(p.opp)}`;
  return `<div>${line} ${p.opp_rank ? L.matchupPill(p.opp_rank) : ""}</div>
    <div class="small muted">${p.implied ? `${p.pos === "DEF" ? "Opp" : "Team"} total ${L.n(p.implied)}` : ""} ${wxPill(p)}</div>
    ${p.actual != null ? `<div class="small muted">scored ${L.n(p.actual)}</div>` : ""}`;
}

function playerBlock(p) {
  if (!p) return `<span class="muted">Nobody available</span>`;
  return `<div class="pcell">${L.avatar(p.id, p.name)}<div style="min-width:0">
    <div class="nm"><a href="#player/${L.esc(p.id)}">${L.esc(p.name)}</a> ${L.injTag(p.inj)}</div>
    <details class="why"><summary>${L.posTag(p.pos)} ${L.esc(p.team || "FA")} · why</summary><ul>${p.reasons.map((r) => `<li>${L.esc(r)}</li>`).join("")}</ul></details>
  </div></div>`;
}

// ------------------------------------------------------------------ my Sleeper team
async function renderTeam(body, root) {
  const leagues = L.allLeagues();  // Sleeper leagues + your live Huddle-hosted leagues
  if (!leagues.length) {
    body.innerHTML = `<section class="card empty">
      <h2>Import your team from Sleeper</h2>
      <p>Enter your Sleeper username. Huddle reads your leagues (it never changes anything in Sleeper).</p>
      <form id="connect" class="toolbar" style="justify-content:center">
        <input type="text" id="ss-username" placeholder="your_sleeper_name" autocomplete="off" value="${L.esc(L.settings.username)}" style="width:220px">
        <button class="btn primary" type="submit">Import my team</button>
      </form><div id="connect-msg"></div></section>`;
    body.querySelector("#connect").onsubmit = async (e) => {
      e.preventDefault();
      const name = body.querySelector("#ss-username").value.trim();
      if (!name) return;
      body.querySelector("#connect-msg").innerHTML = L.loading("Finding your leagues");
      try {
        const d = await L.api("sleeper/leagues", { username: name });
        if (!d.leagues.length) throw new Error(`No ${d.season} leagues found for ${name}.`);
        L.setSetting({ username: name, userId: d.user.id, leagues: d.leagues.map((l) => ({ id: l.id, name: l.name, type: l.type, sf: l.sf })) }, { silent: true });
        window.dispatchEvent(new Event("huddle:leagues"));
        render(root);
      } catch (err) { body.querySelector("#connect-msg").innerHTML = L.errorBox(err); }
    };
    return;
  }

  if (!leagues.some((l) => l.id === st.league)) st.league = L.settings.ssLeague && leagues.some((l) => l.id === L.settings.ssLeague) ? L.settings.ssLeague : leagues[0].id;
  const hostedLeague = leagues.find((l) => l.id === st.league)?.hosted;
  const owner = hostedLeague ? L.auth.me?.user_id : L.settings.userId;
  const d = await L.api("startsit/team", { league: st.league, roster: st.roster || "", owner: owner || "", username: hostedLeague ? "" : (L.settings.username || ""), strategy: st.strategy, scoring: "", fmt: "", qb: "" });
  const P = Object.fromEntries(d.players.map((p) => [p.id, p]));
  const recIds = new Set(d.rows.map((r) => r.rec).filter(Boolean));
  const gain = d.totals.rec_score - d.totals.cur_score;
  const maxC = Math.max(1, ...d.players.map((p) => p.ceiling || 0));

  // Turn slot changes into readable swaps: "Start X over Y".
  const swaps = [];
  const benched = new Set(d.changes.bench);
  d.rows.filter((r) => r.state === "start").forEach((r) => {
    const out = r.cur && !recIds.has(r.cur) ? r.cur : [...benched].find((b) => P[b] && slotFits(r.slot, P[b].pos)) || null;
    if (out) benched.delete(out);
    swaps.push({ in: r.rec, out, slot: r.slot });
  });
  benched.forEach((b) => swaps.push({ in: null, out: b }));
  const scoring = `${d.league.ppr === 1 ? "PPR" : d.league.ppr === 0.5 ? "Half PPR" : d.league.ppr ? `${d.league.ppr} PPR` : "Standard"}${d.league.te_prem ? `, TE +${d.league.te_prem}` : ""}${d.league.pass_td && d.league.pass_td !== 4 ? `, ${d.league.pass_td}-pt pass TD` : ""}`;
  const swapDelta = (a, b) => {
    const k = { balanced: ["score", "expected"], safe: ["floor", "floor"], upside: ["ceiling", "ceiling"] }[st.strategy];
    return `${L.signed(a[k[0]] - b[k[0]], 1)} ${k[1]}`;
  };

  body.innerHTML = `
    <section class="card">
      <div class="toolbar">
        <label class="check">League <select id="ss-league">${leagues.map((l) => `<option value="${L.esc(l.id)}" ${l.id === st.league ? "selected" : ""}>${L.esc(l.name)}</option>`).join("")}</select></label>
        <label class="check">Team <select id="ss-roster">${d.teams.map((t) => `<option value="${t.roster_id}" ${t.roster_id === d.team.roster_id ? "selected" : ""}>${L.esc(t.name)}${t.mine ? " (you)" : ""}</option>`).join("")}</select></label>
        <span class="grow"></span>
        <span class="small muted">Week ${d.week} · ${L.esc(scoring)} scoring from this league</span>
        <button class="btn sm" id="ss-refresh" title="Reload your lineup from Sleeper">Reload</button>
      </div>
      ${!d.found_me && !st.roster ? `<div class="note" style="margin-top:12px">Couldn't find your team in this league, so this shows ${L.esc(d.team.name)}. Pick a team above.</div>` : ""}
    </section>

    <section class="card">
      <div class="card-head">
        <div><div class="eyebrow">${d.team.mine ? "Your lineup" : `${L.esc(d.team.owner)}'s lineup`} · week ${d.week}</div>
          <h2 style="font-size:1.35rem;margin-top:4px">${swaps.length ? `${swaps.length} change${swaps.length === 1 ? "" : "s"} recommended` : "Your lineup is already set right"}</h2></div>
        <div class="toolbar">
          <div class="stat-tile"><span class="l">Huddle lineup</span><span class="v">${L.n(d.totals.rec_score)}</span><span class="small muted">expected · range ${L.n(d.totals.rec_floor, 0)}–${L.n(d.totals.rec_ceiling, 0)}</span></div>
          <div class="stat-tile"><span class="l">Set in Sleeper</span><span class="v">${L.n(d.totals.cur_score)}</span><span class="small ${gain > 0.05 ? "up" : "muted"}">${gain > 0.05 ? `${L.signed(gain, 1)} with changes` : "expected"}</span></div>
        </div>
      </div>
      ${swaps.length ? `<div class="list">${swaps.map((s) => `<div class="li swap">
          ${s.in ? `<span class="pill good">Start</span>${miniPlayer(P[s.in])}` : ""}
          ${s.in && s.out ? `<span class="muted small">over</span>` : ""}
          ${s.out ? `${!s.in ? `<span class="pill bad">Bench</span>` : ""}${miniPlayer(P[s.out], true)}` : `${s.in ? `<span class="muted small">in your empty ${L.esc(SLOT_LABEL[s.slot] || s.slot)} spot</span>` : ""}`}
          <span class="grow"></span>
          ${s.in && s.out ? `<span class="small up">${swapDelta(P[s.in], P[s.out])}</span>` : ""}
        </div>`).join("")}</div>
        <p class="small muted" style="margin:8px 0 0">Make these swaps in the Sleeper app; Huddle can only read your league.</p>` : ""}
      ${d.changes.empty ? `<div class="error-box" style="margin-top:10px">You have ${d.changes.empty} empty starting spot${d.changes.empty === 1 ? "" : "s"} in Sleeper.</div>` : ""}
    </section>

    <section class="card">
      <div class="card-head"><h2>Best lineup</h2><span class="sub">${{ balanced: "Starters chosen by expected points", safe: "Starters chosen by floor", upside: "Starters chosen by ceiling" }[st.strategy]}</span></div>
      <div class="table-wrap"><table class="data ss-table"><thead><tr>
        <th>Slot</th><th>Huddle lineup</th><th>Matchup</th><th class="n">Sleeper</th><th class="n">Huddle</th><th style="min-width:120px">Range</th><th>Boom / bust</th><th>Set in Sleeper now</th><th></th></tr></thead>
        <tbody>${d.rows.map((r) => lineupRow(r, P, maxC)).join("")}</tbody></table></div>
      ${d.unsupported.length ? `<p class="small muted" style="margin:10px 0 0">${L.esc(d.unsupported.join(", "))} spot${d.unsupported.length === 1 ? " isn't" : "s aren't"} scored by Huddle (individual defensive players), so set ${d.unsupported.length === 1 ? "it" : "them"} in Sleeper yourself.</p>` : ""}
    </section>

    <section class="card">
      <div class="card-head"><h2>Bench</h2><span class="sub">Everyone else who can play this week</span></div>
      <div class="table-wrap"><table class="data ss-table"><thead><tr>
        <th>Player</th><th>Matchup</th><th class="n">Sleeper</th><th class="n">Huddle</th><th style="min-width:120px">Range</th><th>Boom / bust</th><th></th></tr></thead>
        <tbody>${d.players.filter((p) => !recIds.has(p.id)).map((p) => `<tr>
          <td>${playerBlock(p)}</td><td>${matchup(p)}</td><td class="n">${L.n(p.proj)}</td><td class="n"><b>${L.n(p.score)}</b></td>
          <td>${rangeBar(p, maxC)}</td><td>${boomBust(p)}</td>
          <td>${p.locked ? `<span class="pill">Game started</span>` : p.starting ? `<span class="pill bad">Starting now · bench him</span>` : ""}</td></tr>`).join("")
          || `<tr><td colspan="7" class="muted">No bench players.</td></tr>`}</tbody></table></div>
      <p class="small muted" style="margin:10px 0 0">"Sleeper" is Sleeper's projection; "Huddle" is Huddle's expected points after usage, matchup, Vegas, weather and injury risk. Players whose game has kicked off are locked where they are. See "How Huddle makes these calls" below.</p>
    </section>`;

  body.querySelector("#ss-league").onchange = (e) => {
    st.league = e.target.value; st.roster = null;
    L.setSetting({ ssLeague: st.league }, { silent: true });
    render(root);
  };
  body.querySelector("#ss-roster").onchange = (e) => {
    const t = d.teams.find((x) => String(x.roster_id) === e.target.value);
    st.roster = t && !t.mine ? e.target.value : null;
    render(root);
  };
  body.querySelector("#ss-refresh").onclick = () => render(root);
}

const slotFits = (slot, pos) => ({ FLEX: ["RB", "WR", "TE"], WRRB_FLEX: ["RB", "WR"], REC_FLEX: ["WR", "TE"], SUPER_FLEX: ["QB", "RB", "WR", "TE"] }[slot] || [slot]).includes(pos);

function miniPlayer(p, muted = false) {
  if (!p) return "";
  return `<span class="pcell" style="gap:7px">${L.avatar(p.id, p.name)}<span style="${muted ? "color:var(--muted)" : ""}"><a href="#player/${L.esc(p.id)}">${L.esc(p.name)}</a> <span class="small muted">${L.esc(p.pos)} · ${L.n(p.score)}</span></span></span>`;
}

function lineupRow(r, P, maxC) {
  const p = P[r.rec];
  const cur = r.cur ? P[r.cur] : null;
  const pill = {
    keep: `<span class="pill">No change</span>`,
    locked: `<span class="pill" title="This player's game has started, so his spot is locked in Sleeper">Locked</span>`,
    start: `<span class="pill good">Start</span>`,
    move: `<span class="pill accent" title="Already starting, but in a different spot">Move here</span>`,
    empty: `<span class="pill bad">Empty</span>`,
  }[r.state];
  return `<tr>
    <td><span class="slot-tag">${L.esc(SLOT_LABEL[r.slot] || r.slot)}</span></td>
    <td>${playerBlock(p)}</td>
    <td>${matchup(p)}</td>
    <td class="n">${L.n(p?.proj)}</td><td class="n"><b>${L.n(p?.score)}</b></td>
    <td>${rangeBar(p, maxC)}</td><td>${boomBust(p)}</td>
    <td>${r.cur === r.rec ? `<span class="muted small">Same</span>` : cur ? `<span class="small">${L.esc(cur.name)} <span class="muted">${L.n(cur.score)}</span></span>` : r.cur ? `<span class="small muted">Player not on active roster</span>` : `<span class="small" style="color:var(--bad)">Empty</span>`}</td>
    <td>${pill}</td></tr>`;
}

// ------------------------------------------------------------------ compare players
async function renderCompare(body) {
  const idx = await L.loadIndex();
  if (!st.init && !st.ids.length) {
    const wrs = idx.filter((p) => p.pos === "WR").sort((a, b) => b.redraft_1qb - a.redraft_1qb);
    st.ids = [wrs[20], wrs[22], wrs[25]].filter(Boolean).map((p) => p.id);
    st.example = true;
  }
  st.init = true;
  const d = st.ids.length ? await L.api("startsit", { ids: st.ids.join(","), strategy: st.strategy }) : { players: [], week: "" };
  const maxC = Math.max(1, ...d.players.map((p) => p.ceiling || 0));
  const key = { balanced: "score", safe: "floor", upside: "ceiling" }[st.strategy];

  body.innerHTML = `
    ${st.example ? `<div class="note">Example comparison. Remove these and add the players you are deciding between.</div>` : ""}
    <section class="card">
      <div class="toolbar">
        <div class="picker" id="add" style="width:300px"><input type="search" placeholder="Add a player you're deciding on…"></div>
        <label class="check">Starting spots <input type="number" id="slots" min="1" max="6" value="${st.slots}" style="width:58px"></label>
        <span class="grow"></span>
        <span class="small muted">Week ${d.week}</span>
        ${st.ids.length ? `<button class="btn" id="clear">Clear</button>` : ""}
      </div>
    </section>
    <div style="display:grid;gap:10px">
      ${d.players.map((p, i) => {
        const start = i < st.slots && (p[key] || 0) > 0;
        return `<div class="ss-card ${start ? "start" : ""}">
          <div style="display:grid;gap:8px;justify-items:center">${L.avatar(p.id, p.name, "")}<span class="pill ${start ? "good" : "bad"}">${start ? "Start" : "Sit"}</span></div>
          <div style="min-width:0">
            <div style="font-weight:600;font-size:1.02rem"><a href="#player/${p.id}">${L.esc(p.name)}</a> ${L.injTag(p.inj)}</div>
            <div class="small muted">${L.posTag(p.pos)} ${L.esc(p.team || "FA")} ${p.opp ? `${p.home === false ? "@" : "vs"} ${L.esc(p.opp)}` : "· no game"} ${p.opp_rank ? `· matchup ${L.matchupPill(p.opp_rank)}` : ""} ${wxPill(p)}</div>
            <ul>${p.reasons.map((r) => `<li>${L.esc(r)}</li>`).join("")}</ul>
          </div>
          <div class="ss-score"><div class="v">${L.n(p.score)}</div><div class="small muted">expected · Sleeper ${L.n(p.proj)}</div>
            <div style="width:150px;margin:8px 0 0 auto">${rangeBar(p, maxC)}</div>
            <div style="margin-top:6px">${boomBust(p)}</div>
            ${p.actual != null ? `<div class="small" style="margin-top:6px">Scored <b>${L.n(p.actual)}</b></div>` : ""}
            <button class="btn ghost sm" data-rm="${p.id}" style="margin-top:6px">Remove</button></div>
        </div>`;
      }).join("") || `<div class="card empty">Add two or more players to compare this week's options.</div>`}
    </div>`;

  L.attachPicker(body.querySelector("#add"), {
    filter: (p) => p.pos !== "PICK" && !st.ids.includes(p.id),
    onPick: (p) => { if (st.example) { st.ids = []; st.example = false; } st.ids.push(p.id); renderCompare(body); },
  });
  body.querySelector("#slots").onchange = (e) => { st.slots = Math.max(1, +e.target.value || 1); renderCompare(body); };
  body.querySelector("#clear")?.addEventListener("click", () => { st.ids = []; st.example = false; renderCompare(body); });
  body.querySelectorAll("[data-rm]").forEach((b) => (b.onclick = () => { st.ids = st.ids.filter((x) => x !== b.dataset.rm); st.example = false; renderCompare(body); }));
}

// ------------------------------------------------------------------ how it works
async function renderHow(el) {
  try { modelInfo ??= await L.api("model"); } catch { return; }
  if (!modelInfo.ready) {
    el.innerHTML = `<p class="small muted">Huddle tunes its Start/Sit model after the first data update. Until then it uses a simple blend of projection and recent form.</p>`;
    return;
  }
  const m = modelInfo.metrics || {};
  const row = (label, k, hl) => `<tr${hl ? ' class="mine"' : ""}><td>${label}</td><td class="n">${pctTxt(m.pairs?.[k])}</td><td class="n">${pctTxt(m.close_pairs?.[k])}</td><td class="n">${L.n(m.mae?.[k], 2)}</td></tr>`;
  const POS = ["QB", "RB", "WR", "TE", "K", "DEF"];
  const sPct = (x) => { const r = Math.round(x * 100); return r === 0 ? "0%" : `${r > 0 ? "+" : "−"}${Math.abs(r)}%`; };
  const wxCell = (w) => (w && w.n ? `<span class="${Math.round((w.mult - 1) * 100) < 0 ? "down" : Math.round((w.mult - 1) * 100) > 0 ? "up" : ""}">${sPct(w.mult - 1)}</span> <span class="muted small">(${sPct(w.raw - 1)} raw, ${w.n})</span>` : "–");
  const fmtW = (v) => (v == null ? "–" : Math.abs(v) < 0.005 ? "0.00" : v.toFixed(2));
  el.innerHTML = `<details class="card how"><summary><h2 style="display:inline">How Huddle makes these calls</h2> <span class="small muted">· tuned on ${modelInfo.seasons?.join(", ")} · updated ${L.timeAgo(modelInfo.fitted_at)}</span></summary>
    <div style="display:grid;gap:18px;margin-top:14px">
      <p style="margin:0;max-width:80ch">Each player's expected points combine <b>Sleeper's projection</b>, his <b>recent scoring</b> (last 3 and last 8 games), and his <b>recent usage</b>. Usage means the points his targets, carries, red-zone looks and air yards would normally produce. That total is then adjusted for the <b>opponent</b> (points allowed to his position over its last 12 games), <b>Vegas</b> (his team's implied points), <b>weather</b> at kickoff, and <b>injury risk</b>. How much each piece counts was tuned on every past week since ${modelInfo.seasons?.[0]}, using only information available before each game.</p>
      <div><h3>How well it picks</h3>
        <p class="small muted" style="margin:4px 0 8px">Tested on the ${L.esc(m.holdout || "")}: games the model was not tuned on (${L.int(m.n)} player-games, ${L.int(m.n_pairs)} same-position head-to-heads).</p>
        <div class="table-wrap"><table class="data"><thead><tr><th>Method</th><th class="n" title="Share of same-position pairs where it picked the player who scored more">Picks the higher scorer</th><th class="n" title="Pairs whose Sleeper projections were within 2.5 points">On close calls</th><th class="n" title="Average miss, in points">Avg miss (pts)</th></tr></thead>
        <tbody>${row("Sleeper projection alone", "sleeper")}${row("Huddle's previous formula", "old")}${row("Huddle model (now)", "huddle", true)}</tbody></table></div>
        <p class="small muted" style="margin:8px 0 0">Week-to-week football is noisy: even perfect information wouldn't get close calls much past 60%. The model's job is to win the edges and to flag risk (range, boom/bust, weather) that a single projection hides.</p></div>
      <div><h3>Weather effects it measured</h3>
        <p class="small muted" style="margin:4px 0 8px">How players at each position scored versus their projection in past outdoor games with each condition. The adjustment Huddle applies is pulled toward zero when the sample is small. Domes and closed roofs are ignored; retractable roofs are assumed closed in bad weather.</p>
        <div class="table-wrap"><table class="data"><thead><tr><th>Position</th><th>Wind 15+ mph</th><th>Rain or snow</th><th>25°F or colder</th></tr></thead>
        <tbody>${POS.map((p) => { const w = modelInfo.positions[p]?.weather || {}; return `<tr><td>${L.posTag(p)}</td><td>${wxCell(w.wind)}</td><td>${wxCell(w.precip)}</td><td>${wxCell(w.cold)}</td></tr>`; }).join("")}</tbody></table></div></div>
      <div><h3>Boom and bust</h3>
        <p class="small muted" style="margin:4px 0 8px">Each player gets a range of outcomes built from how real results scattered around predictions in the past, widened or narrowed by his own week-to-week volatility. Boom = a top-6 QB/TE or top-12 RB/WR week; bust = outside the top 18 QB/TE or top 36 RB/WR, or not playing. Thresholds below are in PPR. Injury risk assumes Questionable players play ${pctTxt(modelInfo.p_play?.Questionable)} of the time and Doubtful ${pctTxt(modelInfo.p_play?.Doubtful)}.</p>
        <div class="table-wrap"><table class="data"><thead><tr><th>Position</th><th class="n">Boom at</th><th class="n">Bust below</th></tr></thead>
        <tbody>${POS.map((p) => { const t = modelInfo.positions[p]?.thresholds || {}; return `<tr><td>${L.posTag(p)}</td><td class="n">${L.n(t.boom)}</td><td class="n">${L.n(t.bust)}</td></tr>`; }).join("")}</tbody></table></div>
        ${m.boom_calibration?.length ? `<p class="small muted" style="margin:8px 0 4px">Calibration on the test season: when Huddle said…</p>
        <div class="table-wrap"><table class="data"><thead><tr><th>Boom chance</th><th class="n">Huddle said</th><th class="n">Actually boomed</th><th class="n">Player-games</th></tr></thead>
        <tbody>${m.boom_calibration.map((b) => `<tr><td>${b.bucket}</td><td class="n">${pctTxt(b.predicted)}</td><td class="n">${pctTxt(b.actual)}</td><td class="n">${L.int(b.n)}</td></tr>`).join("")}</tbody></table></div>` : ""}</div>
      <div><h3>What each position leans on</h3>
        <p class="small muted" style="margin:4px 0 8px">Tuned weights: points added per point of each input. Matchup and Vegas powers: 0 = ignored, 1 = fully proportional.</p>
        <div class="table-wrap"><table class="data"><thead><tr><th>Position</th><th class="n">Sleeper proj</th><th class="n">Last 3</th><th class="n">Last 8</th><th class="n">Usage</th><th class="n">Matchup</th><th class="n">Vegas</th><th class="n">Player-games</th></tr></thead>
        <tbody>${POS.map((p) => { const x = modelInfo.positions[p] || {}; const w = x.weights || {}; return `<tr><td>${L.posTag(p)}</td><td class="n">${fmtW(w.proj)}</td><td class="n">${fmtW(w.l3)}</td><td class="n">${fmtW(w.l8)}</td><td class="n">${fmtW(w.xfp3)}</td><td class="n">${fmtW(x.matchup_power)}</td><td class="n">${fmtW(x.vegas_power)}</td><td class="n">${L.int(x.n)}</td></tr>`; }).join("")}</tbody></table></div></div>
    </div></details>`;
}
