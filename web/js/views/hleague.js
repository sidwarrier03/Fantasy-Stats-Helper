import * as L from "../lib.js";

// One Huddle-hosted league: #hl/<id>/<tab>/<extra...>
const TABS = [["home", "Home"], ["matchup", "Matchup"], ["team", "Team"], ["players", "Players"], ["trades", "Trades"],
  ["tournament", "Tournament"], ["draft", "Draft"], ["activity", "Activity"], ["settings", "Settings"]];
let timer = null;

export function stopPolling() { clearTimeout(timer); timer = null; }

export async function render(root, args) {
  stopPolling();
  const [lid, tab = "home", ...extra] = args;
  if (!L.auth.me) await L.loadMe();
  if (!L.auth.me) { location.hash = "#hl"; return; }
  const home = await L.api("hl/league", { id: lid });
  const lg = home.league;
  const tabs = TABS.filter(([k]) => k !== "settings" || home.commissioner);
  const weekLabel = lg.status === "complete" ? "Season over" : lg.status === "in_season"
    ? `Week ${home.week}${lg.playoff_weeks.includes(home.week) ? " · playoffs" : ""}` : (lg.status === "drafting" ? "Drafting" : "Before the draft");
  root.innerHTML = `
    <section class="hero" style="padding:16px 20px">
      <div><div class="eyebrow">${lg.mode === "replay" ? `Replay of the ${lg.season} season` : `Live · ${lg.season} season`} · ${lg.teams} teams · ${lg.dynasty ? "Dynasty" : "Redraft"}${lg.faab ? " · FAAB" : ""}</div>
        <div class="big" style="font-size:1.7rem">${L.esc(lg.name)}</div>
        <div class="muted">${weekLabel}${home.me ? ` · ${L.esc(home.me.team_name)}` : ""}${home.champion ? ` · Champion: <b>${L.esc(home.champion)}</b>` : ""}</div></div>
      <div class="toolbar">
        ${home.commissioner && lg.mode === "replay" && lg.status === "in_season" ? `<button class="btn primary" id="advance" title="Play this week's games and move to the next week">Play week ${home.week} ▸</button>` : ""}
        ${lg.status === "pre_draft" && home.commissioner ? `<a class="btn primary" href="#hl/${lid}/draft">Start the draft</a>` : ""}
        ${lg.status === "drafting" ? `<a class="btn primary" href="#hl/${lid}/draft">${home.draft.my_turn ? "You're on the clock!" : "Go to the draft room"}</a>` : ""}
      </div>
    </section>
    <nav class="tabs">${tabs.map(([k, l]) => `<a class="tab ${k === tab ? "on" : ""}" href="#hl/${lid}/${k}">${l}</a>`).join("")}</nav>
    <div id="hl-body" style="display:grid;gap:16px">${L.loading()}</div>`;
  root.querySelector("#advance")?.addEventListener("click", async (e) => {
    e.target.disabled = true;
    e.target.textContent = "Playing…";
    try { await L.api("hl/advance", {}, { id: lid }); L.toast(`Week ${home.week} is in the books`); render(root, args); }
    catch (err) { L.toast(err.message); e.target.disabled = false; }
  });
  const body = root.querySelector("#hl-body");
  const ctx = { lid, home, lg, root, args, rerender: () => render(root, args), body };
  try {
    if (tab === "home") renderHome(body, ctx);
    else if (tab === "matchup") await renderMatchup(body, ctx, extra);
    else if (tab === "team") await (await import("./hl_team.js")).render(body, ctx, extra);
    else if (tab === "players") await (await import("./hl_players.js")).render(body, ctx, extra);
    else if (tab === "trades") await (await import("./hl_trades.js")).render(body, ctx, extra);
    else if (tab === "draft") await (await import("./hl_draft.js")).render(body, ctx, (fn, ms) => { stopPolling(); timer = setTimeout(fn, ms); });
    else if (tab === "activity") await renderActivity(body, ctx);
    else if (tab === "tournament") await renderTournament(body, ctx);
    else if (tab === "settings") await renderSettings(body, ctx);
  } catch (e) { body.innerHTML = L.errorBox(e); }
  // Live leagues: scores on Home and Matchup refresh by themselves while games are on.
  const liveTab = lg.mode === "live" && lg.status === "in_season" && (tab === "home" || tab === "matchup" || tab === "tournament");
  L.onLive(liveTab ? async () => {
    if (!body.isConnected) return;
    if (tab === "matchup") return renderMatchup(body, ctx, extra);
    if (tab === "tournament") return renderTournament(body, ctx);
    const fresh = await L.api("hl/league", { id: lid });
    if (body.isConnected) renderHome(body, { ...ctx, home: fresh });
  } : null);
}

// ------------------------------------------------------------------ shared
export function txnLine(t) {
  const names = (xs) => xs.map((x) => `<a href="#player/${L.esc(x.id)}">${L.esc(x.name)}</a>${x.pos ? ` <span class="muted small">${L.esc(x.pos)}</span>` : ""}`).join(", ");
  const who = t.rosters.map((r) => `<b>${L.esc(r.team_name)}</b>`);
  const pill = { complete: "", failed: `<span class="pill bad">Failed</span>`, rejected: `<span class="pill bad">Rejected</span>`,
    cancelled: `<span class="pill">Cancelled</span>`, pending: `<span class="pill warn">Pending</span>`, proposed: `<span class="pill warn">Offered</span>` }[t.status] || "";
  let text;
  if (t.type === "trade") {
    const a = t.rosters[0], b = t.rosters[1] || {};
    const toA = t.adds.filter((x) => x.team_name === a.team_name), toB = t.adds.filter((x) => x.team_name === b.team_name);
    text = `${who[0]} traded ${names(toB) || "nothing"} to ${who[1]} for ${names(toA) || "nothing"}`;
  } else if (t.type === "waiver") {
    text = `${who[0]} claimed ${names(t.adds)}${t.drops.length ? `, dropped ${names(t.drops)}` : ""}${t.bid ? ` ($${t.bid})` : ""}`;
  } else {
    text = `${who[0]} ${t.adds.length ? `added ${names(t.adds)}` : ""}${t.adds.length && t.drops.length ? ", " : ""}${t.drops.length ? `dropped ${names(t.drops)}` : ""}`;
  }
  return `<div class="li"><span class="pill ${t.type === "trade" ? "accent" : ""}">${{ trade: "Trade", waiver: "Waiver", free_agent: "Free agent" }[t.type] || t.type}</span>
    <div class="grow small">${text} ${pill}${t.notes ? ` <span class="muted">${L.esc(t.notes)}</span>` : ""}</div><span class="small muted">Wk ${t.week}</span></div>`;
}

// ------------------------------------------------------------------ home
function renderHome(body, { lid, home, lg }) {
  const scoreboard = home.matchups.map((m) => {
    const [a, b] = m.teams;
    if (!b) return "";
    const show = (x) => (home.points_visible ? L.n(x.points) : "–");
    return `<a class="li clickable" href="#hl/${lid}/matchup/${home.shown_week}/${a.roster_id}" style="display:grid;grid-template-columns:1fr auto auto auto 1fr;gap:4px 10px;align-items:center">
      ${m.tournament ? `<span class="small" style="grid-column:1/-1;text-align:center;color:var(--accent)">🏆 ${L.esc(lg.tournament?.name || "Tournament")} · ${L.esc(m.tournament)}</span>` : ""}
      <span style="text-align:right">${L.esc(a.team_name)}</span><b class="num">${show(a)}</b><span class="muted small">vs</span><b class="num">${show(b)}</b><span>${L.esc(b.team_name)}</span></a>`;
  }).join("");
  const bracket = home.bracket ? home.bracket.rounds.map((r, i) => `<div><div class="eyebrow">${i === home.bracket.rounds.length - 1 && r.games.length === 1 ? "Championship" : `Round ${i + 1}`} · week ${r.week}</div>
      ${r.byes.length ? `<div class="small muted">Byes: ${r.byes.map((x) => L.esc(home.names[x])).join(", ")}</div>` : ""}
      ${r.games.map((g) => `<div class="li small">${g.teams.map((t, j) => `<span class="${g.winner === t ? "up" : ""}">${L.esc(home.names[t])}${g.points ? ` <b class="num">${L.n(g.points[j])}</b>` : ""}</span>`).join(' <span class="muted">vs</span> ')}</div>`).join("")}</div>`).join("") : "";
  body.innerHTML = `
    ${lg.status === "pre_draft" ? `<div class="note">The draft hasn't started. ${home.commissioner ? `Share the invite code <b>${L.esc(home.invite_code)}</b> with league mates, then start the draft. Open seats become computer-run teams.` : "The commissioner will start it soon."}</div>` : ""}
    <div class="grid g3">
      <section class="card span2"><div class="card-head"><h2>Standings</h2><span class="sub">${lg.faab ? "FAAB left" : "Waiver priority"} shown at right</span></div>
        <div class="table-wrap"><table class="data"><thead><tr><th>#</th><th>Team</th><th class="n">W-L-T</th><th class="n">PF</th><th class="n">PA</th><th class="n">${lg.faab ? "FAAB" : "Waiver"}</th></tr></thead>
        <tbody>${home.teams.map((t) => `<tr class="${t.you ? "mine" : ""} clickable" onclick="location.hash='#hl/${lid}/team/${t.roster_id}'">
          <td class="n">${t.rank}${lg.status !== "pre_draft" && t.rank <= lg.settings.playoff_teams ? ` <span class="pill good" style="padding:0 6px" title="Playoff position">P</span>` : ""}</td>
          <td><b>${L.esc(t.team_name)}</b><div class="small muted">${L.esc(t.owner || "")}${t.cpu ? "" : ""}</div></td>
          <td class="n">${t.wins}-${t.losses}${t.ties ? `-${t.ties}` : ""}</td><td class="n">${L.n(t.pf)}</td><td class="n">${L.n(t.pa)}</td>
          <td class="n">${lg.faab ? `$${t.budget_left}` : t.waiver_position ?? "–"}</td></tr>`).join("")}</tbody></table></div></section>
      <section class="card"><div class="card-head"><h2>Week ${home.shown_week}</h2><span class="sub">${home.points_visible ? (lg.mode === "live" ? "Live scores" : "Final") : "Not played yet"}</span></div>
        <div class="list">${scoreboard || `<div class="muted small">Matchups appear after the draft.</div>`}</div></section>
    </div>
    ${lg.status === "complete" || lg.next_league_id || lg.previous_league_id || lg.history.length ? `<section class="card"><div class="card-head"><h2>Seasons</h2>
        ${lg.previous_league_id ? `<a class="sub" href="#hl/${L.esc(lg.previous_league_id)}">← Previous season</a>` : ""}</div>
      ${lg.status === "complete" ? (lg.next_league_id ? `<p>The ${lg.season + 1} season is set up. <a class="btn sm primary" href="#hl/${L.esc(lg.next_league_id)}">Go to ${lg.season + 1} →</a></p>`
        : home.commissioner ? `<p class="small muted" style="margin:0 0 8px">Same teams, owners and settings. ${lg.dynasty ? "Rosters carry over and the draft is a rookie draft, worst finish picks first." : "Everyone drafts from scratch."} Bonus picks (like the tournament winner's) go into that draft.</p>
          <button class="btn primary" id="renew">Start the ${lg.season + 1} season</button>` : `<p class="small muted">The commissioner can start the ${lg.season + 1} season.</p>`) : ""}
      ${lg.history.length ? `<div class="list" style="margin-top:8px">${lg.history.slice().reverse().map((h) => `<div class="li small"><span class="rank-n">${L.esc(h.season)}</span><div class="grow">Champion: <b>${L.esc(h.champion || "–")}</b>${h.tournament ? ` · Tournament: <b>${L.esc(h.tournament)}</b>` : ""}</div></div>`).join("")}</div>` : ""}
    </section>` : ""}
    ${lg.tournament ? `<section class="card"><div class="card-head"><h2>${L.esc(lg.tournament.name)}</h2><a class="sub" href="#hl/${lid}/tournament">Bracket →</a></div>
      <p style="margin:0">${lg.tournament.status === "complete" ? `🏆 <b>${L.esc(lg.tournament.champion_name)}</b> won it and gets the ${lg.season + 1} <b>${L.esc(lg.tournament.prize)}</b> pick.`
        : lg.tournament.status === "scheduled" ? `Starts week ${lg.tournament.start_week}. The winner gets the ${lg.season + 1} <b>${L.esc(lg.tournament.prize)}</b>: an extra pick at the end of round ${lg.tournament.prize.split(".")[0]}.`
        : `${L.esc(lg.tournament.stage || "Group stage")}${lg.tournament.stage_week ? ` in week ${lg.tournament.stage_week}` : ""}. Playing for the ${lg.season + 1} <b>${L.esc(lg.tournament.prize)}</b>.`}</p></section>` : ""}
    ${bracket ? `<section class="card"><div class="card-head"><h2>Playoffs</h2><span class="sub">Top ${lg.settings.playoff_teams}, ${lg.reseed ? "re-seeded each round" : "fixed bracket"}</span></div><div class="grid g3">${bracket}</div></section>` : ""}
    <div class="grid g2">
      <section class="card"><div class="card-head"><h2>Recent activity</h2><a class="sub" href="#hl/${lid}/activity">All activity →</a></div>
        <div class="list">${home.recent.map(txnLine).join("") || `<div class="muted small">No moves yet.</div>`}</div></section>
      <section class="card"><h2>League details</h2>
        <dl class="kv" style="margin-top:10px">
          <dt>Invite code</dt><dd><b class="num">${L.esc(home.invite_code)}</b></dd>
          <dt>Regular season</dt><dd>Weeks ${lg.reg_weeks[0]}–${lg.reg_weeks[lg.reg_weeks.length - 1]}</dd>
          <dt>Playoffs</dt><dd>${lg.playoff_weeks.length ? `Weeks ${lg.playoff_weeks[0]}–${lg.playoff_weeks[lg.playoff_weeks.length - 1]}, top ${lg.settings.playoff_teams}` : "None"}</dd>
          <dt>Trade deadline</dt><dd>${lg.settings.trade_deadline >= 18 ? "None" : `Week ${lg.settings.trade_deadline}`}</dd>
          <dt>Waivers</dt><dd>${lg.faab ? `FAAB, $${lg.settings.waiver_budget} budget` : lg.waiver_kind === "reverse" ? "Reverse standings" : "Rolling priority"} · ${lg.mode === "live" ? "run Wednesdays" : "run each time a week is played"}</dd>
          ${lg.median ? `<dt>Median game</dt><dd>Every team also plays the league median each week</dd>` : ""}
          ${lg.taxi_slots ? `<dt>Taxi squad</dt><dd>${lg.taxi_slots} spots for first-year players</dd>` : ""}
          ${lg.imported_from ? `<dt>Imported</dt><dd class="small">From Sleeper league ${L.esc(lg.imported_from.league_id)}${lg.imported_from.settings_only ? " (settings only)" : ""}</dd>` : ""}
          <dt>Roster</dt><dd class="small">${L.esc(lg.roster_positions.join(", ").replace(/SUPER_FLEX/g, "SFLEX"))}</dd>
          <dt>Scoring</dt><dd class="small">${lg.scoring_settings.rec === 1 ? "PPR" : lg.scoring_settings.rec === 0.5 ? "Half PPR" : lg.scoring_settings.rec ? `${lg.scoring_settings.rec} PPR` : "Standard"}, ${lg.scoring_settings.pass_td}-pt pass TD${lg.scoring_settings.bonus_rec_te ? `, TE +${lg.scoring_settings.bonus_rec_te}` : ""}</dd>
        </dl>
        <div class="toolbar" style="margin-top:12px"><a class="btn sm" href="#league/${L.esc(lid)}">Power rankings & trade finder</a></div>
        <p class="small muted" style="margin:10px 0 0">${lg.mode === "live" ? "This league also appears in the scoring menu, Start / Sit and Waiver Wire. " : ""}Sleeper-compatible data for other tools: <code>/api/v1/league/${L.esc(lid)}</code>.</p></section>
    </div>`;
  body.querySelector("#renew")?.addEventListener("click", async (e) => {
    e.target.disabled = true;
    try {
      const r = await L.api("hl/renew", {}, { id: lid });
      await L.loadMe();
      L.toast(`The ${r.league.season} season is ready`);
      location.hash = `#hl/${r.league.id}`;
    } catch (err) { L.toast(err.message); e.target.disabled = false; }
  });
}

// ------------------------------------------------------------------ in-season tournament
async function renderTournament(body, ctx) {
  const { lid, lg } = ctx;
  const d = await L.api("hl/tournament", { id: lid });
  const t = d.tournament;
  const nm = (rid) => L.esc(d.names[rid] || `Team ${rid}`);
  const season = (d.league?.season || lg.season) + 1;
  const prizeText = (label) => `an extra pick at the end of round ${label.split(".")[0]} of the ${season} draft (the <b>${L.esc(label)}</b>)`;
  const setupForm = (cur) => {
    const plan = cur || d.defaults;
    const weeks = d.reg_weeks;
    return `<form id="tf" style="display:grid;gap:12px;margin-top:10px;max-width:720px">
      <div class="grid g3" style="gap:12px">
        <label class="field">Name <input type="text" id="t-name" maxlength="60" value="${L.esc(plan.name)}"></label>
        <label class="field">Format <select id="t-format"><option value="knockout" ${plan.format === "knockout" ? "selected" : ""}>Knockout bracket</option><option value="groups" ${plan.format === "groups" ? "selected" : ""}>Groups, then knockout</option></select></label>
        <label class="field">First week <select id="t-start">${weeks.filter((w) => w >= d.earliest).map((w) => `<option ${w === (cur?.start_week) ? "selected" : ""}>${w}</option>`).join("")}</select></label>
      </div>
      <div class="grid g3" style="gap:12px">
        <label class="field">Seeding <select id="t-seed"><option value="standings" ${plan.seeding === "standings" ? "selected" : ""}>By standings going in</option><option value="random" ${plan.seeding === "random" ? "selected" : ""}>Random</option></select></label>
        <label class="field">Prize: extra pick at the end of round <select id="t-prize">${[1, 2, 3, 4].map((n) => `<option ${n === plan.prize_round ? "selected" : ""}>${n}</option>`).join("")}</select></label>
      </div>
      <p class="small muted" style="margin:0" id="t-len"></p>
      <p class="small muted" style="margin:0">Tournament games are regular-season games: those weeks, your matchup is your tournament opponent and the result counts in the standings. The higher score advances (a tie goes to the better seed). Teams with a bye or already knocked out play each other as usual. In a group stage everyone plays each team in their group once; group winners, plus the best runners-up if needed, make a short knockout. It has to finish before the playoffs.</p>
      <div class="toolbar"><button class="btn primary" type="submit">${cur ? "Save tournament" : "Set up tournament"}</button>${cur ? `<button type="button" class="btn ghost" id="t-cancel" style="color:var(--bad)">Cancel tournament</button>` : ""}</div>
      <div id="t-msg"></div></form>`;
  };
  if (!t) {
    body.innerHTML = `<section class="card"><h2>In-season tournament</h2>
      <p style="max-width:80ch">A tournament inside the regular season, like the NBA Cup. Everyone's in, and tournament games count in the standings. The winner earns ${prizeText(d.prize_default)}.</p>
      ${d.commissioner ? setupForm(null) : `<p class="muted">The commissioner hasn't set one up this season.</p>`}</section>
      ${bonusList(d, nm)}`;
    wire(body, d, lid, ctx);
    return;
  }
  const groups = t.groups_table?.length ? `<section class="card"><div class="card-head"><h2>Group stage</h2><span class="sub">Everyone plays each groupmate once; these games count in the standings. ${t.groups_table.length === 1 ? "The top two meet in the final" : t.groups_table.length === 4 ? "Group winners make the semifinals" : "Group winners and the best runners-up make the semifinals"}${t.live && t.status === "groups" ? " · <span class=\"pill live\">Live</span>" : ""}</span></div>
    <div class="grid g${Math.min(4, t.groups_table.length)}">${t.groups_table.map((g, i) => `<div><div class="eyebrow">Group ${"ABCDEFGH"[i]}</div>
      <table class="data"><thead><tr><th>Team</th><th class="n">W-L</th><th class="n">Pts</th></tr></thead><tbody>${g.map((r, j) => `<tr class="${r.roster_id === d.me ? "mine" : ""}"><td>${j === 0 ? "<b>" : ""}${nm(r.roster_id)}${j === 0 ? "</b>" : ""}</td><td class="n">${r.wins}-${r.losses}${r.ties ? `-${r.ties}` : ""}</td><td class="n">${L.n(r.pf)}</td></tr>`).join("")}</tbody></table>
      <div class="list" style="margin-top:8px">${t.group_games.filter((x) => x.group === i).map((x) => `<div class="li small" style="display:grid;grid-template-columns:auto 1fr auto 1fr;gap:6px;align-items:center">
        <span class="muted">Wk ${x.week}</span>${x.teams.map((rid, k) => { const won = x.points && !x.live && x.points[k] > x.points[1 - k];
          return `<span class="${rid === d.me ? "mine" : ""}" style="${k ? "text-align:right" : ""}">${won ? "<b>" : ""}${nm(rid)}${x.points ? ` <span class="num">${L.n(x.points[k])}</span>` : ""}${won ? "</b>" : ""}</span>`; }).join(`<span class="muted">${x.live ? `<span class="pill live">Live</span>` : "vs"}</span>`)}</div>`).join("")}</div></div>`).join("")}</div></section>` : "";
  const rounds = t.rounds.length ? `<section class="card"><div class="card-head"><h2>Knockout</h2><span class="sub">Higher score that week advances · these are regular-season games too</span></div>
    <div class="grid g${Math.min(4, t.rounds.length)}">${t.rounds.map((r) => `<div><div class="eyebrow">${L.esc(r.label)} · week ${r.week}${r.games.some((g) => g.live) ? ` <span class="pill live">Live</span>` : ""}</div>
      ${r.byes.length ? `<div class="small muted">Byes: ${r.byes.map(nm).join(", ")}</div>` : ""}
      ${r.games.map((g) => `<div class="li small" style="display:grid;grid-template-columns:1fr auto;gap:2px 8px">${g.teams.map((x, j) => `<span class="${g.winner === x ? "up" : ""} ${x === d.me ? "mine" : ""}">${g.winner === x ? "<b>" : ""}${nm(x)}${g.winner === x ? "</b>" : ""}</span><b class="num">${g.points && g.points[j] != null ? L.n(g.points[j]) : ""}</b>`).join("")}</div>`).join("")}</div>`).join("")}</div></section>` : "";
  body.innerHTML = `
    <section class="card"><div class="card-head"><h2>${L.esc(t.name)}</h2><span class="sub">${t.format === "groups" ? "Groups, then knockout" : "Knockout"} · weeks ${t.weeks[0].week}–${t.weeks[t.weeks.length - 1].week}</span></div>
      ${t.status === "complete" ? `<div class="hero" style="padding:14px 18px;margin:0 0 10px"><div><div class="eyebrow">Champion</div><div class="big" style="font-size:1.5rem">🏆 ${L.esc(t.champion_name)}</div>
        <div class="muted">Earned the ${t.prize_season} <b>${L.esc(t.prize)}</b> pick</div></div></div>` : `<p style="margin:0 0 10px">The winner earns ${prizeText(t.prize)}.</p>`}
      <div class="chips">${t.weeks.map((w) => `<span class="chip ${w.week === t.current_week && t.status !== "complete" ? "on" : ""}">Week ${w.week}: ${L.esc(w.label)}</span>`).join("")}</div>
      ${t.status === "scheduled" ? `<p class="small muted" style="margin:10px 0 0">Seeds are set ${t.seeding === "random" ? "at random" : "from the standings"} once week ${t.start_week - 1 || 1} is final.</p>` : ""}
      ${d.commissioner && t.status === "scheduled" ? `<details style="margin-top:10px"><summary class="small" style="cursor:pointer;color:var(--accent)">Change the tournament</summary>${setupForm(t)}</details>`
        : d.commissioner && t.status !== "complete" ? `<div class="toolbar" style="margin-top:10px"><button class="btn sm ghost" id="t-cancel" style="color:var(--bad)">Cancel tournament</button></div><div id="t-msg"></div>` : ""}
    </section>
    ${groups}${rounds}${bonusList(d, nm)}`;
  wire(body, d, lid, ctx);
}

function bonusList(d, nm) {
  if (!d.bonus_picks.length) return "";
  return `<section class="card"><div class="card-head"><h2>Bonus picks</h2><span class="sub">Extra draft picks earned in the tournament</span></div>
    <div class="list">${d.bonus_picks.map((b) => `<div class="li"><span class="pill accent">${L.esc(b.season)} ${L.esc(b.label)}</span><div class="grow">${nm(b.roster_id)}</div><span class="small muted">${L.esc(b.reason || "")}</span></div>`).join("")}</div></section>`;
}

function wire(body, d, lid, ctx) {
  const f = body.querySelector("#tf");
  if (f) {
    const len = () => {
      const fmt = f.querySelector("#t-format").value, start = +f.querySelector("#t-start").value;
      const n = d.length[fmt], last = start + n - 1, reg = d.reg_weeks[d.reg_weeks.length - 1];
      f.querySelector("#t-len").innerHTML = `${n} weeks: week ${start} to week ${last}.${last > reg ? ` <span class="down">Too long: it has to end by week ${reg}, the last regular-season week.</span>` : ""}`;
    };
    f.addEventListener("change", len);
    len();
  }
  if (f) f.onsubmit = async (e) => {
    e.preventDefault();
    try {
      await L.api("hl/tournament", {}, { id: lid, name: f.querySelector("#t-name").value, format: f.querySelector("#t-format").value,
        start_week: +f.querySelector("#t-start").value,
        seeding: f.querySelector("#t-seed").value, prize_round: +f.querySelector("#t-prize").value });
      L.toast("Tournament saved");
      ctx.rerender();
    } catch (err) { body.querySelector("#t-msg").innerHTML = L.errorBox(err); }
  };
  body.querySelector("#t-cancel")?.addEventListener("click", async (e) => {
    if (!e.target.dataset.confirm) { e.target.dataset.confirm = "1"; e.target.textContent = "Confirm: cancel it?"; return; }
    try { await L.api("hl/tournament", {}, { id: lid, cancel: true }); L.toast("Tournament cancelled"); ctx.rerender(); }
    catch (err) { (body.querySelector("#t-msg") || body).insertAdjacentHTML("beforeend", L.errorBox(err)); }
  });
}

// ------------------------------------------------------------------ matchup
async function renderMatchup(body, ctx, extra) {
  const { lid, lg } = ctx;
  const [week, rid] = extra;
  const d = await L.api("hl/matchup", { id: lid, week: week || "", roster: rid || "" });
  if (!d.sides.length) { body.innerHTML = `<div class="card empty">No matchups yet. They start after the draft.</div>`; return; }
  const [a, b] = d.sides;
  const visible = (s) => s.slots.some((x) => x.player && x.player.pts != null) || d.final;
  const side = (s) => `<div style="min-width:0"><div class="eyebrow">${L.esc(s.team_name)} · ${s.record.wins}-${s.record.losses}${s.record.ties ? `-${s.record.ties}` : ""}</div>
      <div class="num" style="font-size:2rem;font-weight:700">${visible(s) ? L.n(s.points) : "–"}</div><div class="small muted">projected ${L.n(s.projected)}</div></div>`;
  const cell = (p) => p ? `<div class="pcell">${L.avatar(p.id, p.name)}<div style="min-width:0"><div class="nm"><a href="#player/${L.esc(p.id)}">${L.esc(p.name)}</a> ${L.injTag(p.inj)}</div>
      <div class="small muted">${L.posTag(p.pos)} ${L.esc(p.team || "FA")} ${p.bye ? "· bye" : p.opp ? `${p.home === false ? "@" : "vs"} ${L.esc(p.opp)}` : ""} ${gameState(p, lg)}</div></div></div>` : `<span class="muted small">Empty</span>`;
  const pts = (p) => (p ? (p.pts != null ? `<b class="num">${L.n(p.pts)}</b>` : `<span class="muted num">${L.n(p.proj)}</span>`) : "");
  body.innerHTML = `
    <section class="card"><div class="toolbar" style="margin-bottom:12px">
      <label class="check">Week <select id="m-week">${d.weeks.map((w) => `<option ${w === d.week ? "selected" : ""}>${w}</option>`).join("")}</select></label>
      ${d.playoff ? `<span class="pill accent">Playoffs</span>` : ""}${d.tournament ? `<span class="pill accent" title="Counts in the standings and in the tournament">🏆 ${L.esc(d.tournament.name)} · ${L.esc(d.tournament.stage)}</span>` : ""}${d.final ? `<span class="pill">Final</span>` : lg.mode === "live" ? `<span class="pill live">Live</span>` : `<span class="pill">Not played yet</span>`}
      <span class="grow"></span><span class="small muted">Grey numbers are projections; bold numbers are points scored.</span></div>
      <div style="display:grid;grid-template-columns:1fr auto 1fr;gap:16px;align-items:end">${side(a)}<span class="muted">vs</span>${b ? side(b) : "<div class='muted'>Bye week</div>"}</div></section>
    <section class="card"><div class="table-wrap"><table class="data ss-table"><thead><tr><th>${L.esc(a.team_name)}</th><th class="n">Pts</th><th class="n" style="text-align:center">Slot</th><th class="n">Pts</th><th>${b ? L.esc(b.team_name) : ""}</th></tr></thead>
      <tbody>${a.slots.map((s, i) => `<tr><td>${cell(s.player)}</td><td class="n">${pts(s.player)}</td><td style="text-align:center"><span class="slot-tag">${L.esc(s.slot.replace("SUPER_FLEX", "SFLEX"))}</span></td>
        <td class="n">${b ? pts(b.slots[i].player) : ""}</td><td>${b ? cell(b.slots[i].player) : ""}</td></tr>`).join("")}</tbody></table></div></section>`;
  body.querySelector("#m-week").onchange = (e) => { location.hash = `#hl/${lid}/matchup/${e.target.value}/${a.roster_id}`; };
}

export function gameState(p, lg) {
  if (!p || p.bye) return "";
  if (p.pts != null && p.locked) return "";
  if (lg.mode === "live" && p.kickoff) {
    const t = new Date(p.kickoff * 1000);
    if (p.locked) return `<span class="pill warn" style="padding:0 6px">Locked</span>`;
    return `<span class="muted">· ${t.toLocaleDateString(undefined, { weekday: "short" })} ${t.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" })}</span>`;
  }
  return "";
}

// ------------------------------------------------------------------ activity
async function renderActivity(body, { lid }) {
  const d = await L.api("hl/activity", { id: lid });
  body.innerHTML = `<section class="card"><div class="card-head"><h2>All activity</h2><span class="sub">Adds, drops, waiver claims and trades</span></div>
    <div class="list">${d.transactions.map(txnLine).join("") || `<div class="muted">Nothing yet.</div>`}</div></section>`;
}

// ------------------------------------------------------------------ settings (commissioner)
async function renderSettings(body, ctx) {
  const { lid, home, lg } = ctx;
  if (!home.commissioner) { body.innerHTML = `<div class="card empty">Only the commissioner can change settings.</div>`; return; }
  const ss = lg.scoring_settings;
  body.innerHTML = `
    <div class="grid g2">
      <section class="card"><h2>League</h2>
        <form id="sf" style="display:grid;gap:10px;margin-top:10px">
          <label class="field">Name <input type="text" id="s-name" value="${L.esc(lg.name)}" maxlength="60"></label>
          <label class="field">Trade deadline (last week trades are allowed) <input type="number" id="s-dl" min="1" max="18" value="${lg.settings.trade_deadline}"></label>
          <div class="grid g2" style="gap:8px">${[["pass_td", "Passing TD"], ["rec", "Reception"], ["bonus_rec_te", "TE premium"], ["pass_int", "Interception"]]
            .map(([k, l]) => `<label class="field small">${l} <input type="number" step="any" data-score="${k}" value="${ss[k] ?? 0}"></label>`).join("")}</div>
          <p class="small muted" style="margin:0">Scoring changes apply to every week, including weeks already played, the next time records are figured.</p>
          <button class="btn primary" type="submit">Save</button><div id="s-msg"></div>
        </form></section>
      <section class="card"><h2>Teams</h2>
        <p class="small muted">Rename teams, or turn a team into a computer-run team (it sets its own lineups and answers trade offers).</p>
        <div class="list" id="s-teams">${home.teams.map((t) => `<div class="li"><input type="text" value="${L.esc(t.team_name)}" data-rename="${t.roster_id}" maxlength="40" style="flex:1">
          <span class="small muted">${L.esc(t.owner || "")}</span>${t.you ? "" : `<button class="btn sm ghost" data-cpu="${t.roster_id}">Make computer team</button>`}</div>`).join("")}</div>
        <button class="btn sm" id="s-save-teams" style="margin-top:8px">Save team names</button></section>
    </div>
    <div class="grid g2">
      <section class="card"><h2>Invite code</h2><p>League mates join with <b class="num" style="font-size:1.3rem">${L.esc(home.invite_code)}</b> on the Huddle Leagues page.</p>
        <button class="btn sm" id="s-code">Make a new code</button></section>
      <section class="card"><h2>Commissioner tools</h2>
        <div class="toolbar">${lg.status === "in_season" ? `<button class="btn" id="s-waivers">Run waivers now</button>` : ""}</div>
        <h3 style="margin-top:16px;color:var(--bad)">Delete league</h3>
        <p class="small muted">This can't be undone. Type the league name to confirm.</p>
        <div class="toolbar"><input type="text" id="s-del-name" placeholder="${L.esc(lg.name)}"><button class="btn" id="s-del" style="color:var(--bad)">Delete</button></div>
        <div id="s-msg2"></div></section>
    </div>`;
  const save = async (payload, msg) => {
    try { await L.api("hl/settings", {}, { id: lid, ...payload }); L.toast(msg); ctx.rerender(); }
    catch (err) { L.toast(err.message); }
  };
  body.querySelector("#sf").onsubmit = (e) => {
    e.preventDefault();
    const scoring = {};
    body.querySelectorAll("[data-score]").forEach((i) => { scoring[i.dataset.score] = +i.value; });
    save({ name: body.querySelector("#s-name").value, trade_deadline: +body.querySelector("#s-dl").value, scoring_settings: scoring }, "Settings saved");
  };
  body.querySelector("#s-save-teams").onclick = () => save({ teams: [...body.querySelectorAll("[data-rename]")].map((i) => ({ roster_id: +i.dataset.rename, team_name: i.value })) }, "Team names saved");
  body.querySelectorAll("[data-cpu]").forEach((b) => (b.onclick = () => save({ teams: [{ roster_id: +b.dataset.cpu, make_cpu: true }] }, "Team is now computer-run")));
  body.querySelector("#s-code").onclick = () => save({ new_invite_code: true }, "New invite code made");
  body.querySelector("#s-waivers")?.addEventListener("click", async () => {
    try { await L.api("hl/waivers/process", {}, { id: lid }); L.toast("Waivers processed"); ctx.rerender(); } catch (err) { L.toast(err.message); }
  });
  body.querySelector("#s-del").onclick = async () => {
    if (body.querySelector("#s-del-name").value.trim() !== lg.name) { body.querySelector("#s-msg2").innerHTML = L.errorBox("Type the league name exactly to confirm."); return; }
    try { await L.api("hl/delete", {}, { id: lid }); await L.loadMe(); location.hash = "#hl"; } catch (err) { body.querySelector("#s-msg2").innerHTML = L.errorBox(err); }
  };
}
