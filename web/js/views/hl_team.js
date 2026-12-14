import * as L from "../lib.js";
import { gameState } from "./hleague.js";

// Team tab: lineup, bench, IR and pending claims, with Huddle stats beside every player.
export async function render(body, ctx, extra) {
  const { lid, home, lg } = ctx;
  const rid = extra[0] || home.me?.roster_id || home.teams[0]?.roster_id;
  const d = await L.api("hl/team", { id: lid, roster: rid });
  const live = lg.mode === "live";
  const showModel = live && d.can_edit && d.slots.some((s) => s.player && s.player.huddle != null);
  const elig = d.eligible;
  const starters = d.slots.map((s) => s.player?.id || "0");
  const everyone = [...d.slots.map((s) => s.player).filter(Boolean), ...d.bench];
  const byId = Object.fromEntries(everyone.concat(d.reserve, d.taxi || []).map((p) => [p.id, p]));

  const statCells = (p) => `
    <td>${p ? `${p.bye ? `<span class="pill">Bye</span>` : `${p.opp ? `${p.home === false ? "@" : "vs"} ${L.esc(p.opp)}` : ""}`} ${gameState(p, lg)}` : ""}</td>
    <td class="n">${p ? L.n(p.proj) : ""}</td>
    ${showModel ? `<td class="n">${p?.huddle != null ? `<b>${L.n(p.huddle)}</b>` : "–"}</td>
      <td>${p?.boom != null ? `<span class="pill good" title="Chance of a big week">${Math.round(p.boom * 100)}%</span> <span class="pill bad" title="Chance of a dud">${Math.round(p.bust * 100)}%</span>` : ""}</td>` : ""}
    <td class="n">${p ? L.n(p.ppg) : ""}</td>
    <td class="n">${p && p.pts != null ? `<b>${L.n(p.pts)}</b>` : ""}</td>`;
  const who = (p) => p ? `<div class="pcell">${L.avatar(p.id, p.name)}<div style="min-width:0"><div class="nm"><a href="#player/${L.esc(p.id)}">${L.esc(p.name)}</a> ${L.injTag(p.inj)}</div>
      ${p.reasons ? `<details class="why"><summary>${L.posTag(p.pos)} ${L.esc(p.team || "FA")} · why</summary><ul>${p.reasons.map((r) => `<li>${L.esc(r)}</li>`).join("")}</ul></details>`
        : `<div class="small muted">${L.posTag(p.pos)} ${L.esc(p.team || "FA")}</div>`}</div></div>` : `<span class="muted small">Empty</span>`;
  const slotSelect = (s, i) => {
    const cur = s.player;
    if (!d.can_edit || cur?.locked) return who(cur);
    const ok = everyone.filter((p) => elig[s.slot]?.includes(p.pos) && !p.locked);
    return `<select data-slot="${i}" aria-label="${s.slot} spot" style="max-width:260px">
      <option value="0">Empty</option>${ok.map((p) => `<option value="${p.id}" ${p.id === cur?.id ? "selected" : ""}>${L.esc(p.name)} · ${p.pos} ${p.bye ? "(bye)" : ""} · ${L.n(p.proj)}</option>`).join("")}</select>
      ${cur ? ` ${L.injTag(cur.inj)} <a class="small" href="#player/${L.esc(cur.id)}">stats</a>` : ""}`;
  };
  const head = `<tr><th>Slot</th><th>Player</th><th>Game</th><th class="n" title="Sleeper projection in this league's scoring">Proj</th>
    ${showModel ? `<th class="n" title="Huddle's expected points (usage, matchup, Vegas, weather, injuries)">Huddle</th><th>Boom / bust</th>` : ""}
    <th class="n" title="Points per game this season, before this week">PPG</th><th class="n">Pts</th><th></th></tr>`;

  body.innerHTML = `
    <section class="card">
      <div class="toolbar">
        <label class="check">Team <select id="t-team">${home.teams.map((t) => `<option value="${t.roster_id}" ${t.roster_id === d.roster_id ? "selected" : ""}>${L.esc(t.team_name)}${t.you ? " (you)" : ""}</option>`).join("")}</select></label>
        <span class="pill">${d.record.wins}-${d.record.losses}${d.record.ties ? `-${d.record.ties}` : ""}</span>
        <span class="small muted">Week ${d.week} · projected <b class="num">${L.n(d.projected)}</b>${d.points ? ` · scored <b class="num">${L.n(d.points)}</b>` : ""}</span>
        <span class="grow"></span>
        ${lg.faab ? `<span class="small muted">FAAB left $${d.budget_left}</span>` : `<span class="small muted">Waiver priority ${d.waiver_position ?? "–"}</span>`}
        ${d.can_edit ? `<button class="btn primary" id="t-opt" title="Start the highest-projected players who aren't locked">Optimize lineup</button>` : ""}
      </div>
      ${d.cpu && !d.unclaimed ? `<p class="small muted" style="margin:8px 0 0">A computer runs this team: it sets the best lineup each week and answers trade offers.</p>` : ""}
      ${d.unclaimed ? `<p class="small muted" style="margin:8px 0 0">Nobody has claimed this team yet${d.sleeper_owner ? ` (on Sleeper it belongs to <b>${L.esc(d.sleeper_owner)}</b>)` : ""}. Huddle sets its best lineup each week until its owner joins with the invite code.</p>` : ""}
      ${d.over_limit ? `<div class="note" style="margin-top:8px">This team is <b>${d.over_limit} player${d.over_limit === 1 ? "" : "s"} over</b> the ${d.max_active}-player roster limit${d.taxi_slots ? " (rookies can go on the taxi squad)" : ""}. Drop players before you can add anyone.</div>` : ""}
    </section>
    <section class="card"><div class="card-head"><h2>Starters</h2><span class="sub">${d.can_edit ? "Pick a player for any spot; picking someone already starting swaps them." : "View only"}</span></div>
      <div class="table-wrap"><table class="data ss-table"><thead>${head}</thead><tbody>
      ${d.slots.map((s, i) => `<tr><td><span class="slot-tag">${L.esc(s.slot.replace("SUPER_FLEX", "SFLEX"))}</span></td><td>${slotSelect(s, i)}</td>${statCells(s.player)}<td></td></tr>`).join("")}
      </tbody></table></div><div id="t-msg"></div></section>
    <section class="card"><div class="card-head"><h2>Bench</h2><span class="sub">${d.bench.length} of ${d.max_active - d.slots.length} spots</span></div>
      <div class="table-wrap"><table class="data ss-table"><thead>${head.replace("<th>Slot</th>", "<th></th>")}</thead><tbody>
      ${d.bench.map((p) => `<tr><td></td><td>${who(p)}</td>${statCells(p)}<td>${d.can_edit ? actions(p) : ""}</td></tr>`).join("") || `<tr><td colspan="9" class="muted">Nobody on the bench.</td></tr>`}
      </tbody></table></div></section>
    ${d.ir_slots ? `<section class="card"><div class="card-head"><h2>Injured reserve</h2><span class="sub">${d.reserve.length} of ${d.ir_slots} spots · IR players don't count against your roster</span></div>
      <div class="list">${d.reserve.map((p) => `<div class="li">${who(p)}<span class="grow"></span>${d.can_edit ? `<button class="btn sm" data-act="${p.id}">Activate</button>` : ""}</div>`).join("") || `<div class="muted small">Empty. Players listed as Out, IR, PUP or suspended can go here.</div>`}</div></section>` : ""}
    ${d.taxi_slots ? `<section class="card"><div class="card-head"><h2>Taxi squad</h2><span class="sub">${(d.taxi || []).length} of ${d.taxi_slots} spots · first-year players, off the active roster</span></div>
      <div class="list">${(d.taxi || []).map((p) => `<div class="li">${who(p)}<span class="grow"></span>${d.can_edit ? `<button class="btn sm" data-promote="${p.id}">Promote</button> <button class="btn sm ghost" data-drop="${p.id}" style="color:var(--bad)">Drop</button>` : ""}</div>`).join("") || `<div class="muted small">Empty. Rookies on your bench can be stashed here.</div>`}</div></section>` : ""}
    ${d.future_picks?.length ? `<section class="card"><div class="card-head"><h2>Draft picks</h2><span class="sub">Rookie draft picks this team owns</span></div>
      <div class="chips">${d.future_picks.map((x) => x.traded_to ? `<span class="chip" style="opacity:.55;text-decoration:line-through" title="Traded to ${L.esc(x.traded_to)}">${x.season} round ${x.round}</span>`
        : `<span class="chip ${x.bonus ? "on" : ""}" title="${L.esc(x.reason || (x.from ? `Acquired from ${x.from}` : "Own pick"))}">${x.season} ${x.bonus ? `<b>${L.esc(x.bonus)}</b> bonus` : `round ${x.round}`}${x.from ? ` <span class="muted">(${L.esc(x.from)})</span>` : ""}</span>`).join("")}</div></section>` : ""}
    ${d.pending.length ? `<section class="card"><div class="card-head"><h2>Pending waiver claims</h2><span class="sub">Processed ${lg.mode === "live" ? "Wednesday" : "when the week is played"}</span></div>
      <div class="list">${d.pending.map((t) => `<div class="li"><div class="grow small">Claim ${t.adds.map((x) => `<b>${L.esc(x.name)}</b>`).join(", ")}${t.drops.length ? `, drop ${t.drops.map((x) => L.esc(x.name)).join(", ")}` : ""}${lg.faab ? ` · $${t.bid}` : ""}</div>
        <button class="btn sm ghost" data-cancel="${t.id}">Cancel</button></div>`).join("")}</div></section>` : ""}`;

  function actions(p) {
    const ir = d.ir_slots && p.ir_ok && d.reserve.length < d.ir_slots ? `<button class="btn sm ghost" data-ir="${p.id}">Move to IR</button>` : "";
    const tx = p.taxi_ok && (d.taxi || []).length < d.taxi_slots ? `<button class="btn sm ghost" data-taxi="${p.id}">Move to taxi</button>` : "";
    return `${ir}${tx}<button class="btn sm ghost" data-drop="${p.id}" style="color:var(--bad)">Drop</button>`;
  }
  const post = async (path, payload, ok) => {
    try { await L.api(path, {}, { id: lid, roster: d.roster_id, ...payload }); if (ok) L.toast(ok); render(body, ctx, [d.roster_id]); }
    catch (err) { body.querySelector("#t-msg").innerHTML = L.errorBox(err); L.toast(err.message); }
  };
  body.querySelector("#t-team").onchange = (e) => { location.hash = `#hl/${lid}/team/${e.target.value}`; };
  body.querySelector("#t-opt")?.addEventListener("click", () => post("hl/optimize", {}, "Lineup optimized"));
  body.querySelectorAll("[data-slot]").forEach((sel) => (sel.onchange = () => {
    const i = +sel.dataset.slot;
    const next = [...starters];
    const pick = sel.value;
    const was = next[i];
    const j = next.indexOf(pick);
    next[i] = pick;
    if (pick !== "0" && j >= 0 && j !== i) {  // swap the two starters if the old one can play the other spot
      const slotJ = d.slots[j].slot;
      next[j] = was !== "0" && elig[slotJ]?.includes(byId[was]?.pos) ? was : "0";
    }
    post("hl/lineup", { starters: next });
  }));
  body.querySelectorAll("[data-drop]").forEach((b) => (b.onclick = () => {
    if (b.dataset.confirm) return post("hl/drop", { player: b.dataset.drop }, "Player dropped");
    b.dataset.confirm = "1";
    b.textContent = "Confirm drop?";
  }));
  body.querySelectorAll("[data-ir]").forEach((b) => (b.onclick = () => post("hl/reserve", { player: b.dataset.ir, on: true }, "Moved to IR")));
  body.querySelectorAll("[data-taxi]").forEach((b) => (b.onclick = () => post("hl/taxi", { player: b.dataset.taxi, on: true }, "Moved to the taxi squad")));
  body.querySelectorAll("[data-promote]").forEach((b) => (b.onclick = () => post("hl/taxi", { player: b.dataset.promote, on: false }, "Promoted to the active roster")));
  body.querySelectorAll("[data-act]").forEach((b) => (b.onclick = () => post("hl/reserve", { player: b.dataset.act, on: false }, "Activated")));
  body.querySelectorAll("[data-cancel]").forEach((b) => (b.onclick = () => post("hl/cancel", { txn: b.dataset.cancel }, "Claim cancelled")));
}
