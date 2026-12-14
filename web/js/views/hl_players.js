import * as L from "../lib.js";

// Players tab: the league's player pool with Huddle stats, and add / claim / trade actions.
const st = { pos: "ALL", q: "", avail: "available" };

export async function render(body, ctx, extra) {
  const { lid, lg } = ctx;
  if (extra[0]) { st.q = decodeURIComponent(extra[0]); st.avail = "all"; }
  if (lg.status !== "in_season") {
    body.innerHTML = `<div class="card empty">${lg.status === "complete" ? "The season is over." : "Free agency opens after the draft. Until then, see the draft room."}</div>`;
    return;
  }
  const d = await L.api("hl/players", { id: lid, pos: st.pos, q: st.q, avail: st.avail });
  const live = lg.mode === "live";
  body.innerHTML = `
    <section class="card">
      <div class="toolbar">
        ${L.seg("pos", ["ALL", "QB", "RB", "WR", "TE", "K", "DEF"].map((p) => [p, p === "ALL" ? "All" : p]), st.pos)}
        ${L.seg("avail", [["available", "Available"], ["all", "All players"]], st.avail)}
        <input type="search" id="p-q" placeholder="Search players" value="${L.esc(st.q)}" style="width:180px">
        <span class="grow"></span>
        ${d.me ? `<span class="small muted">${d.me.full ? "Your roster is full: adding someone means dropping someone." : "You have an open roster spot."}${d.faab ? ` · FAAB left $${d.me.budget_left}` : ""}</span>` : ""}
      </div>
      <div id="p-action"></div>
    </section>
    <section class="card"><div id="p-tbl"></div>
      <p class="small muted" style="margin:10px 0 0">Points are in this league's scoring. PPG and Last 3 count games before week ${d.week}${lg.mode === "replay" ? " (so a replay never shows the future)" : ""}. ROS = projected points for the rest of this league's season. <b>W</b> = on waivers: put in a claim, processed ${live ? "Wednesday" : "when the week is played"}.</p></section>`;
  const action = (r) => {
    if (r.status === "rostered") {
      return r.owner_roster === d.me?.roster_id ? `<span class="pill accent">Yours</span>`
        : `<a class="btn sm ghost" href="#hl/${lid}/trades/${r.owner_roster}/${r.id}" title="Offer a trade for him">${L.esc(r.owner)}</a>`;
    }
    if (!d.me) return "";
    return r.status === "waivers" ? `<button class="btn sm" data-claim="${r.id}">Claim</button>` : `<button class="btn sm primary" data-add="${r.id}">Add</button>`;
  };
  const table = L.dataTable(body.querySelector("#p-tbl"), {
    rows: d.rows, sort: "ros", page: 60,
    columns: [
      { key: "name", label: "Player", asc: true, render: (r) => L.playerCell(r, { meta: `${L.posTag(r.pos)} ${L.esc(r.team || "FA")}${r.status === "waivers" ? ' <span class="pill warn" style="padding:0 5px">W</span>' : ""}` }) },
      { key: "opp", label: `Wk ${d.week}`, render: (r) => (r.bye ? `<span class="pill">Bye</span>` : r.opp ? `${r.home === false ? "@" : "vs"} ${L.esc(r.opp)}` : "–") },
      { key: "proj", label: "Proj", num: true, title: "Projected points this week" },
      { key: "ros", label: "ROS", num: true, title: "Projected points for the rest of the league's season" },
      { key: "ppg", label: "PPG", num: true },
      { key: "l3", label: "Last 3", num: true },
      { key: "gp", label: "GP", num: true, d: 0 },
      ...(live ? [{ key: "adds_24h", label: "Adds 24h", num: true, fmt: L.int, title: "How many Sleeper leagues added him in the last day" }] : []),
      { key: "act", label: "", sort: false, render: action },
    ],
  });
  L.onSeg(body, { pos: (v) => { st.pos = v; render(body, ctx, []); }, avail: (v) => { st.avail = v; render(body, ctx, []); } });
  let tm;
  body.querySelector("#p-q").oninput = (e) => { clearTimeout(tm); tm = setTimeout(() => { st.q = e.target.value; render(body, ctx, []); }, 350); };
  const box = body.querySelector("#p-action");
  const open = (pid, isClaim) => {
    const r = d.rows.find((x) => x.id === pid);
    box.innerHTML = `<div class="note" style="margin-top:12px;display:grid;gap:8px">
      <div><b>${isClaim ? "Claim" : "Add"} ${L.esc(r.name)}</b> (${L.esc(r.pos)} ${L.esc(r.team || "")}) · ROS ${L.n(r.ros)}</div>
      <div class="toolbar">
        <label class="check">Drop <select id="a-drop"><option value="">${d.me.full ? "Choose a player to drop" : "Nobody (I have room)"}</option>
          ${d.me.players.map((p) => `<option value="${p.id}">${L.esc(p.name)} · ${L.esc(p.pos || "")}</option>`).join("")}</select></label>
        ${isClaim && d.faab ? `<label class="check">Bid $<input type="number" id="a-bid" min="0" max="${d.me.budget_left}" value="0" style="width:70px"></label>` : ""}
        <button class="btn primary" id="a-go">${isClaim ? "Submit claim" : "Add player"}</button><button class="btn ghost" id="a-x">Cancel</button>
      </div><div id="a-msg"></div></div>`;
    box.querySelector("#a-x").onclick = () => { box.innerHTML = ""; };
    box.querySelector("#a-go").onclick = async () => {
      const drop = box.querySelector("#a-drop").value || null;
      try {
        await L.api(isClaim ? "hl/claim" : "hl/add", {}, { id: lid, roster: d.me.roster_id, add: pid, drop, bid: +(box.querySelector("#a-bid")?.value || 0) });
        L.toast(isClaim ? "Claim submitted" : `${r.name} added`);
        render(body, ctx, []);
      } catch (err) { box.querySelector("#a-msg").innerHTML = L.errorBox(err); }
    };
  };
  body.querySelector("#p-tbl").addEventListener("click", (e) => {
    const a = e.target.closest("[data-add],[data-claim]");
    if (!a) return;
    if (a.dataset.add && !d.me.full) {  // room on the roster: add straight away
      L.api("hl/add", {}, { id: lid, roster: d.me.roster_id, add: a.dataset.add }).then(() => { L.toast("Player added"); render(body, ctx, []); })
        .catch((err) => L.toast(err.message));
      return;
    }
    open(a.dataset.add || a.dataset.claim, !!a.dataset.claim);
    box.scrollIntoView({ behavior: "smooth", block: "nearest" });
  });
  void table;
}
