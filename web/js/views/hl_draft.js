import * as L from "../lib.js";

// Draft room: on-the-clock banner, best available players, the board, your picks. Refreshes itself while drafting.
const st = { pos: "ALL", q: "" };

export async function render(body, ctx, schedule) {
  const { lid } = ctx;
  const d = await L.api("hl/draft", { id: lid });
  const dr = d.draft;
  const clock = d.clock;
  const mine = d.me && clock && clock.roster_id === d.me.roster_id;
  const label = (c) => `${c.round}.${String(c.slot).padStart(2, "0")}`;
  const onClock = clock ? d.order.find((o) => o.roster_id === clock.roster_id)?.team_name : null;
  const avail = d.available.filter((x) => (st.pos === "ALL" || x.pos === st.pos) && (!st.q || x.name.toLowerCase().includes(st.q.toLowerCase())));
  const bySlot = {};
  d.picks.forEach((p) => { bySlot[`${p.round}:${p.draft_slot}`] = p; });

  body.innerHTML = `
    <section class="card" style="${mine ? "border-color:var(--accent)" : ""}">
      <div class="card-head">
        <div><div class="eyebrow">${dr.status === "pre_draft" ? "Before the draft" : dr.status === "complete" ? "Draft complete" : `Pick ${label(clock)} of ${d.rounds} rounds`}</div>
          <h2 style="font-size:1.35rem">${dr.status === "drafting" ? (mine ? "You're on the clock" : `${L.esc(onClock)} is on the clock`) : dr.status === "complete" ? "Every team is set" : "Waiting for the commissioner"}</h2></div>
        <div class="toolbar">
          ${dr.status === "pre_draft" && d.commissioner ? `<button class="btn primary" id="d-start">Start the draft</button>` : ""}
          ${dr.status === "drafting" && d.me ? `<label class="check" title="Huddle picks the best available player whenever you're on the clock"><input type="checkbox" id="d-auto" ${d.me.autopick ? "checked" : ""}> Autopick for me</label>` : ""}
          ${dr.status === "drafting" && d.can_pick ? `<button class="btn" id="d-autopick">${mine ? "Pick for me" : "Commissioner: autopick this pick"}</button>` : ""}
        </div>
      </div>
      ${dr.status === "pre_draft" ? `<p class="small muted" style="margin:0">${d.open_seats ? `${d.open_seats} open seat${d.open_seats === 1 ? "" : "s"} will become computer-run teams when the draft starts. ` : ""}The order is random. It's a ${d.rounds}-round snake draft; computer teams pick instantly.</p>` : ""}
      <div id="d-msg"></div>
    </section>
    <div class="grid g3">
      <section class="card span2"><div class="card-head"><h2>Best available</h2><span class="sub">Ranked by projected points over a replacement-level starter, in this league's scoring</span></div>
        <div class="toolbar" style="margin-bottom:8px">${L.seg("dpos", ["ALL", "QB", "RB", "WR", "TE", "K", "DEF"].map((p) => [p, p === "ALL" ? "All" : p]), st.pos)}
          <input type="search" id="d-q" placeholder="Search" value="${L.esc(st.q)}" style="width:160px"></div>
        <div class="table-wrap" style="max-height:520px;overflow-y:auto"><table class="data"><thead><tr><th class="n">Rk</th><th>Player</th><th class="n" title="Projected points for the league's season">Proj</th><th></th></tr></thead>
          <tbody>${avail.slice(0, 150).map((x) => `<tr><td class="n">${x.rank}</td><td>${L.playerCell(x)}</td><td class="n">${L.n(x.proj, 0)}</td>
            <td>${dr.status === "drafting" && d.can_pick ? `<button class="btn sm ${mine ? "primary" : ""}" data-pick="${x.id}">Draft</button>` : ""}</td></tr>`).join("")}</tbody></table></div></section>
      <section class="card"><div class="card-head"><h2>Your team</h2><span class="sub">${d.my_picks.length} of ${d.rounds}</span></div>
        <div class="list">${d.my_picks.map((p) => `<div class="li"><span class="rank-n">${p.round}.${String(p.draft_slot).padStart(2, "0")}</span>
          <div class="grow">${L.esc(p.metadata.first_name)} ${L.esc(p.metadata.last_name)}</div>${L.posTag(p.metadata.position)}</div>`).join("") || `<div class="muted small">No picks yet.</div>`}</div></section>
    </div>
    ${dr.status !== "pre_draft" ? `<section class="card"><div class="card-head"><h2>Draft board</h2><span class="sub">Snake order: rounds reverse direction</span></div>
      <div class="table-wrap"><table class="data board"><thead><tr><th>Rd</th>${d.order.map((o) => `<th>${L.esc(o.team_name)}</th>`).join("")}</tr></thead>
      <tbody>${Array.from({ length: d.rounds }, (_, i) => i + 1).map((rd) => `<tr><td class="n muted">${rd}</td>${d.order.map((o) => {
        const p = bySlot[`${rd}:${o.slot}`];
        const now = clock && clock.round === rd && clock.slot === o.slot;
        return `<td class="${now ? "board-now" : ""}">${p ? `<span class="pos ${L.esc(p.metadata.position)}">${L.esc(p.metadata.position)}</span> <span class="small">${L.esc(p.metadata.first_name[0] || "")}. ${L.esc(p.metadata.last_name)}</span>` : now ? `<span class="small" style="color:var(--accent)">On the clock</span>` : ""}</td>`;
      }).join("")}</tr>`).join("")}</tbody></table></div></section>` : ""}`;

  const act = async (path, payload, msg) => {
    try { await L.api(path, {}, { id: lid, ...payload }); if (msg) L.toast(msg); render(body, ctx, schedule); }
    catch (err) { body.querySelector("#d-msg").innerHTML = L.errorBox(err); }
  };
  body.querySelector("#d-start")?.addEventListener("click", () => act("hl/draft/start", {}, "The draft is on!"));
  body.querySelector("#d-autopick")?.addEventListener("click", () => act("hl/draft/pick", { auto: true }));
  body.querySelector("#d-auto")?.addEventListener("change", (e) => act("hl/draft/autopick", { roster: d.me.roster_id, on: e.target.checked }));
  body.querySelectorAll("[data-pick]").forEach((b) => (b.onclick = () => act("hl/draft/pick", { player: b.dataset.pick })));
  L.onSeg(body, { dpos: (v) => { st.pos = v; render(body, ctx, schedule); } });
  let tm;
  body.querySelector("#d-q").oninput = (e) => { clearTimeout(tm); tm = setTimeout(() => { st.q = e.target.value; render(body, ctx, schedule); }, 300); };
  if (dr.status === "drafting") {  // keep the room live while other people pick
    const refresh = () => {
      if (!location.hash.startsWith(`#hl/${lid}/draft`)) return;
      if (document.activeElement === body.querySelector("#d-q")) { schedule(refresh, 2500); return; }  // don't interrupt typing
      render(body, ctx, schedule);
    };
    schedule(refresh, 2500);
  } else if (dr.status === "complete" && ctx.lg.status === "drafting") {
    ctx.rerender();
  }
}
