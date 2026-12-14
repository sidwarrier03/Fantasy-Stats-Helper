import * as L from "../lib.js";

// #hl                 → your Huddle-hosted leagues, sign in, create or join
// #hl/<league>/<tab>  → a league (handled by hleague.js)
let showCreate = false;

export async function render(root, args = []) {
  if (args[0]) {
    const mod = await import("./hleague.js");
    return mod.render(root, args);
  }
  await L.loadMe();
  if (!L.auth.me) return renderAuth(root);
  const leagues = L.auth.leagues;
  root.innerHTML = `
    ${L.pageHead("Huddle Leagues", "Host your own fantasy league right here: draft, set lineups, make trades and play weekly matchups scored from real NFL stats, with every Huddle stat built in.",
      `<button class="btn primary" id="new-btn">${showCreate ? "Close" : "Create a league"}</button>`)}
    <div id="create"></div>
    <div class="grid g3">
      ${leagues.map((l) => `<a class="card league-card" href="#hl/${L.esc(l.id)}">
          <div class="eyebrow">${l.mode === "replay" ? `Replay · ${l.season} season` : `Live · ${l.season} season`}</div>
          <div style="font-weight:600;font-size:1.1rem">${L.esc(l.name)}</div>
          <div class="chips">${statusPill(l.status)}<span class="pill">${l.type === "dynasty" ? "Dynasty" : "Redraft"}</span>${l.sf ? `<span class="pill">Superflex</span>` : ""}</div>
          <div class="small muted">${l.team_name ? `Your team: ${L.esc(l.team_name)}` : "Commissioner"}</div></a>`).join("")
        || `<div class="card empty span2"><h2>No leagues yet</h2><p>Create one, or join a friend's league with the invite code they send you.</p></div>`}
      <section class="card">
        <h2>Join a league</h2>
        <p class="small muted">Ask the commissioner for the 6-character invite code.</p>
        <form id="join" style="display:grid;gap:8px">
          <input type="text" id="j-code" placeholder="Invite code" maxlength="8" style="text-transform:uppercase" required>
          <input type="text" id="j-team" placeholder="Your team name" maxlength="40">
          <button class="btn primary" type="submit">Join league</button>
          <div id="join-msg"></div>
        </form>
      </section>
    </div>
    ${inviteHelp()}`;
  root.querySelector("#new-btn").onclick = () => { showCreate = !showCreate; render(root, []); };
  if (showCreate) await renderCreate(root.querySelector("#create"));
  root.querySelector("#join").onsubmit = async (e) => {
    e.preventDefault();
    try {
      const r = await L.api("hl/join", {}, { code: root.querySelector("#j-code").value, team_name: root.querySelector("#j-team").value });
      await L.loadMe();
      location.hash = `#hl/${r.league.id}`;
    } catch (err) { root.querySelector("#join-msg").innerHTML = L.errorBox(err); }
  };
}

const statusPill = (s) => ({ pre_draft: `<span class="pill">Draft not started</span>`, drafting: `<span class="pill warn">Drafting now</span>`,
  in_season: `<span class="pill good">In season</span>`, complete: `<span class="pill">Season over</span>` }[s] || "");

function inviteHelp() {
  return `<details class="card how"><summary><h2 style="display:inline">Inviting league mates</h2></summary>
    <div style="display:grid;gap:8px;margin-top:10px;max-width:80ch">
      <p style="margin:0">Your league lives on the computer running Huddle, so league mates need to reach it.</p>
      <p style="margin:0"><b>Same Wi-Fi or home network:</b> start Huddle with <code>--host 0.0.0.0</code> (for example <code>python huddle.py --host 0.0.0.0</code>, or on Windows <code>"Start Huddle.bat" --host 0.0.0.0</code> from a Command Prompt in the Huddle folder) and share <code>http://&lt;this computer's IP address&gt;:8765</code>.</p>
      <p style="margin:0"><b>Over the internet:</b> use a free private network or tunnel such as Tailscale or Cloudflare Tunnel, which gives your league mates a link to this computer without opening your router.</p>
      <p style="margin:0">Each person creates their own account, then enters the league's invite code. Keep this computer on (and Huddle running) during the season so lineups lock and scores update on time.</p>
    </div></details>`;
}

// ------------------------------------------------------------------ sign in / sign up
function renderAuth(root) {
  root.innerHTML = `
    ${L.pageHead("Huddle Leagues", "Host your own fantasy league: draft, lineups, trades, waivers and weekly matchups scored from real NFL stats.")}
    <div class="grid g2">
      <section class="card"><h2>Sign in</h2>
        <form id="login" style="display:grid;gap:8px;margin-top:10px">
          <input type="text" id="l-user" placeholder="Username" autocomplete="username" required>
          <input type="password" id="l-pass" placeholder="Password" autocomplete="current-password" required>
          <button class="btn primary" type="submit">Sign in</button><div id="l-msg"></div>
        </form></section>
      <section class="card"><h2>Create an account</h2>
        ${!L.auth.accounts ? `<p class="small muted" style="margin:6px 0 0">This will be the first account, so it becomes Huddle's admin (the only one who can update data or quit Huddle). Create it on the computer running Huddle.</p>` : ""}
        <form id="signup" style="display:grid;gap:8px;margin-top:10px">
          <input type="text" id="s-user" placeholder="Username (letters, numbers, _)" autocomplete="username" required>
          <input type="text" id="s-name" placeholder="Display name" maxlength="40">
          <input type="password" id="s-pass" placeholder="Password (6+ characters)" autocomplete="new-password" required>
          <button class="btn" type="submit">Create account</button><div id="s-msg"></div>
        </form></section>
    </div>
    ${inviteHelp()}`;
  const done = async () => { await L.loadMe(); render(root, []); };
  root.querySelector("#login").onsubmit = async (e) => {
    e.preventDefault();
    try { await L.api("auth/login", {}, { username: root.querySelector("#l-user").value, password: root.querySelector("#l-pass").value }); await done(); }
    catch (err) { root.querySelector("#l-msg").innerHTML = L.errorBox(err); }
  };
  root.querySelector("#signup").onsubmit = async (e) => {
    e.preventDefault();
    try {
      await L.api("auth/signup", {}, { username: root.querySelector("#s-user").value, display_name: root.querySelector("#s-name").value, password: root.querySelector("#s-pass").value });
      await done();
    } catch (err) { root.querySelector("#s-msg").innerHTML = L.errorBox(err); }
  };
}

// ------------------------------------------------------------------ create a league
async function renderCreate(el) {
  const pre = await L.api("hl/presets");
  const SLOTS = ["QB", "RB", "WR", "TE", "FLEX", "SUPER_FLEX", "K", "DEF", "BN", "IR"];
  const label = { FLEX: "Flex (W/R/T)", SUPER_FLEX: "Superflex", BN: "Bench", IR: "IR" };
  const countsOf = (preset) => Object.fromEntries(SLOTS.map((s) => [s, pre.roster[preset].filter((x) => x === s).length]));
  const st = { counts: countsOf("standard") };
  const pastSeasons = pre.seasons.filter((s) => s !== pre.season);
  el.innerHTML = `<section class="card" style="margin-bottom:16px">
    <h2>Create a league</h2>
    <form id="cf" style="display:grid;gap:14px;margin-top:12px">
      <div class="grid g3" style="gap:12px">
        <label class="field">League name <input type="text" id="c-name" value="Huddle League" maxlength="60" required></label>
        <label class="field">Your team name <input type="text" id="c-team" value="${L.esc(L.auth.me.display_name)}'s Team" maxlength="40"></label>
        <label class="field">Teams <select id="c-teams">${[2, 4, 6, 8, 10, 12, 14, 16].map((n) => `<option ${n === 10 ? "selected" : ""}>${n}</option>`).join("")}</select></label>
      </div>
      <div class="grid g3" style="gap:12px">
        <label class="field">Season
          <select id="c-mode">
            <option value="live">Live: the ${pre.season} season, starting week ${pre.week}</option>
            ${pastSeasons.map((s) => `<option value="replay:${s}">Replay the ${s} season week by week</option>`).join("")}
          </select></label>
        <label class="field">Format <select id="c-type"><option value="redraft">Redraft</option><option value="dynasty">Dynasty</option></select></label>
        <label class="field">Scoring <select id="c-scoring"><option value="ppr">PPR</option><option value="half">Half PPR</option><option value="std">Standard</option></select></label>
      </div>
      <div class="grid g3" style="gap:12px">
        <label class="field">Playoff teams <select id="c-po">${[2, 4, 6, 8].map((n) => `<option ${n === 6 ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        <label class="field">Waivers <select id="c-waiver"><option value="rolling">Rolling priority</option><option value="faab">FAAB ($100 budget)</option></select></label>
        <label class="field">Roster <select id="c-roster">${Object.keys(pre.roster).map((k) => `<option value="${k}">${{ standard: "Standard", "3wr": "3 WR", superflex: "Superflex", nokdef: "No K or DEF" }[k] || k}</option>`).join("")}</select></label>
      </div>
      <details><summary class="small" style="cursor:pointer;color:var(--accent)">Customize roster spots and scoring</summary>
        <div style="display:grid;gap:12px;margin-top:10px">
          <div class="chips" id="c-slots"></div>
          <div class="grid g4" style="gap:10px">
            ${[["pass_td", "Passing TD"], ["pass_yd", "Points per passing yard"], ["pass_int", "Interception"], ["rec", "Reception"],
               ["bonus_rec_te", "TE premium (per catch)"], ["rush_yd", "Points per rushing yard"], ["rec_yd", "Points per receiving yard"], ["fum_lost", "Fumble lost"]]
              .map(([k, l]) => `<label class="field small">${l} <input type="number" step="any" data-score="${k}" placeholder="${pre.scoring.ppr[k] ?? 0}"></label>`).join("")}
          </div>
          <p class="small muted" style="margin:0">Leave a box empty to keep the preset value. Kicking and defense use Sleeper's standard scoring.</p>
        </div></details>
      <div class="toolbar"><button class="btn primary" type="submit">Create league</button><span class="small muted" id="c-note"></span></div>
      <div id="c-msg"></div>
    </form></section>`;
  const drawSlots = () => {
    el.querySelector("#c-slots").innerHTML = SLOTS.map((s) => `<label class="chip on" style="display:inline-flex;gap:6px;align-items:center">${label[s] || s}
      <input type="number" min="0" max="${s === "BN" ? 12 : 4}" value="${st.counts[s]}" data-slot="${s}" style="width:46px;padding:2px 4px"></label>`).join("");
    el.querySelectorAll("[data-slot]").forEach((i) => (i.oninput = () => { st.counts[i.dataset.slot] = Math.max(0, +i.value || 0); note(); }));
    note();
  };
  const note = () => {
    const starters = SLOTS.filter((s) => !["BN", "IR"].includes(s)).reduce((a, s) => a + st.counts[s], 0);
    el.querySelector("#c-note").textContent = `${starters} starters, ${starters + st.counts.BN}-round draft`;
  };
  el.querySelector("#c-roster").onchange = (e) => { st.counts = countsOf(e.target.value); drawSlots(); };
  drawSlots();
  el.querySelector("#cf").onsubmit = async (e) => {
    e.preventDefault();
    const [mode, season] = el.querySelector("#c-mode").value.split(":");
    const positions = SLOTS.flatMap((s) => Array(st.counts[s]).fill(s));
    const overrides = {};
    el.querySelectorAll("[data-score]").forEach((i) => { if (i.value !== "") overrides[i.dataset.score] = +i.value; });
    try {
      const r = await L.api("hl/create", {}, {
        name: el.querySelector("#c-name").value, team_name: el.querySelector("#c-team").value, teams: +el.querySelector("#c-teams").value,
        mode, season: season ? +season : undefined, type: el.querySelector("#c-type").value, scoring_preset: el.querySelector("#c-scoring").value,
        scoring_overrides: overrides, playoff_teams: +el.querySelector("#c-po").value, waiver_type: el.querySelector("#c-waiver").value,
        roster_positions: positions,
      });
      showCreate = false;
      await L.loadMe();
      location.hash = `#hl/${r.league.id}`;
    } catch (err) { el.querySelector("#c-msg").innerHTML = L.errorBox(err); }
  };
}
