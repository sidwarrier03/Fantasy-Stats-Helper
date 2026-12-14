import * as L from "../lib.js";
import { txnLine } from "./hleague.js";

// Trades tab: offers you've received and sent, a trade builder with a fairness check, and trade history.
const P = 1.3;  // same consolidation premium as the Trade Calculator
const adjusted = (vals) => (vals.length ? Math.pow(vals.reduce((a, v) => a + Math.pow(Math.max(0, v), P), 0), 1 / P) : 0);

export async function render(body, ctx, extra) {
  const { lid, lg } = ctx;
  const d = await L.api("hl/trades", { id: lid });
  const mine = d.teams.find((t) => t.you);
  const others = d.teams.filter((t) => !t.you);
  const st = { to: +(extra[0] || others[0]?.roster_id || 0), give: new Set(), get: new Set(extra[1] ? [extra[1]] : []) };
  const open = lg.status === "in_season" && d.week <= d.deadline;
  const useValue = lg.mode === "live" && mine?.players.some((p) => p.value);
  const offer = (t, incoming) => `<div class="li"><div class="grow">${txnLine(t).replace(/^<div class="li">|<\/div>$/g, "")}</div>
      ${incoming ? `<button class="btn sm primary" data-accept="${t.id}">Accept</button><button class="btn sm ghost" data-reject="${t.id}">Reject</button>`
        : `<button class="btn sm ghost" data-cancel="${t.id}">Cancel offer</button>`}</div>`;

  body.innerHTML = `
    ${d.incoming.length ? `<section class="card"><div class="card-head"><h2>Offers for you</h2><span class="sub">${d.incoming.length} waiting</span></div><div class="list">${d.incoming.map((t) => offer(t, true)).join("")}</div></section>` : ""}
    ${d.outgoing.length ? `<section class="card"><div class="card-head"><h2>Offers you sent</h2></div><div class="list">${d.outgoing.map((t) => offer(t, false)).join("")}</div></section>` : ""}
    ${mine ? `<section class="card"><div class="card-head"><h2>Propose a trade</h2>
        <span class="sub">${open ? `Deadline: week ${d.deadline}` : lg.status !== "in_season" ? "Trades open during the season" : `The deadline (week ${d.deadline}) has passed`}</span></div>
      ${open ? `<div class="toolbar" style="margin-bottom:12px"><label class="check">Trade with <select id="tr-to">${others.map((t) => `<option value="${t.roster_id}" ${t.roster_id === st.to ? "selected" : ""}>${L.esc(t.team_name)}</option>`).join("")}</select></label>
        <span class="small muted">Computer teams answer right away, and only accept trades that help them.</span></div>
        <div class="trade-grid"><div id="tr-mine"></div><div id="tr-theirs"></div></div>
        <div id="tr-sum" style="margin-top:12px"></div>` : ""}</section>` : ""}
    <section class="card"><div class="card-head"><h2>Trade history</h2></div><div class="list">${d.history.map(txnLine).join("") || `<div class="muted small">No trades yet.</div>`}</div></section>`;

  const metric = (p) => (useValue ? p.value || 0 : p.ros);
  const col = (team, set, side) => `<h3 style="margin-bottom:8px">${side === "give" ? "You give" : `You get from ${L.esc(team.team_name)}`}</h3>
    <div class="list">${team.players.map((p) => `<label class="li clickable" style="cursor:pointer"><input type="checkbox" data-${side}="${p.id}" ${set.has(p.id) ? "checked" : ""}>
      ${L.avatar(p.id, p.name)}<div class="grow"><div>${L.esc(p.name)}</div><div class="small muted">${L.posTag(p.pos)} ${L.esc(p.team || "FA")}</div></div>
      <span class="right small">ROS ${L.n(p.ros)}${p.value ? `<div class="muted">value ${L.int(p.value)}</div>` : ""}</span></label>`).join("")}</div>`;
  const draw = () => {
    if (!open || !mine) return;
    const them = d.teams.find((t) => t.roster_id === st.to);
    body.querySelector("#tr-mine").innerHTML = col(mine, st.give, "give");
    body.querySelector("#tr-theirs").innerHTML = col(them, st.get, "get");
    const g = mine.players.filter((p) => st.give.has(p.id)), r = them.players.filter((p) => st.get.has(p.id));
    const gv = adjusted(g.map(metric)), rv = adjusted(r.map(metric));
    const diff = (rv - gv) / Math.max(gv, rv, 1);
    const verdict = !g.length && !r.length ? "Pick players on both sides" : Math.abs(diff) <= 0.05 ? "Fair trade" : diff > 0 ? "You come out ahead" : "You give up more";
    body.querySelector("#tr-sum").innerHTML = `<div class="toolbar"><span class="pill ${Math.abs(diff) <= 0.05 ? "accent" : diff > 0 ? "good" : "bad"}">${verdict}</span>
      <span class="small muted">${useValue ? "Trade value" : "Rest-of-season points"}: you give ${L.int(gv)}, you get ${L.int(rv)} (adjusted so one star counts for more than several lesser players)</span>
      <span class="grow"></span><button class="btn primary" id="tr-send" ${g.length || r.length ? "" : "disabled"}>Send offer</button></div><div id="tr-msg"></div>`;
    body.querySelector("#tr-send")?.addEventListener("click", async () => {
      try {
        const res = await L.api("hl/trade", {}, { id: lid, roster: mine.roster_id, to_roster: st.to, give: [...st.give], get: [...st.get] });
        const status = res.result?.status;
        L.toast(status === "complete" ? "Trade accepted!" : status === "rejected" ? "They turned it down" : "Offer sent");
        render(body, ctx, []);
      } catch (err) { body.querySelector("#tr-msg").innerHTML = L.errorBox(err); }
    });
  };
  draw();
  body.querySelector("#tr-to")?.addEventListener("change", (e) => { st.to = +e.target.value; st.get.clear(); draw(); });
  body.onchange = (e) => {  // one handler, replaced on every redraw
    const x = e.target;
    if (x.dataset.give) { x.checked ? st.give.add(x.dataset.give) : st.give.delete(x.dataset.give); draw(); }
    if (x.dataset.get) { x.checked ? st.get.add(x.dataset.get) : st.get.delete(x.dataset.get); draw(); }
  };
  const act = async (path, payload, msg) => {
    try { await L.api(path, {}, { id: lid, ...payload }); L.toast(msg); render(body, ctx, []); } catch (err) { L.toast(err.message); }
  };
  body.querySelectorAll("[data-accept]").forEach((b) => (b.onclick = () => act("hl/trade/respond", { txn: b.dataset.accept, action: "accept" }, "Trade accepted")));
  body.querySelectorAll("[data-reject]").forEach((b) => (b.onclick = () => act("hl/trade/respond", { txn: b.dataset.reject, action: "reject" }, "Trade rejected")));
  body.querySelectorAll("[data-cancel]").forEach((b) => (b.onclick = () => act("hl/cancel", { txn: b.dataset.cancel }, "Offer cancelled")));
}
