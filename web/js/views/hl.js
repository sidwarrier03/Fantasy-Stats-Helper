import * as L from "../lib.js";

// #hl                 → your Huddle-hosted leagues, sign in, create or join
// #hl/<league>/<tab>  → a league (handled by hleague.js)
let showCreate = false;
let showImport = false;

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
      `<button class="btn" id="imp-btn">${showImport ? "Close import" : "Import from Sleeper"}</button><button class="btn primary" id="new-btn">${showCreate ? "Close" : "Create a league"}</button>`)}
    <div id="import"></div>
    <div id="create"></div>
    <div class="grid g3">
      ${leagues.map((l) => `<a class="card league-card" href="#hl/${L.esc(l.id)}">
          <div class="eyebrow">${l.mode === "replay" ? `Replay · ${l.season} season` : `Live · ${l.season} season`}</div>
          <div style="font-weight:600;font-size:1.1rem">${L.esc(l.name)}</div>
          <div class="chips">${statusPill(l.status)}<span class="pill">${l.type === "dynasty" ? "Dynasty" : "Redraft"}</span>${l.sf ? `<span class="pill">Superflex</span>` : ""}${l.imported ? `<span class="pill accent">From Sleeper</span>` : ""}</div>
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
  root.querySelector("#new-btn").onclick = () => { showCreate = !showCreate; showImport = false; render(root, []); };
  root.querySelector("#imp-btn").onclick = () => { showImport = !showImport; showCreate = false; render(root, []); };
  if (showCreate) await renderCreate(root.querySelector("#create"));
  if (showImport) renderImport(root.querySelector("#import"));
  const join = async (roster_id) => {
    const r = await L.api("hl/join", {}, { code: root.querySelector("#j-code").value, team_name: root.querySelector("#j-team").value, roster_id });
    await L.loadMe();
    location.hash = `#hl/${r.league.id}`;
  };
  root.querySelector("#join").onsubmit = async (e) => {
    e.preventDefault();
    const msg = root.querySelector("#join-msg");
    try {
      const inv = await L.api("hl/invite", { code: root.querySelector("#j-code").value.trim() });
      const free = inv.seats.filter((x) => x.kind !== "taken");
      if (inv.already_in || !inv.seats.some((x) => x.kind === "unclaimed")) return await join();
      // Imported leagues: everyone claims the team that was theirs on Sleeper.
      msg.innerHTML = `<div class="note" style="margin-top:6px"><b>${L.esc(inv.league.name)}</b>: which team is yours?
        <div class="list" style="margin-top:6px">${free.map((x) => `<button type="button" class="li clickable" data-claim="${x.roster_id}" style="text-align:left;width:100%;border:0;background:none;cursor:pointer">
          <div class="grow"><b>${L.esc(x.team_name)}</b><div class="small muted">${x.sleeper_owner ? `Sleeper: ${L.esc(x.sleeper_owner)} · ` : ""}${x.players} players</div></div><span class="pill accent">This is me</span></button>`).join("")}</div>
        <p class="small muted" style="margin:6px 0 0">Leave "Your team name" empty to keep the team's name.</p></div>`;
      msg.querySelectorAll("[data-claim]").forEach((b) => (b.onclick = () => join(+b.dataset.claim).catch((err) => { msg.innerHTML = L.errorBox(err); })));
    } catch (err) { msg.innerHTML = L.errorBox(err); }
  };
}

// ------------------------------------------------------------------ import from Sleeper
function renderImport(el) {
  const mine = L.settings.leagues || [];
  el.innerHTML = `<section class="card" style="margin-bottom:16px">
    <h2>Import a league from Sleeper</h2>
    <p class="small muted" style="margin:6px 0 10px;max-width:80ch">Bring a Sleeper league over with the same settings: scoring, roster spots, playoffs, waivers and FAAB, taxi and IR. You can mirror it exactly as it stands today (rosters, records, schedule and this week's lineups) and keep playing here, or copy just the settings for a fresh draft. Nothing changes on Sleeper.</p>
    <div class="toolbar">
      ${mine.length ? `<select id="i-pick"><option value="">Your Sleeper leagues…</option>${mine.map((l) => `<option value="${L.esc(l.id)}">${L.esc(l.name)}</option>`).join("")}</select><span class="muted small">or</span>` : ""}
      <input type="text" id="i-id" placeholder="Sleeper league ID" inputmode="numeric" style="width:210px">
      <button class="btn primary" id="i-go">Preview</button>
    </div>
    ${mine.length ? "" : `<p class="small muted" style="margin:8px 0 0">Tip: connect your Sleeper username on <a href="#leagues">My Leagues</a> to pick from your leagues. The league ID is the long number in the league's address on sleeper.com.</p>`}
    <div id="i-out" style="margin-top:12px"></div></section>`;
  el.querySelector("#i-pick")?.addEventListener("change", (e) => { el.querySelector("#i-id").value = e.target.value; if (e.target.value) preview(); });
  el.querySelector("#i-go").onclick = () => preview();
  async function preview() {
    const out = el.querySelector("#i-out");
    const id = el.querySelector("#i-id").value.trim();
    if (!id) return;
    out.innerHTML = L.loading("Reading the league from Sleeper");
    let pv;
    try { pv = await L.api("hl/import/preview", {}, { league_id: id, sleeper_username: L.settings.username || "" }); }
    catch (err) { out.innerHTML = L.errorBox(err); return; }
    const pre = await L.api("hl/presets");
    const sc = pv.scoring;
    out.innerHTML = `<div class="grid g2" style="gap:16px">
      <div><div class="eyebrow">${pv.season} · ${L.esc(pv.type)} · ${pv.teams} teams · ${L.esc(pv.status.replace("_", " "))}</div>
        <div style="font-size:1.2rem;font-weight:700">${L.esc(pv.name)}</div>
        <dl class="kv small" style="margin-top:8px">
          <dt>Scoring</dt><dd>${sc.rec ?? 0} per catch · ${sc.pass_td ?? 4}-pt passing TD${sc.bonus_rec_te ? ` · TE premium +${sc.bonus_rec_te}` : ""}</dd>
          <dt>Lineup</dt><dd>${pv.roster_positions.filter((x) => x !== "BN" && x !== "IR").map((x) => x.replace("SUPER_FLEX", "SF")).join(", ")} · ${pv.roster_positions.filter((x) => x === "BN").length} bench${pv.taxi ? ` · ${pv.taxi} taxi` : ""}</dd>
          <dt>Playoffs</dt><dd>${pv.playoffs.teams} teams from week ${pv.playoffs.start}${pv.playoffs.reseed ? ", re-seeded" : ""}</dd>
          <dt>Waivers</dt><dd>${L.esc(pv.waivers)}${pv.median ? " · median game every week" : ""}</dd>
        </dl>
        ${pv.warnings.map((w) => `<div class="note small" style="margin-top:6px">${L.esc(w)}</div>`).join("")}</div>
      <form id="i-form" style="display:grid;gap:10px">
        <label class="field">Which team is yours?
          <select id="i-mine">${pv.seats.map((x) => `<option value="${x.roster_id}" ${x.roster_id === pv.mine ? "selected" : ""}>${L.esc(x.team_name)} (${L.esc(x.owner)}, ${x.record})</option>`).join("")}</select></label>
        <label class="check"><input type="radio" name="i-what" value="mirror" ${pv.can_mirror ? "checked" : "disabled"}> <span><b>Mirror it as it is now</b>: rosters, records, schedule, lineups${pv.status === "post_season" ? ", the playoff bracket" : ""} and traded picks. Play continues here.</span></label>
        ${pv.can_mirror ? "" : `<div class="small muted" style="margin-left:24px">${L.esc(pv.mirror_note || "")}</div>`}
        <label class="check"><input type="radio" name="i-what" value="settings" ${pv.can_mirror ? "" : "checked"}> <span><b>Settings and teams only</b>, for a fresh draft:</span></label>
        <select id="i-mode" style="margin-left:24px">
          <option value="live">Live: the ${pre.season} season</option>
          ${pre.seasons.filter((s) => s !== pre.season).map((s) => `<option value="replay:${s}">Replay the ${s} season</option>`).join("")}
        </select>
        <div class="toolbar"><button class="btn primary" type="submit">Import league</button></div>
        <p class="small muted" style="margin:0">League mates join with the invite code and pick their own team. Until they do, Huddle sets those teams' lineups.</p>
        <div id="i-msg"></div>
      </form></div>`;
    out.querySelector("#i-form").onsubmit = async (e) => {
      e.preventDefault();
      const what = out.querySelector("[name=i-what]:checked")?.value || "settings";
      const [mode, season] = out.querySelector("#i-mode").value.split(":");
      const btn = out.querySelector("#i-form button[type=submit]");
      btn.disabled = true; btn.textContent = "Importing…";
      try {
        const r = await L.api("hl/import", {}, { league_id: id, what, mine: +out.querySelector("#i-mine").value, mode, season: season ? +season : undefined });
        showImport = false;
        await L.loadMe();
        L.toast("League imported");
        location.hash = `#hl/${r.league.id}`;
      } catch (err) { out.querySelector("#i-msg").innerHTML = L.errorBox(err); btn.disabled = false; btn.textContent = "Import league"; }
    };
  }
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
        <label class="field">Teams <select id="c-teams">${[4, 6, 8, 10, 12, 14, 16].map((n) => `<option ${n === 10 ? "selected" : ""}>${n}</option>`).join("")}</select></label>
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
        <label class="field">Playoff teams <select id="c-po">${[2, 3, 4, 5, 6, 7, 8, 10, 12].map((n) => `<option ${n === 6 ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        <label class="field">Waivers <select id="c-waiver"><option value="rolling">Rolling priority</option><option value="reverse">Reverse standings</option><option value="faab">FAAB ($100 budget)</option></select></label>
        <label class="field">Roster <select id="c-roster">${Object.keys(pre.roster).map((k) => `<option value="${k}">${{ standard: "Standard", "3wr": "3 WR", superflex: "Superflex", nokdef: "No K or DEF" }[k] || k}</option>`).join("")}</select></label>
      </div>
      <div class="grid g3" style="gap:12px">
        <label class="field">Playoff bracket <select id="c-seed"><option value="reseed">Re-seed each round</option><option value="fixed">Fixed bracket</option></select></label>
        <label class="check" style="align-self:end" title="Each week every team also plays the league median score, for a second win or loss"><input type="checkbox" id="c-median"> Median game every week</label>
        <span></span>
      </div>
      <div class="grid g3" style="gap:12px" id="c-dyn" hidden>
        <label class="field">Taxi squad spots <select id="c-taxi">${[0, 1, 2, 3, 4, 5].map((n) => `<option ${n === 3 ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        <label class="field">Rookie draft rounds (next seasons) <select id="c-rr">${[2, 3, 4, 5, 6].map((n) => `<option ${n === 4 ? "selected" : ""}>${n}</option>`).join("")}</select></label>
        <span></span>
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
  el.querySelector("#c-type").onchange = (e) => { el.querySelector("#c-dyn").hidden = e.target.value !== "dynasty"; };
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
        roster_positions: positions, playoff_seeding: el.querySelector("#c-seed").value, median: el.querySelector("#c-median").checked,
        taxi_slots: +el.querySelector("#c-taxi").value, rookie_rounds: +el.querySelector("#c-rr").value,
      });
      showCreate = false;
      await L.loadMe();
      location.hash = `#hl/${r.league.id}`;
    } catch (err) { el.querySelector("#c-msg").innerHTML = L.errorBox(err); }
  };
}
