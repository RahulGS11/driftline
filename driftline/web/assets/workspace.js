"use strict";

const $ = (id) => document.getElementById(id);
const html = (name) => document.createElement(name);
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
const n = (value) => Intl.NumberFormat().format(value ?? 0);
const pct = (value) => Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : "—";
const recallText = (metrics) => metrics.recall == null ? "N/A – no positive cases" : pct(metrics.recall);
const stamp = (value) => {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : `${date.toISOString().slice(0, 10)} ${date.toISOString().slice(11, 16)}`;
};
const amount = (cents, currency) => `${esc(currency)} ${Intl.NumberFormat("en-SG", {minimumFractionDigits:2,maximumFractionDigits:2}).format(cents / 100)}`;
const iconPaths = {
  dashboard:'<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  ledger:'<path d="M3 8h17m-4-4 4 4-4 4M21 16H4m4-4-4 4 4 4"/>',
  alert:'<path d="M10.3 4.2 2.8 17.1a2 2 0 0 0 1.7 3h15a2 2 0 0 0 1.7-3L13.7 4.2a2 2 0 0 0-3.4 0ZM12 9v4m0 4h.01"/>',
  rule:'<path d="M4 6h16M4 12h16M4 18h16"/><circle cx="8" cy="6" r="2" fill="currentColor"/><circle cx="15" cy="12" r="2" fill="currentColor"/><circle cx="10" cy="18" r="2" fill="currentColor"/>',
  lab:'<path d="M9 3h6m-5 0v6l-6 9a2 2 0 0 0 2 3h12a2 2 0 0 0 2-3l-6-9V3M7 15h10"/>',
  audit:'<path d="M6 3h9l4 4v14H6zM14 3v5h5M9 12h7m-7 4h7"/>',
  upload:'<path d="M12 16V4m-4 4 4-4 4 4M4 15v5h16v-5"/>',
  chart:'<path d="M3 19h18M6 15l4-4 4 1 5-7"/>',
  accounts:'<circle cx="9" cy="8" r="3"/><path d="M3 20v-2a4 4 0 0 1 4-4h4a4 4 0 0 1 4 4v2m2-15a3 3 0 0 1 0 6m3 9v-2a4 4 0 0 0-3-4"/>',
  arrow:'<path d="M5 12h14m-6-6 6 6-6 6"/>',
  close:'<path d="m6 6 12 12M18 6 6 18"/>',
  download:'<path d="M12 4v12m-4-4 4 4 4-4M4 16v4h16v-4"/>',
  refresh:'<path d="M19.4 8A8 8 0 1 0 20 14m0-10v5h-5"/>',
};
const icon = (key) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${iconPaths[key] || ""}</svg>`;
const pages = {
  overview:["Overview","dashboard"], transactions:["Transactions","ledger"], alerts:["Alert queue","alert"],
  rules:["Rule library","rule"], lab:["Optimisation lab","lab"], audit:["Audit centre","audit"],
};
const state = {
  data:null, dataset:"", page:"overview", demoBusy:false, overview:{},
  transactions:{page:1}, selectedRule:"R001", labMode:"investigation", activeReport:null,
  importFile:null, importMeta:null, model:null, job:null, trace:[], ticket:0, manual:null,
};
const defaultObjective = "Find the main sources of false positives and test ways to reduce review workload.";
const label = (id) => state.data.rules.find((rule) => rule.id === id);
const activeDataset = () => state.data?.datasets.find((item) => item.id === state.dataset);
const button = (caption, action, options={}) => `<button type="button" class="button ${options.class || ""}" data-action="${action}" ${options.value !== undefined ? `data-value="${esc(options.value)}"` : ""} ${options.disabled ? "disabled" : ""}>${options.icon ? icon(options.icon) : ""}${esc(caption)}</button>`;
const table = (headers, rows) => `<div class="table-wrap"><table><thead><tr>${headers.map((name) => `<th>${esc(name)}</th>`).join("")}</tr></thead><tbody>${rows.length ? rows.map((row) => `<tr>${row.map((cell) => `<td>${cell}</td>`).join("")}</tr>`).join("") : `<tr><td colspan="${headers.length}" class="muted">No records match this view.</td></tr>`}</tbody></table></div>`;
const tag = (text, style="") => `<span class="tag ${style}">${esc(text)}</span>`;
const linkButton = (text, action, value) => `<button type="button" class="link-button" data-action="${action}" data-value="${esc(value)}">${esc(text)}</button>`;
const heading = (title, description, actions="") => `<div class="heading"><div><h1>${esc(title)}</h1><p>${esc(description)}</p></div><div class="heading-actions">${actions}</div></div>`;
const field = (title, markup, cls="") => `<label class="field ${cls}"><span>${esc(title)}</span>${markup}</label>`;
const select = (name, options, value) => `<select name="${esc(name)}">${options.map(([key, title]) => `<option value="${esc(key)}"${String(key) === String(value ?? "") ? " selected" : ""}>${esc(title)}</option>`).join("")}</select>`;
const empty = (message, action="") => `<div class="empty-block"><p>${esc(message)}</p>${action ? `<div class="inline" style="margin-top:10px">${action}</div>` : ""}</div>`;
const ruleOpts = () => state.data.rules.map((r) => [r.id, `${r.id} · ${r.name}`]);
const configText = (rule, pair) => `${rule.labels[0]} ${pair[0]} · ${rule.labels[1]} ${pair[1]}`;
const dateRange = (entry) => `${stamp(entry.first_at).slice(0, 10)} to ${stamp(entry.last_at).slice(0,10)}`;
const shortDate = new Intl.DateTimeFormat("en-US",{month:"short",day:"numeric",timeZone:"UTC"});
function heroDates(entry) {
  const first = new Date(entry.first_at), last = new Date(entry.last_at);
  const firstYear = first.getUTCFullYear(), lastYear = last.getUTCFullYear();
  const start = shortDate.format(first) + (firstYear === lastYear ? "" : `, ${firstYear}`);
  const end = `${shortDate.format(last)}, ${lastYear}`;
  return stamp(first).slice(0,10) === stamp(last).slice(0,10) ? end : `${start} – ${end}`;
}
function oldestAge(at) {
  const days = Math.max(0, Math.floor((Date.now()-at)/86400000));
  return days < 1 ? "under 1 day" : `${n(days)} day${days === 1 ? "" : "s"}`;
}
const severity = (value) => tag(value, value === "High" ? "warn" : value === "Low" ? "good" : "neutral");
const submit = (title) => `<button type="submit" class="button primary">${esc(title)}</button>`;
const params = (data) => new URLSearchParams(Object.entries(data).filter(([, value]) => value !== "" && value != null)).toString();
const reviewFilters = {run:"",severity:"High",status:"Open",sort:"oldest"};
const alertFilterNames = ["run","rule","severity","status","search","start","end","sort"];
function alertQueueRoute(filters) {
  const query = params(filters);
  // The empty run value is the queue's "Latest scan" option.
  return query ? `alerts?${filters.run === "" ? "run=&" : ""}${query}` : "alerts";
}
function alertFilters() {
  const query = new URLSearchParams(location.hash.split("?")[1]);
  const requestedPage = Number(query.get("page"));
  const filters = {page:Number.isInteger(requestedPage) && requestedPage >= 1 && requestedPage <= 1000 ? requestedPage : 1};
  for (const name of alertFilterNames) {
    if (query.has(name)) filters[name] = query.get(name);
  }
  if (filters.sort !== "oldest") delete filters.sort;
  return filters;
}

async function api(path, options) {
  const response = await fetch(`/api${path}`, options);
  if (!response.ok) {
    let message = response.statusText;
    try {
      const {detail} = await response.json();
      message = typeof detail === "string" ? detail : detail?.[0]?.msg || message;
    } catch (_) { /* A server error can have a plain-text body. */ }
    throw Object.assign(new Error(message), {status:response.status});
  }
  return response.json();
}
const post = (path, data={}) => api(path, {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(data)});
function toast(message) {
  $("toast").textContent = message;
  $("toast").hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => $("toast").hidden = true, 4500);
}
function errorAt(container, message) {
  container.innerHTML = `<div class="callout bad" role="alert">${esc(message)}</div>`;
}
function dialog(title, content, footer="") {
  const item = $("dialog");
  $("dialog-content").innerHTML = `<header class="dialog-head"><h2 id="dialog-title">${esc(title)}</h2>
    <button class="button icon-only" aria-label="Close dialog" data-action="close-dialog">${icon("close")}</button></header>
    <div class="dialog-body">${content}<div id="dialog-error"></div></div>${footer ? `<footer class="dialog-foot">${footer}</footer>` : ""}`;
  if (!item.open) item.showModal();
}
function closeDialog() { $("dialog").close(); }
function updateNav() {
  $("current-page").textContent = pages[state.page][0];
  $("navigation").innerHTML = [["Monitoring",["overview","transactions","alerts"]],["Rule optimisation",["rules","lab","audit"]]]
    .map(([group, items]) => `<div class="navgroup">${group}</div>${items.map((id) => `<a class="navlink ${state.page === id ? "active" : ""}" href="#${id}" aria-label="${pages[id][0]}" ${state.page === id ? 'aria-current="page"' : ""}>${icon(pages[id][1])}<span>${pages[id][0]}</span>${state.page === id ? '<span class="navmark"></span>' : ""}</a>`).join("")}`).join("");
}
function paintDatasets() {
  $("dataset").innerHTML = state.data.datasets.length
    ? state.data.datasets.map((entry) => `<option value="${entry.id}" ${entry.id === state.dataset ? "selected" : ""}>${esc(entry.name)}</option>`).join("")
    : '<option value="">Choose a dataset</option>';
}
function selectDataset(id) {
  state.dataset = id;
  localStorage.setItem("driftline.dataset", id);
  state.overview = {};
  state.transactions = {page:1};
  state.manual = null;
  paintDatasets();
}
async function refreshData() {
  state.data = await api("/data");
  if (!state.data.datasets.some((entry) => entry.id === state.dataset)) {
    selectDataset(state.data.datasets[0]?.id || "");
  } else paintDatasets();
}
function goto(page) {
  if (location.hash !== `#${page}`) location.hash = page;
  else renderPage();
}
async function renderPage() {
  const page = location.hash.slice(1).split("?")[0];
  const nextPage = Object.hasOwn(pages, page) ? page : "overview";
  if (nextPage !== state.page) window.scrollTo(0,0);
  state.page = nextPage;
  updateNav();
  const ticket = ++state.ticket;
  $("main").innerHTML = '<div class="page-loading"><i class="spinner"></i> Loading workspace…</div>';
  try {
    const render = {overview:renderOverview,transactions:renderTransactions,alerts:renderAlerts,
                    rules:renderRules,lab:renderLab,audit:renderAudit}[state.page];
    const result = await render();
    if (ticket !== state.ticket) return;
    $("main").innerHTML = result.html || result;
    if (result.after) result.after();
    if (state.scrollToReport && $("investigation-report")) {
      state.scrollToReport = false;
      $("investigation-report").scrollIntoView({block:"start",behavior:"instant"});
    }
  } catch (error) {
    if (ticket !== state.ticket) return;
    errorAt($("main"), error.message);
    $("main").insertAdjacentHTML("beforeend", button("Try again","retry"));
  }
}
const dashboardFilters = () => `<form class="toolbar" data-form="overview">
  ${field("From (UTC)", `<input name="start" type="date" value="${esc(state.overview.start)}">`)}
  ${field("Before (UTC)", `<input name="end" type="date" value="${esc(state.overview.end)}">`)}
  ${field("Detection rule",select("rule",[["","All rules"],...ruleOpts()],state.overview.rule))}
  ${field("Severity",select("severity",[["","All severities"],...["High","Medium","Low"].map((x)=>[x,x])],state.overview.severity))}
  <div class="grow"></div>${submit("Apply filters")}${button("Clear","clear-overview")}
</form>`;
function kpi(title, value, detail, glyph) {
  return `<div class="kpi"><div class="kpi-top">${esc(title)}<span class="kpi-icon">${icon(glyph)}</span></div><strong>${esc(value)}</strong><small class="muted">${esc(detail)}</small></div>`;
}
function barList(rows, max) {
  return rows.length ? rows.map(([name, value, formatted]) => `<div class="bar-item"><label>${esc(name)}</label><span>${esc(formatted ?? n(value))}</span>
    <div class="bar-track" aria-hidden="true"><i style="width:${Math.min(100, (value || 0) / (max || 1) * 100)}%"></i></div></div>`).join("") : '<p class="muted">No alerts match these filters.</p>';
}
function pooled() {
  const sums = {tp:0,fp:0,fn:0,tn:0};
  for (const rule of state.data.rules) {
    for (const key of Object.keys(sums)) sums[key] += rule.active.metrics[key];
  }
  const {tp,fp,fn,tn} = sums;
  return [pct(tp/(tp+fp)),pct(tp/(tp+fn)),pct(fp/(fp+tn))];
}
function alertRows(rows) {
  return rows.map((row) => [linkButton(`${row.rule} · ${row.account}`,"open-alert",row.id),
    severity(row.severity), esc(row.segment), esc(stamp(row.at)), tag(row.status || "Open",row.status ? "good" : "")]);
}
const alertHeaders = ["Rule / account","Severity","Segment","Trigger time (UTC)","Disposition"];
async function renderOverview() {
  const entry = activeDataset();
  const [overview, audit] = await Promise.all([entry ? api(`/overview/${entry.id}?${params(state.overview)}`) : null, api("/audit")]);
  const [precision,recall,fpr] = pooled();
  const pending = audit.proposals.filter((item) => item.status === "Pending");
  const review = state.data.rules.filter((rule) => rule.active.metrics.recall < state.data.floor
    || rule.active.metrics.false_positive_rate > 0.25);
  const subTitle = entry ? `Scan results for ${entry.name}. Review flagged activity or import your own records.` : "Start with the synthetic demo or upload a CSV to run three explainable SQL monitoring rules.";
  const attention = overview?.needs_attention ?? {count:0,oldest_at:null};
  const intro = `<section class="hero"><div><div class="eyebrow"><span class="live-dot"></span> Transaction monitoring</div>
    <h1>Financial Crime Overview</h1><p>${esc(subTitle)}</p><div class="inline">
    ${button("Import transaction file","open-import",{class:"hero-primary",icon:"upload"})}
    ${entry ? button("Browse alert queue","nav",{value:"alerts",class:"hero-secondary",icon:"arrow"}) : button("Load demo","load-demo",{class:"hero-secondary",icon:"chart"})}</div></div>
    <div class="hero-meta"><small>Needs attention</small><strong>${n(attention.count)}</strong>
    <small class="attention-label">Open high-severity alerts</small>
    ${attention.count ? `<small>Oldest: ${oldestAge(attention.oldest_at)}</small>` : "<small>No high-severity alerts open</small>"}
    ${entry ? `<div class="inline"><small class="hero-dates">${esc(heroDates(entry))}</small>${entry.source === "Demo" ? tag("Demo","good") : ""}</div>` : ""}
    ${attention.count ? `<a class="button hero-secondary" href="#${esc(alertQueueRoute(reviewFilters))}">Review now <span aria-hidden="true">→</span></a>` : ""}</div></section>`;
  const stats = overview ? `<div class="section-head data-context"><div><h2>Operational scan</h2>
    <p class="panel-sub">${esc(entry.name)} · ${overview.active_run ? `Latest scan ${esc(stamp(overview.active_run.created_at))} UTC` : "No scans yet"}</p></div></div>
    ${dashboardFilters()}<div class="kpis">
    ${kpi("Transactions",n(overview.transactions),"Within the selected date range","ledger")}
    ${kpi("Alerts",n(overview.alerts),"All dispositions · matched filters","alert")}
    ${kpi("Open reviews",n(overview.open_alerts),"Alerts without a disposition · matched filters","audit")}
    ${kpi("Accounts",n(overview.accounts),"Unique sending or receiving IDs","accounts")}
    </div><p class="note"><b>Each new alert starts open.</b> It counts as one open review until an analyst records a disposition.</p>
    <div class="grid"><section class="panel"><div class="section-head"><div><h2>Alert activity</h2><p class="panel-sub">Daily triggered review windows · UTC · Select a date to inspect</p></div>${tag("Last scan","good")}</div>
    <div class="chart-wrap"><canvas id="activity" role="img" aria-label="Daily alert totals"></canvas><div id="chart-hover" class="chart-hover" hidden></div></div></section>
    <section class="panel"><div class="section-head"><div><h2>Alerts by detection rule</h2><p class="panel-sub">Current dataset and filters</p></div></div>
    ${barList(state.data.rules.map((r)=>[r.name,overview.by_rule[r.id] || 0]),Math.max(...Object.values(overview.by_rule),1))}
    <h3 style="margin-top:18px">Alert activity by segment</h3>${barList(Object.entries(overview.by_segment).sort((a,b)=>b[1]-a[1]).slice(0,5),Math.max(...Object.values(overview.by_segment),1))}</section></div>
    <section class="panel"><div class="section-head"><h2>Recent alerts</h2>${button("Open alert queue","nav",{value:"alerts",icon:"arrow"})}</div>
    ${table(alertHeaders,alertRows(overview.recent))}</section>` : empty("No transactions monitored yet.",
      button("Load demo","load-demo",{class:"primary"}) + button("Download CSV template","template"));
  const benchmark = `<div class="grid equal"><section class="panel"><div class="section-head"><div><h2>Synthetic validation benchmark</h2><p class="panel-sub">Active rules evaluated on a separate labelled synthetic cohort</p></div></div>
    <div class="pills">${tag(`Precision ${precision}`,"good")}${tag(`Recall ${recall}`,"good")}${tag(`False-positive rate ${fpr}`,"warn")}</div>
    ${barList(state.data.rules.map((r)=>[r.name,r.active.metrics.false_positive_rate,pct(r.active.metrics.false_positive_rate)]),1)}
    <p class="note">Bars show false-positive rate on the benchmark. Operational alerts and dispositions are shown in the scan above.</p>
    <details><summary>Precision and recall by rule</summary>${table(["Rule","Precision","Recall"],state.data.rules.map((r)=>[esc(r.id),pct(r.active.metrics.precision),pct(r.active.metrics.recall)]))}</details>
    ${review.length ? `<p class="note">Rules to review: ${review.map((r)=>linkButton(r.id,"open-rule",r.id)).join(" · ")}</p>` : ""}</section>
    <section class="panel"><div class="section-head"><div><h2>Optimisation activity</h2><p class="panel-sub">${n(pending.length)} pending analyst decisions</p></div>${button("View audit","nav",{value:"audit"})}</div>
    ${table(["Rule","Investigation (UTC)","Status"],audit.proposals.slice(0,5).map((row)=>[linkButton(row.rule_id,"view-report",row.id),esc(stamp(row.created_at)),tag(row.status,row.status === "Approved" ? "good" : "")]))}</section></div>`;
  return {html:intro+stats+benchmark,after:() => {if (overview) lineChart(overview.daily);}};
}
function lineChart(rows) {
  const canvas = $("activity"), hover = $("chart-hover");
  if (!canvas) return;
  const ctx = canvas.getContext("2d");
  let chart;
  const draw = (active) => {
    const size = canvas.getBoundingClientRect(), ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(size.width * ratio); canvas.height = Math.round(size.height * ratio);
    ctx.scale(ratio,ratio);
    const w = size.width, h = size.height, left = 30, right = 11, top = 10, bottom = 25;
    const plotW = w - left-right, plotH = h-top-bottom;
    const max = Math.max(4,...rows.map((item)=>item.alerts));
    const x = (index) => left + (rows.length <= 1 ? plotW/2 : index/(rows.length-1)*plotW);
    const y = (value) => top+plotH - value/max*plotH;
    chart = {left,plotW,x,y,rows};
    ctx.font = "11px Segoe UI, Arial"; ctx.fillStyle = "#617568"; ctx.strokeStyle = "#e1ebe3";
    for (let i=0;i<=4;i++) {
      const value = max*i/4;
      ctx.beginPath(); ctx.moveTo(left,y(value)); ctx.lineTo(w-right,y(value)); ctx.stroke();
      ctx.fillText(String(Math.round(value)),3,y(value)+4);
    }
    if (!rows.length) { ctx.fillText("No activity in the selected dates",left+10,top+40); return; }
    const ticks = [...new Set([0,Math.floor((rows.length-1)/2),rows.length-1])];
    ticks.forEach((i)=>ctx.fillText(rows[i].date.slice(5),Math.max(left,Math.min(w-43,x(i)-13)),h-5));
    const gradient = ctx.createLinearGradient(0,top,0,h-bottom);
    gradient.addColorStop(0,"#16987645"); gradient.addColorStop(1,"#1698760a");
    ctx.beginPath(); rows.forEach((row,i)=>{ if (i===0) ctx.moveTo(x(i),y(row.alerts)); else ctx.lineTo(x(i),y(row.alerts)); });
    ctx.lineTo(x(rows.length-1),y(0)); ctx.lineTo(x(0),y(0)); ctx.closePath(); ctx.fillStyle=gradient; ctx.fill();
    ctx.beginPath(); rows.forEach((row,i)=>{ if (i===0) ctx.moveTo(x(i),y(row.alerts)); else ctx.lineTo(x(i),y(row.alerts)); });
    ctx.strokeStyle="#08795c"; ctx.lineWidth=2; ctx.stroke();
    if (rows.length === 1 || active != null) {
      const i = active ?? 0;
      ctx.beginPath(); ctx.arc(x(i),y(rows[i].alerts),4,0,2*Math.PI); ctx.fillStyle="#08795c"; ctx.fill();
    }
  };
  draw();
  const nearestIndex = (event) => Math.max(0,Math.min(rows.length-1,
    Math.round((event.offsetX-chart.left)/chart.plotW*(rows.length-1))));
  canvas.onmousemove = (event) => {
    if (!rows.length) return;
    const i = nearestIndex(event);
    draw(i);
    hover.textContent = `${rows[i].date} · ${n(rows[i].alerts)} alerts · ${n(rows[i].transactions)} transactions`;
    hover.style.left = `${Math.max(0,Math.min(canvas.clientWidth-230,chart.x(i)-40))}px`;
    hover.style.top = "4px"; hover.hidden=false;
  };
  canvas.onmouseleave=()=>{hover.hidden=true;draw();};
  canvas.onclick=(event)=>{
    if (!rows.length) return;
    const date = rows[nearestIndex(event)].date;
    const tomorrow = new Date(new Date(date).getTime()+86400000).toISOString().slice(0,10);
    goto(alertQueueRoute({rule:state.overview.rule,severity:state.overview.severity,start:date,end:tomorrow}));
  };
  const observer = new ResizeObserver(()=>{if (canvas.isConnected) draw();else observer.disconnect();});
  observer.observe(canvas);
}
function pagination(total,page,action) {
  return `<div class="pagination"><span>${n(total)} ${total === 1 ? "record" : "records"} · Page ${page} of ${Math.max(1,Math.ceil(total/20))}</span><div class="inline">
    ${button("Previous",action,{value:page-1,disabled:page<=1})}${button("Next",action,{value:page+1,disabled:page*20>=total})}</div></div>`;
}
async function renderTransactions() {
  const entry = activeDataset();
  const title = heading("Transactions","Search the transaction ledger and import new files.",button("Import file","open-import",{class:"primary",icon:"upload"}));
  if (!entry) return title + empty("Choose a transaction file or load the demo.",button("Load demo","load-demo"));
  const filter = state.transactions;
  const rows = await api(`/transactions/${entry.id}?${params(filter)}`);
  return title+`<section class="panel"><div class="section-head"><div><h2>${esc(entry.name)}</h2><p class="panel-sub">${n(entry.rows)} imported · ${esc(dateRange(entry))} · ${n(entry.skipped)} unposted rows skipped</p></div>${tag(entry.source,"good")}</div>
    <form class="toolbar" data-form="transactions">${field("Search",`<input name="search" placeholder="Transaction or account ID" value="${esc(filter.search)}">`)}${submit("Search")}</form>
    ${table(["Transaction ID","Time (UTC)","Sender","Receiver","Amount","Account segment"], rows.rows.map((row)=>[esc(row.reference),esc(stamp(row.at)),esc(row.sender || "—"),esc(row.receiver || "—"),amount(row.cents,row.currency),esc(row.segment)]))}
    ${pagination(rows.total,filter.page,"transactions-page")}</section>`;
}
async function renderAlerts() {
  const entry = activeDataset(), filter = alertFilters();
  const title = heading("Alert Queue","Inspect flagged transactions, evidence and analyst dispositions.",entry ? button("Run monitoring scan","open-scan",{class:"primary",icon:"refresh"}) : "");
  if (!entry) return title+empty("Import transactions to generate alerts.",button("Import transactions","open-import",{class:"primary"}));
  const results = await api(`/alerts/${entry.id}?${params(filter)}`);
  const pickRun = results.runs.map((row)=>[row.id,`${stamp(row.created_at)} UTC · ${Object.values(row.counts).reduce((a,b)=>a+b,0)} alerts`]);
  return title+`<section class="panel"><div class="section-head"><div><h2>${esc(entry.name)}</h2><p class="panel-sub">Each scan records its rule versions and settings.</p></div></div>
    <form class="toolbar" data-form="alerts">
    ${field("Scan",select("run",[["","Latest scan"],...pickRun],filter.run))}
    ${field("Rule",select("rule",[["","All rules"],...ruleOpts()],filter.rule))}
    ${field("Severity",select("severity",[["","All severities"],...["High","Medium","Low"].map((v)=>[v,v])],filter.severity))}
    ${field("Disposition",select("status",[["","All dispositions"],["Open","Open"],...state.data.dispositions.map((v)=>[v,v])],filter.status))}
    ${field("Search",`<input name="search" placeholder="Account or transaction" value="${esc(filter.search)}">`)}
    ${field("From (UTC)", `<input name="start" type="date" value="${esc(filter.start)}">`)}
    ${field("Before (UTC)", `<input name="end" type="date" value="${esc(filter.end)}">`)}
    ${submit("Filter")}${button("Clear","clear-alerts")}</form>${table(alertHeaders,alertRows(results.rows))}
    ${pagination(results.total,filter.page,"alerts-page")}</section>`;
}
async function renderRules() {
  const search = state.ruleSearch || "";
  const rules = state.data.rules.filter((r)=>`${r.id} ${r.name} ${r.category}`.toLowerCase().includes(search.toLowerCase()));
  const selected = rules.find((r)=>r.id === state.selectedRule) || rules[0];
  const entry = activeDataset();
  const snapshot = entry ? await api(`/overview/${entry.id}`) : null;
  const run = snapshot?.active_run;
  return heading("Rule Library","Inspect detection logic, operational alert counts, and synthetic benchmarks.")+
    `<form class="toolbar" data-form="rule-search">${field("Search rules",`<input name="search" placeholder="Rule ID, name or category" value="${esc(search)}">`)}${submit("Search")}</form>
    <section class="panel scan-context"><div class="section-head"><div><h2>Latest operational scan</h2>
    <p class="panel-sub">${run ? `${esc(entry.name)} · Scanned ${esc(stamp(run.created_at))} UTC` : "Alert counts will appear after a dataset is scanned."}</p></div>${tag("Operational dataset","neutral")}</div>
    ${run ? table(["Rule","Rule version used in scan","Latest scan alerts"],rules.map((rule)=>[
      linkButton(`${rule.id} · ${rule.name}`,"open-rule",rule.id),
      run.versions[rule.id] ? `v${n(run.versions[rule.id].version)}` : "Not scanned",
      run.counts[rule.id] == null ? "—" : n(run.counts[rule.id]),
    ])) : ""}</section>
    <section class="panel benchmark-context"><div class="section-head"><div><h2>Synthetic validation benchmark</h2>
    <p class="panel-sub">Active rule versions evaluated on a separate labelled synthetic cohort.</p></div>${tag("Validation cohort","good")}</div>
    ${table(["Rule","Category","Current configuration","Validation alerts","Precision","Recall","Version / status","Version date (UTC)"],rules.map((rule)=>[
      linkButton(`${rule.id} · ${rule.name}`,"open-rule",rule.id),esc(rule.category),esc(configText(rule,[rule.active.lookback,rule.active.threshold])),
      n(rule.active.metrics.alerts),pct(rule.active.metrics.precision),recallText(rule.active.metrics),
      tag(`v${rule.active.version} · Active`,"good"),esc(stamp(rule.active.created_at)),
    ]))}</section>`+(selected ? `<div class="grid equal"><section class="panel"><div class="section-head"><div><h2>${esc(selected.name)}</h2><p class="panel-sub">${esc(selected.id)} · ${esc(selected.category)}</p></div>${severity(selected.severity)}</div>
    <p>${esc(selected.description)}</p><p class="note">${esc(selected.trigger)}</p><div class="callout">Current version v${selected.active.version} · ${esc(configText(selected,[selected.active.lookback,selected.active.threshold]))}</div>
    ${button("Investigate this rule","open-lab",{class:"primary",value:selected.id,icon:"lab"})}</section>
    <section class="panel benchmark-context"><div class="section-head"><div><h2>Validation performance by segment</h2><p class="panel-sub">Labelled synthetic validation cohort · ${esc(selected.id)} v${selected.active.version}</p></div></div>
    ${segmentMetricsTable(selected.active.segments)}</section></div>
    <section class="panel"><div class="section-head"><div><h2>Version history</h2><p class="panel-sub">Synthetic validation metrics over approved versions</p></div></div>
    ${table(["Version","Configuration","Validation alerts","Precision","Recall","False-positive rate","Created (UTC)","Investigation"],selected.history.map((version)=>[
      `v${version.version}`,esc(configText(selected,[version.lookback,version.threshold])),n(version.metrics.alerts),pct(version.metrics.precision),
      recallText(version.metrics),pct(version.metrics.false_positive_rate),esc(stamp(version.created_at)),version.proposal_id ? linkButton("View decision","view-report",version.proposal_id) : "Initial configuration",
    ]))}</section>` : "");
}
function segmentMetricsTable(segments, cohort="Validation") {
  return table(["Segment","Windows","Positive cases",`${cohort} alerts`,"False positives","Recall"],
    Object.entries(segments).map(([name,v])=>[esc(name),n(v.cases),n(v.tp+v.fn),n(v.alerts),n(v.fp),recallText(v)]));
}
const comparisonMetrics = [
  ["alerts","Alert windows",n,false],["precision","Precision",pct,true],
  ["recall","Recall",pct,true],["fp","False positives",n,false],
];
const detailMetrics = [
  ["tp","Detected cases",n,true],["fn","Missed cases",n,false],
  ["tn","True negatives",n,true],["false_positive_rate","False-positive rate",pct,false],
];

function configurationHeadline(rule, metrics) {
  const [lookback, threshold] = metrics.config;
  switch (rule.id) {
    case "R001": return [`More than ${n(threshold)} transactions`, `In a rolling ${n(lookback)}-minute window`];
    case "R002": return [`At least ${n(threshold)}% of the receipt`, `Outgoing value over ${n(lookback)} minutes`];
    case "R003": return [`At least ${n(threshold / 100)}× the historical mean`, `${n(lookback)}-day lookback`];
    default: return [configText(rule, metrics.config), ""];
  }
}

function configurationCard(rule, metrics, candidate) {
  const name = candidate ? "Candidate rule" : "Current rule";
  const [threshold, window] = metrics ? configurationHeadline(rule,metrics) : ["No candidate selected", ""];
  return `<div class="configuration-card${candidate ? " candidate-configuration" : ""}">
    <span class="configuration-label">${name}</span>
    <strong>${esc(threshold)}</strong>
    ${window ? `<small>${esc(window)}</small>` : ""}</div>`;
}

function metricDelta(before, after, rate, higherIsBetter) {
  if (!Number.isFinite(before) || !Number.isFinite(after)) return '<span class="muted">—</span>';
  const delta = rate ? Math.round((after-before)*1000)/10 : after-before;
  const sign = delta > 0 ? "+" : delta < 0 ? "−" : "";
  const style = delta === 0 ? "" : (delta > 0) === higherIsBetter ? "good" : "warn";
  return tag(`${sign}${rate ? Math.abs(delta).toFixed(1)+" pp" : n(Math.abs(delta))}`, style);
}

function comparisonTable(metrics,before,after,label) {
  return `<div class="table-wrap"><table class="comparison-table" aria-label="${label}">
    <thead><tr><th scope="col">Metric</th><th scope="col" class="num">Current</th>
    <th scope="col" class="num">Candidate</th><th scope="col" class="num">Change</th></tr></thead>
    <tbody>${metrics.map(([key,name,format,higherIsBetter])=>`<tr>
      <th scope="row">${name}</th>
      <td class="num">${format(before[key])}</td>
      <td class="num">${after ? format(after[key]) : "—"}</td>
      <td class="num">${metricDelta(before[key],after?.[key],format===pct,higherIsBetter)}</td>
    </tr>`).join("")}</tbody></table></div>`;
}

function comparison(rule,before,after) {
  return `<div class="rule-comparison"><div class="configuration-grid">
    ${configurationCard(rule,before,false)}${configurationCard(rule,after,true)}</div>
    ${comparisonTable(comparisonMetrics,before,after,"Rule performance comparison")}
    <details><summary>Additional backtest metrics</summary>
    ${comparisonTable(detailMetrics,before,after,"Additional backtest metrics")}</details></div>`;
}

const guardrailNames = {
  workload:"Alert workload",recall_floor:"Minimum recall",recall_loss:"Recall loss",precision_gain:"Precision gain",
};
const points = (value) => value == null ? "N/A" : `${(100 * value).toFixed(1)} pp`;
function backtestAssessment(before,after,checks,policy,stage) {
  const heldOut = stage === "held-out";
  const headline = stage === "legacy" ? "Historical verification"
    : heldOut ? (checks.passed ? "Candidate passed held-out verification" : "Retain the current rule")
    : (checks.passed ? "Candidate meets the comparison criteria" : "Candidate falls below the comparison criteria");
  const measurements = {
    workload:`${n(before.alerts)} → ${n(after.alerts)} alert windows · must decrease`,
    recall_floor:`${recallText(after)} · at least ${pct(policy.recall_floor)}`,
    recall_loss:`${points(checks.recall_loss)} · at most ${points(policy.max_recall_loss)}`,
    precision_gain:`${points(checks.precision_gain)} · at least ${points(policy.min_precision_gain)}`,
  };
  return `<div class="backtest-assessment ${checks.passed ? "assessment-pass" : "assessment-review"}">
    <div class="section-head"><h3>${headline}</h3>${tag(checks.passed ? "Guardrails passed" : "Guardrails unmet",checks.passed ? "good" : "warn")}</div>
    <div class="guardrail-grid">${Object.entries(checks.criteria).map(([key,passed])=>`<div>
      ${tag(passed ? "Pass" : "Unmet",passed ? "good" : "warn")}<b>${guardrailNames[key]}</b>
      <small>${measurements[key]}</small></div>`).join("")}</div>
    <p class="note">${stage === "legacy" ? "Historical evaluation under the earlier approval policy."
        : "Results calculated by SQL. Both validation and held-out verification must pass before analyst approval."}</p></div>`;
}
function legacyChecks(before,after,passed) {
  return {passed,criteria:{workload:after.alerts < before.alerts,recall_floor:after.recall != null && after.recall >= 0.9}};
}
function testedConfigurations(report,rule) {
  const trials = (report.trace || []).filter((step)=>step.tool === "backtest" && step.checks);
  if (!trials.length) return "";
  return `<details><summary>Tested configurations (${n(trials.length)})</summary>
    ${table(["Configuration","Alert windows","Precision","Recall","Validation outcome"],trials.map(({result,checks})=>[
      esc(configText(rule,result.config)),n(result.alerts),pct(result.precision),recallText(result),checks.passed
        ? tag("Passed","good") : esc("Unmet · " + Object.keys(checks.criteria).filter((key)=>!checks.criteria[key])
          .map((key)=>guardrailNames[key]).join(", ")),
    ]))}</details>`;
}
function replaySection(replay) {
  if (!replay) return "";
  const segments = new Set([...Object.keys(replay.baseline.segments),...Object.keys(replay.candidate?.segments || {})]);
  const rows = [...segments].map((segment)=>[esc(segment),n(replay.baseline.segments[segment]),replay.candidate ? n(replay.candidate.segments[segment]) : "—"]);
  return `<section class="panel"><div class="section-head"><div><h2>Transaction replay</h2>
    <p class="panel-sub">${esc(replay.dataset_name)} · ${n(replay.transactions)} transactions</p></div></div>
    <p>Flagged windows on the operational dataset ${n(replay.baseline.alerts)}${replay.candidate ? ` → ${n(replay.candidate.alerts)}` : ""}</p>
    ${table(["Segment","Baseline alerts","Candidate alerts"],rows)}
    <details><summary>Recorded alert dispositions and replay settings</summary><pre>${esc(JSON.stringify({dispositions:replay.dispositions,settings:replay.settings},null,2))}</pre></details>
    <p class="note">This replay measures alert workload. The approval gate uses the labelled synthetic evaluation.</p></section>`;
}
const traceNames = {
  baseline:"Read baseline metrics",segments:"Compare customer segments",false_positives:"Inspect false-positive examples",
  missed_cases:"Inspect missed episodes",model_evidence_choice:"Ollama selected evidence",
  model_follow_up_choice:"Ollama decided whether to request additional evidence",
  model_backtest_choices:"Ollama selected candidate configurations",backtest:"Backtest configuration",
  select_validation_candidate:"Select from validation results",nominate:"Freeze candidate",
  held_out_verification:"Verify against held-out cases",verification_complete:"Finish verification",
  fallback:"Switch to deterministic grid search",
};
const toolPurpose = {
  baseline:"Establish the current rule’s workload and detection performance on the validation cohort.",
  segments:"Check whether false positives or missed cases concentrate in a particular segment.",
  false_positives:"Inspect legitimate activity flagged by the current rule to understand avoidable review workload.",
  missed_cases:"Inspect labelled cases the current rule missed to understand gaps in detection.",
  backtest:"Measure the effect of the proposed settings using the same validation cohort.",
  select_validation_candidate:"Select the lowest-workload configuration among those that passed the validation policy.",
  nominate:"Freeze a tested configuration that passed the validation policy.",
  held_out_verification:"Score the frozen configuration independently on the held-out cohort.",
  verification_complete:"Record the investigation outcome.",
  fallback:"Evaluate the allowed settings deterministically when model-guided selection does not produce an eligible validation candidate.",
};
function evidenceDescription(step,rule) {
  const result = step.result;
  if (step.tool === "model_evidence_choice") {
    const lookup = result?.lookup;
    return lookup ? `${traceNames[lookup] || lookup}. ${toolPurpose[lookup] || ""}` : "Select the evidence lookup for this investigation.";
  }
  if (step.tool === "model_follow_up_choice") {
    const next = result?.next;
    return next === "proceed" ? "The model proceeded with the evidence already collected."
      : `The model requested another lookup. ${traceNames[next] || next}. ${toolPurpose[next] || ""}`;
  }
  if (step.tool === "model_backtest_choices") {
    const configs = result?.configs || [];
    return configs.length ? `The model selected these configurations from the allowed grid. ${configs.map((config)=>configText(rule,config)).join(" | ")}.` : "Choose alternatives from the allowed configuration grid.";
  }
  const purpose = toolPurpose[step.tool] || "See the recorded tool output for this step.";
  if (result?.config && ["backtest","nominate","select_validation_candidate"].includes(step.tool)) {
    return `${purpose} ${configText(rule,result.config)} yielded ${n(result.alerts)} alert windows. Recall was ${recallText(result)}.`;
  }
  if (Array.isArray(result) && ["false_positives","missed_cases"].includes(step.tool)) {
    return `${purpose} ${result.length ? `${n(result.length)} example${result.length === 1 ? "" : "s"} returned.` : "No examples returned."}`;
  }
  return purpose;
}
function investigationEvidence(report,rule) {
  const records = report.trace || [];
  return `<details class="evidence-summary"><summary>Investigation evidence</summary>
    <p class="note">Each step shows why the lookup or test matters, using the recorded choices and outputs.</p>
    ${records.length ? `<ol class="evidence-steps">${records.map((step)=>`<li>
      <b>${esc(traceNames[step.tool] || step.tool)}</b><p>${esc(evidenceDescription(step,rule))}</p></li>`).join("")}
      ${report.held_out ? `<li><b>Verify against held-out cases</b><p>${toolPurpose.held_out_verification}</p></li>` : ""}</ol>`
    : '<p class="note">No tool steps were recorded for this investigation.</p>'}
    <details><summary>Recorded tool inputs and outputs</summary>${trace(records)}</details></details>`;
}
function trace(records) {
  return `<div>${records.map((step,index)=>`<details><summary>${index+1}. ${esc(traceNames[step.tool] || step.tool)}</summary>
    <pre>${esc(JSON.stringify(Object.fromEntries(Object.entries(step).filter(([name])=>name !== "tool")),null,2))}</pre></details>`).join("")}</div>`;
}
function reportDetail(row) {
  const report = row.report, rule = label(row.rule_id), held = report.held_out;
  const [topSegment] = Object.entries(report.segments).sort((a,b)=>b[1].fp-a[1].fp);
  const old = row.baseline_version !== rule.active.version;
  const canApprove = row.eligible && !row.approval_block && !old;
  const decisionNote = canApprove ? "Approval creates a new version for future scans."
    : row.approval_block === "policy_changed" ? "The approval policy changed. Run a fresh investigation to apply the current guardrails."
    : old ? "The baseline has changed. Run a fresh investigation before approving."
    : "This candidate is ineligible for approval. Record your reason for rejection.";
  return `<section class="panel" id="investigation-report"><div class="section-head"><div><h2>${esc(row.rule_id)} investigation</h2>
    <p class="panel-sub">${esc(report.method)} · Baseline v${row.baseline_version} · ${esc(stamp(row.created_at))} UTC</p></div>${tag(row.status,row.status === "Approved" ? "good" : row.status === "Rejected" ? "bad" : "warn")}</div>
    <p>${esc(report.objective)}</p></section>
    <section class="panel benchmark-context"><div class="section-head"><div><h2>Validation comparison</h2>
    <p class="panel-sub">${n(report.baseline.cases)} labelled synthetic windows · candidate selection</p></div>${tag("Validation cohort","good")}</div>
    ${comparison(rule,report.baseline,report.candidate)}
    ${report.validation_checks ? backtestAssessment(report.baseline,report.candidate,report.validation_checks,report.policy,"validation") : ""}
    ${report.candidate ? "" : '<div class="callout warn">None of the tested configurations passed all validation guardrails.</div>'}
    ${testedConfigurations(report,rule)}
    <details><summary>Baseline segment evidence</summary>
    ${topSegment?.[1].fp ? `<p class="note">${esc(topSegment[0])} accounted for ${n(topSegment[1].fp)} of ${n(report.baseline.fp)} baseline false positives.</p>` : ""}
    ${segmentMetricsTable(report.segments)}</details></section>
    ${held ? `<section class="panel benchmark-context"><div class="section-head"><div><h2>Held-out verification</h2>
    <p class="panel-sub">${n(held.baseline.cases)} labelled synthetic windows · frozen candidate</p></div>${tag("Held-out cohort","neutral")}</div>
    ${comparison(rule,held.baseline,held.candidate)}
    ${backtestAssessment(held.baseline,held.candidate,held.checks || legacyChecks(held.baseline,held.candidate,row.eligible),
      report.policy || {recall_floor:0.90},held.checks ? "held-out" : "legacy")}
    <details><summary>Held-out segment results and missed episodes</summary>
    <h3>Current rule</h3>${segmentMetricsTable(held.baseline_segments,"Held-out")}
    <h3>Candidate rule</h3>${segmentMetricsTable(held.candidate_segments,"Held-out")}
    <pre>${esc(JSON.stringify(held.missed_examples,null,2))}</pre></details></section>` : ""}
    ${replaySection(report.replay)}
    <section class="panel"><div class="section-head"><h2>Investigation trace</h2><a class="button" href="/api/audit/${row.id}/export" download>${icon("download")}Export audit JSON</a></div>
    ${investigationEvidence(report,rule)}</section>
    <section class="panel"><div class="section-head"><h2>Analyst decision</h2></div>
    ${row.status === "Pending" ? `<p class="note">${decisionNote}</p>
    <form class="form-grid" data-form="rule-decision" data-id="${row.id}">
    ${field("Decision",select("decision",[["reject","Reject"],...(canApprove ? [["approve","Approve sandbox version"]] : [])],canApprove ? "approve" : "reject"))}
    ${field("Reviewer",'<input name="reviewer" maxlength="80" required placeholder="Analyst name">')}
    ${field("Decision notes",'<textarea name="notes" maxlength="1000" required placeholder="Explain the workload and detection trade-off."></textarea>',"wide")}
    <div>${submit("Record decision")}</div></form>` :
    `<p><b>${esc(row.status)}</b> by ${esc(row.reviewer)} · ${esc(stamp(row.decided_at))} UTC</p><p class="note">${esc(row.decision_notes)}</p>
    ${row.status === "Approved" && activeDataset() ? button("Scan active dataset with current rules","open-scan",{icon:"refresh"}) : ""}`}</section>`;
}
async function renderLab() {
  if (!state.model) state.model = await api("/model");
  const rule = label(state.selectedRule);
  const history = state.activeReport ? await api(`/audit/${state.activeReport}`) : null;
  const controls = heading("Optimisation Lab","Review a rule, explore alternative settings, and verify proposals before approval.",
    button("View audit","nav",{value:"audit",icon:"audit"}));
  const mode = `<div class="toolbar" aria-label="Lab view">
    ${button("AI investigation","lab-mode",{value:"investigation",class:state.labMode === "investigation" ? "primary" : ""})}
    ${button("Manual backtest","lab-mode",{value:"manual",class:state.labMode === "manual" ? "primary" : ""})}</div>`;
  const picker = field("Monitoring rule",`<select id="lab-rule" name="rule">${ruleOpts().map(([id,name])=>`<option value="${id}" ${id === rule.id ? "selected" : ""}>${esc(name)}</option>`).join("")}</select>`);
  const actualDataset = activeDataset();
  const replay = actualDataset ? `<label class="inline"><input type="checkbox" name="replay" checked> Compare with ${esc(actualDataset.name)}</label>` : "";
  if (state.labMode === "manual") {
    const manual = state.manual;
    const opts = (index)=>rule.axes[index].map((value)=>[value,value]);
    return controls+mode+`<section class="panel"><h2>Compare rule parameters</h2><p class="note">Explore on development or validation. A formal investigation freezes a candidate before held-out verification.</p>
      <form class="form-grid" data-form="manual">
      ${picker}${field("Benchmark fold",select("split",[["Development","Development"],["Validation","Validation"]],manual?.split || "Validation"))}
      ${field(rule.labels[0],select("lookback",opts(0),manual?.candidate.config[0] ?? rule.active.lookback))}
      ${field(rule.labels[1],select("threshold",opts(1),manual?.candidate.config[1] ?? rule.active.threshold))}
      ${replay}<div>${submit("Run comparison")}</div></form></section>`+(manual ?
      `<div class="panel benchmark-context"><div class="section-head"><div><h2>${esc(manual.split)} results</h2>
      <p class="panel-sub">${n(manual.baseline.cases)} labelled synthetic windows · exploratory backtest</p></div>${tag(`${manual.split} cohort`,"good")}</div>
      ${comparison(rule,manual.baseline,manual.candidate)}${backtestAssessment(manual.baseline,manual.candidate,manual.checks,manual.policy,"exploration")}
      <details><summary>Segment comparison and missed episodes</summary>
      <h3>Current rule</h3>${segmentMetricsTable(manual.baseline_segments,manual.split)}
      <h3>Candidate rule</h3>${segmentMetricsTable(manual.candidate_segments,manual.split)}
      <pre>${esc(JSON.stringify(manual.missed_examples,null,2))}</pre></details>
      </div>${replaySection(manual.replay)}` : "");
  }
  return controls+mode+`<div class="grid"><section class="panel"><div class="section-head"><h2>Start an investigation</h2>${state.model.ready ? tag("Ollama available","good") : tag("Ollama offline")}</div>
    <form class="form-grid" data-form="investigate">
    ${picker}${field("Analysis mode",select("method",state.model.ready?[["model","Local Ollama"],["grid","Deterministic search"]]:[["grid","Deterministic search"]],state.model.ready?"model":"grid"))}
    ${field("Investigation objective",`<textarea name="objective" maxlength="500" required>${esc(state.objective || defaultObjective)}</textarea>`,"wide")}
    ${replay}<div>${state.job ? button("Investigation running","retry",{disabled:true}) : submit("Run investigation")}</div></form>
    ${state.model.ready ? "" : `<div class="note">Start ${esc(state.model.model)} in Ollama to enable agent-guided selection. ${linkButton("Check again","check-model","")}</div>`}</section>
    <section class="panel"><h2>Active rule</h2><p class="note">${esc(rule.name)} · v${rule.active.version}</p><p>${esc(rule.trigger)}</p>
    <div class="callout">${esc(configText(rule,[rule.active.lookback,rule.active.threshold]))}</div>
    <h3>Approval guardrails</h3>
    <ul class="note policy-list"><li>Fewer alert windows</li><li>Recall of at least ${pct(state.data.policy.recall_floor)}</li>
    <li>Recall loss of at most ${100 * state.data.policy.max_recall_loss} percentage points</li>
    <li>Precision gain of at least ${100 * state.data.policy.min_precision_gain} percentage points</li></ul>
    <p class="note">The agent can request additional validation evidence. driftline freezes the candidate before opening the held-out cohort.</p></section></div>
    ${state.job ? `<section class="panel"><div class="inline"><i class="spinner"></i><h2>Investigation in progress</h2></div>
    <ol class="progress-list">${state.trace.slice(-10).map((step)=>`<li>${esc(traceNames[step] || step)}</li>`).join("")}</ol></section>` : ""}
    ${history ? reportDetail(history) : ""}`;
}
async function renderAudit() {
  const audit = await api("/audit");
  const f = state.audit || {};
  const rows = audit.proposals.filter((row)=>(!f.rule || row.rule_id === f.rule) && (!f.status || row.status === f.status));
  const detail = state.activeReport ? await api(`/audit/${state.activeReport}`) : null;
  const verified = audit.proposals.filter((row)=>row.held_out && row.eligible);
  const awaitingApproval = verified.filter((row)=>row.status === "Pending" && !row.approval_block && row.baseline_version === label(row.rule_id)?.active.version);
  return heading("Audit Centre","Review past investigations, analyst decisions and committed monitoring scans.")+
    `<div class="kpis">${kpi("Total agent investigations",n(audit.model_attempts),"Saved local-agent attempts","lab")}
    ${kpi("Awaiting analyst approval",n(awaitingApproval.length),"Verified proposals with a current baseline","audit")}
    ${kpi("Agent investigation success",audit.model_attempts ? `${n(audit.completed_model)} / ${n(audit.model_attempts)}` : "—","Agent-selected proposals without fallback","chart")}
    ${kpi("Backtest-verified proposals",n(verified.length),"Passed under the recorded policy","rule")}</div>
    <section class="panel"><div class="section-head"><div><h2>Investigation history</h2>
    <p class="panel-sub">${n(audit.proposals.length)} saved investigations · agent-guided and deterministic</p></div></div>
    <form class="toolbar" data-form="audit">${field("Rule",select("rule",[["","All rules"],...ruleOpts()],f.rule))}
    ${field("Decision status",select("status",[["","All decisions"],...["Pending","Approved","Rejected"].map((v)=>[v,v])],f.status))}${submit("Filter")}</form>
    ${table(["Rule","Created (UTC)","Baseline","Method","Verification","Decision"],rows.map((row)=>[
      linkButton(`${row.rule_id} · ${row.id.slice(0,8)}`,"view-report",row.id),esc(stamp(row.created_at)),`v${row.baseline_version}`,esc(row.method),
      tag(row.approval_block === "policy_changed" ? "Re-run required" : row.eligible ? "Passed" : row.held_out ? "Failed" : "No candidate",row.eligible && !row.approval_block ? "good" : "warn"),tag(row.status,row.status==="Approved"?"good":""),
    ]))}</section>${detail ? reportDetail(detail) : ""}
    <section class="panel"><div class="section-head"><h2>Monitoring scan history</h2></div>
    ${table(["Dataset","Scanned (UTC)","Versions","Alert count"],audit.scans.map((run)=>[linkButton(run.dataset_name,"view-scan",`${run.dataset_id}:${run.id}`),
      esc(stamp(run.created_at)),esc(Object.entries(run.versions).map(([id,v])=>`${id} v${v.version}`).join(" · ")),n(Object.values(run.counts).reduce((sum,value)=>sum+value,0)),
    ]))}</section>`;
}
const wizardSteps = (step) => `<div class="steps">${["Choose file","Map columns","Validate and import"].map((title,index)=>`<span class="${index === step ? "on" : ""}">${esc(title)}</span>`).join("")}</div>`;
function chooseFile() {
  state.importFile = null;
  state.importMeta = null;
  dialog("Import transactions",wizardSteps(0)+`<label class="dropzone" id="dropzone">
    ${icon("upload")}<strong>Drop a transaction export here</strong><span class="muted">CSV, TSV, Excel (.xlsx) or JSON · up to 8 MB and 20,000 rows</span>
    <input id="transaction-file" type="file" accept=".csv,.tsv,.xlsx,.json"></label>
    <p>Use a transfer export with sender and receiver columns, or a statement with an account and debit/credit or signed amount.</p>
    <div class="inline" style="margin-top:12px"><a class="button" href="/api/template" download>${icon("download")}CSV template</a>
    <a class="button" href="/api/demo.csv" download>${icon("download")}Example dataset</a>${button("Load demo","load-demo")}</div>`);
  const target = $("dropzone");
  target.ondragover = (event)=>{event.preventDefault();target.classList.add("dragging");};
  target.ondragleave = ()=>target.classList.remove("dragging");
  target.ondrop = (event)=>{event.preventDefault();target.classList.remove("dragging");
    if (event.dataTransfer.files.length) startImport(event.dataTransfer.files[0]);};
}
function multipart(file, options=null, fingerprint=null) {
  const data = new FormData();
  data.append("file",file);
  if (options) data.append("options",JSON.stringify(options));
  if (fingerprint) data.append("fingerprint",fingerprint);
  return {method:"POST",body:data};
}
async function startImport(file) {
  if (!file) return;
  state.importFile = file;
  state.importConfirmed = new Set();
  dialog("Import transactions",wizardSteps(0)+'<div class="page-loading"><i class="spinner"></i> Reading file structure…</div>');
  try {
    state.importMeta = await api("/import/inspect",multipart(file));
    state.importOptions = {layout:state.importMeta.layout,mapping:{...state.importMeta.mapping},currency:"SGD",
                           zone:"Singapore time (UTC+08:00)",date_format:"",sheet:""};
    if ($("dialog").open && state.importFile === file) showMapping();
  } catch (error) {
    if ($("dialog").open) {
      chooseFile();
      errorAt($("dialog-error"),error.message);
    }
  }
}
function getMapping(form) {
  const raw = Object.fromEntries(new FormData(form));
  state.importOptions = {...state.importOptions,...Object.fromEntries(Object.entries(raw).filter(([k])=>!k.startsWith("map_"))),
    mapping:{...state.importOptions.mapping,...Object.fromEntries(Object.entries(raw).filter(([k])=>k.startsWith("map_"))
      .map(([k,v])=>[k.slice(4),v]))}};
  return state.importOptions;
}
async function suggestImportMapping() {
  const form = $("mapping-form");
  const options = getMapping(form);
  const confirmed = Object.fromEntries([...state.importConfirmed]
    .filter(field=>form.elements.namedItem(`map_${field}`))
    .map(field=>[field,options.mapping[field] || ""]));
  const controls = [...form.querySelectorAll("button,input,select")].filter(control=>!control.disabled);
  for (const control of controls) control.disabled = true;
  $("mapping-feedback").textContent = "Checking column headings and sample values…";
  try {
    const result = await api("/import/suggest",multipart(state.importFile,{...options,confirmed}));
    if (!$("dialog").open || !form.isConnected) return;
    options.mapping = {...result.mapping,...confirmed};
    showMapping();
    const count = Object.keys(result.mapping).length;
    const mapped = count
      ? `${n(count)} checked column ${count === 1 ? "match" : "matches"}.`
      : "No additional columns could be matched confidently.";
    const model = result.model_count
      ? ` Ollama confirmed ${n(result.model_count)}.`
      : {unavailable:" Ollama is unavailable.",failed:" Ollama could not check the remaining headings.",
         checked:" Ollama found no additional matches.",
         not_needed:count ? " Matched locally using headings and values." : ""}[result.model_status];
    $("mapping-feedback").textContent = mapped + model + " Review the mapping and fill any required blanks.";
  } catch (error) {
    if (form.isConnected) {
      $("mapping-feedback").textContent = [404,422].includes(error.status)
        ? "This driftline server needs the current mapping patch. Apply it and restart from the updated project folder."
        : error.message;
    }
  } finally {
    for (const control of controls) control.disabled = false;
  }
}
function showMapping() {
  const meta = state.importMeta, info = state.importOptions, isTransfer = info.layout === "transfers";
  const visible = ["payment_id",...(isTransfer ? ["sender_account_id","receiver_account_id"] : ["account","direction","counterparty"]),
                    "occurred_at","amount","currency","status","segment"];
  const required = new Set(["occurred_at","amount",...(isTransfer ? ["sender_account_id","receiver_account_id"] : ["account"])]);
  const options = [["","Choose a column"],...meta.headers.map((head)=>[head,head])];
  dialog("Import transactions",wizardSteps(1)+`<p class="note">${esc(state.importFile.name)} · ${n(meta.count)} rows in selected source</p>
    <form class="form-grid" id="mapping-form" data-form="import-map">
      ${field("Record layout",`<select name="layout" id="import-layout"><option value="transfers" ${isTransfer?"selected":""}>Transfers · sender and receiver</option><option value="statement" ${!isTransfer?"selected":""}>Statement · account activity</option></select>`)}
      ${meta.sheets.length ? field("Excel sheet",select("sheet",[["","First sheet"],...meta.sheets.map((s)=>[s,s])],info.sheet)) : ""}
      ${field("Time zone for local timestamps",select("zone",["Singapore time (UTC+08:00)","UTC"].map((v)=>[v,v]),info.zone))}
      ${field("Date format",select("date_format",[["","ISO format"],["DD/MM/YYYY","DD/MM/YYYY"],["MM/DD/YYYY","MM/DD/YYYY"]],info.date_format))}
      ${field("Default currency",`<input name="currency" required maxlength="3" value="${esc(info.currency)}">`)}
      ${visible.map((key)=>field(`${meta.fields[key][0]} ${required.has(key) ? " *" : ""}`,select(`map_${key}`,options,info.mapping[key]))).join("")}
      <div class="wide inline">${button("Choose another file","open-import")}${button("Suggest with local AI","suggest-import-mapping")}${submit("Validate mapping")}</div>
      <p class="wide note" id="mapping-feedback" role="status">driftline checks sample values locally and asks Ollama about unfamiliar headings. Review the mapping before importing.</p>
    </form><details><summary>Preview source rows</summary>${table(meta.headers,meta.sample.map((row)=>meta.headers.map((key)=>esc(row[key]))))}</details>
    <p class="note">If a transaction ID is absent, driftline generates one. Statement rows without a debit or credit column use the sign of the amount.</p>`);
}
function validation(summary) {
  const canImport = summary.issues === 0 && summary.valid > 0;
  dialog("Import transactions",wizardSteps(2)+`<div class="pills">${tag(`${n(summary.valid)} valid`,"good")}${tag(`${n(summary.skipped)} unposted skipped`)}${tag(`${n(summary.issues)} errors`,summary.issues?"bad":"")}</div>
    ${summary.issues ? `<div class="callout bad">Resolve these rows or change the mapping to import the file.</div>${table(["Source row","Problem"],summary.errors.map((item)=>[n(item.line),esc(item.message)]))}` : ""}
    <h3 style="margin-top:14px">Normalised preview</h3>${table(["ID","Time (UTC)","Sender","Receiver","Amount","Segment"],summary.sample.map((row)=>[
      esc(row.reference),esc(stamp(row.at)),esc(row.sender || "—"),esc(row.receiver || "—"),amount(row.cents,row.currency),esc(row.segment),
    ]))}<p class="note">A successful import scans the file with the current approved rule versions.</p>`,
    button("Back to mapping","show-mapping")+button("Import and scan","commit-import",{class:"primary",disabled:!canImport}));
  state.preview = summary;
}
async function commitImport(target) {
  target.disabled = true;
  target.textContent = "Importing and scanning…";
  const result = await api("/import/commit",multipart(state.importFile,state.importOptions,state.preview.fingerprint));
  await refreshData();
  selectDataset(result.dataset.id);
  closeDialog();
  toast(result.duplicate ? "This file is already imported. Opened its saved dataset." : `${n(result.dataset.rows)} transactions imported and scanned.`);
  goto("overview");
}
async function loadDemo(target) {
  if (state.demoBusy) return;
  state.demoBusy = true;
  target.disabled = true;
  target.textContent = "Loading demo…";
  try {
    const result = await post("/demo");
    await refreshData();
    selectDataset(result.dataset.id);
    closeDialog();
    toast("The synthetic demo is ready.");
    goto("overview");
  } finally {state.demoBusy = false;}
}
async function openAlert(id) {
  dialog("Alert evidence",'<div class="page-loading"><i class="spinner"></i> Loading evidence…</div>');
  const row = await api(`/alert/${id}`);
  const rule = label(row.rule), proof = row.evidence;
  const highlights = row.rule === "R001" ? `${proof.observed} transactions in ${proof.lookback} minutes against a threshold of more than ${proof.threshold}.` :
    row.rule === "R002" ? `${proof.observed} outgoing payments totalled ${amount(proof.related_total,row.currency)} within ${proof.lookback} minutes of a ${amount(proof.anchor_amount,row.currency)} receipt. The threshold is ${proof.threshold}%.` :
    `${amount(proof.anchor_amount,row.currency)} against a prior mean of ${amount(proof.related_total/proof.observed,row.currency)} from ${proof.observed} outgoing payments. The threshold is ${proof.threshold}% of the mean.`;
  if (!$("dialog").open) return;
  dialog(`${row.rule} · ${rule.name}`,`<div class="pills">${severity(row.severity)}${tag(row.status || "Open")}${tag(`Rule v${proof.version}`)}</div>
    <div class="callout">Account <strong>${esc(row.account)}</strong> · ${esc(row.segment)} · ${esc(stamp(row.at))} UTC<div>${highlights}</div></div>
    <h3>Trigger transaction</h3>${table(["ID","Sender","Receiver","Amount"],[[esc(row.trigger.reference),esc(row.trigger.sender || "—"),esc(row.trigger.receiver || "—"),amount(row.trigger.cents,row.currency)]])}
    <h3 style="margin-top:12px">Supporting transactions</h3><p class="note">${stamp(proof.lower)} to ${stamp(proof.upper)} UTC · up to 100 records</p>
    ${table(["Reference","Time (UTC)","Direction","Amount"],row.records.map((tx)=>[esc(tx.reference),esc(stamp(tx.at)),tx.direction === "out" ? "Outgoing" : "Incoming",amount(tx.cents,tx.currency)]))}
    ${row.status ? `<div class="callout">Reviewed by ${esc(row.reviewer)} · ${esc(stamp(row.decided_at))} UTC<p>${esc(row.notes)}</p></div>` :
    `<form class="form-grid" data-form="alert-decision" data-id="${row.id}" style="margin-top:13px">
      ${field("Disposition",select("status",state.data.dispositions.map((v)=>[v,v]),"Needs information"))}
      ${field("Reviewer",'<input name="reviewer" maxlength="80" required>')}
      ${field("Notes",'<textarea name="notes" maxlength="1000" required placeholder="Record the reason for your decision."></textarea>',"wide")}
      <div>${submit("Save disposition")}</div></form>`}`);
}
function openScan() {
  if (!activeDataset()) throw new Error("Select an imported dataset first.");
  const settings = state.data.settings;
  const localLabels = {minimum_amount:"Minimum transaction amount",minimum_incoming:"Minimum receipt amount",minimum_payouts:"Minimum outgoing payments",minimum_history:"Minimum history transactions"};
  dialog("Run monitoring scan",`<p class="note">Scan ${esc(activeDataset().name)} using active rule versions. A new scan preserves previous alerts and decisions in history.</p>
    <form class="form-grid" data-form="scan">
    ${state.data.rules.map((rule)=>`<div class="wide"><label class="inline"><input type="checkbox" name="rule" value="${rule.id}" checked>
    <strong>${esc(rule.id)} · ${esc(rule.name)}</strong> <span class="muted">v${rule.active.version}</span></label>
    <p class="note">${esc(configText(rule,[rule.active.lookback,rule.active.threshold]))}</p>
    <div class="form-grid">${Object.entries(settings[rule.id]).map(([k,v])=>k === "severity" ?
      field("Severity",select(`${rule.id}.${k}`,["High","Medium","Low"].map((s)=>[s,s]),v)) :
      field(localLabels[k],`<input type="number" name="${rule.id}.${k}" min="${k==="minimum_payouts"?2:k==="minimum_history"?1:0}" max="${k==="minimum_payouts"||k==="minimum_history"?200:1000000}" value="${v}" required>`)).join("")}
    </div></div>`).join("")}
    <div>${submit("Scan transactions")}</div></form>`);
}
async function pollJob(id) {
  while (state.job === id) {
    try {
      const job = await api(`/jobs/${id}`);
      if (job.state === "failed") throw new Error(job.error);
      if (job.state === "done") {
        state.job = null;
        state.activeReport = job.id;
        if (state.page === "lab") renderPage();
        toast("Investigation saved. Open the report to review its results.");
        return;
      }
      if (job.trace.length !== state.trace.length) {
        state.trace = job.trace;
        const list = document.querySelector(".progress-list");
        if (list) list.innerHTML = job.trace.slice(-10).map((step)=>`<li>${esc(traceNames[step] || step)}</li>`).join("");
      }
    } catch (error) {
      state.job=null;
      toast(error.message);
      if (state.page === "lab") renderPage();
      return;
    }
    await new Promise((resolve)=>setTimeout(resolve,450));
  }
}
const actions = {
  nav:(_, value)=>goto(value),
  retry:()=>state.data?renderPage():start(),
  "open-import":()=>chooseFile(),
  "show-mapping":()=>showMapping(),
  "suggest-import-mapping":suggestImportMapping,
  "commit-import":commitImport,
  "load-demo":loadDemo,
  template:()=>{location.href="/api/template";},
  "close-dialog":closeDialog,
  "clear-overview":()=>{state.overview={};renderPage();},
  "clear-alerts":()=>goto("alerts"),
  "transactions-page":(_,value)=>{state.transactions.page=Number(value);renderPage();},
  "alerts-page":(_,value)=>goto(alertQueueRoute({...alertFilters(),page:Number(value)})),
  "open-alert":(_,value)=>openAlert(value),
  "open-scan":openScan,
  "open-rule":(_,value)=>{state.selectedRule=value;state.ruleSearch="";goto("rules");},
  "open-lab":(_,value)=>{state.selectedRule=value;state.manual=null;state.activeReport=null;state.labMode="investigation";goto("lab");},
  "lab-mode":(_,value)=>{state.labMode=value;renderPage();},
  "view-report":(_,value)=>{state.activeReport=value;state.scrollToReport=true;goto("audit");},
  "view-scan":(_,value)=>{const [dataset,run]=value.split(":");selectDataset(dataset);goto(alertQueueRoute({run}));},
  "check-model":()=>{state.model=null;renderPage();},
};
document.addEventListener("click", async (event)=>{
  const target=event.target.closest("button[data-action]");
  if (!target || !actions[target.dataset.action]) return;
  try {await actions[target.dataset.action](target,target.dataset.value);} catch (error) {
    if ($("dialog").open && $("dialog-error")) errorAt($("dialog-error"),error.message);
    else toast(error.message);
    target.disabled=false;
    if (target.dataset.action === "commit-import") target.textContent="Import and scan";
    if (target.dataset.action === "load-demo") target.textContent="Load demo";
  }
});
const formHandlers = {
  overview:(_,data)=>{state.overview=data;return renderPage();},
  transactions:(_,data)=>{state.transactions={...data,page:1};return renderPage();},
  alerts:(_,data)=>goto(alertQueueRoute({...data,sort:alertFilters().sort})),
  "rule-search":(_,data)=>{state.ruleSearch=data.search;return renderPage();},
  audit:(_,data)=>{state.audit=data;return renderPage();},
  "import-map":async (form)=>{const summary=await api("/import/validate",multipart(state.importFile,getMapping(form)));
    if ($("dialog").open) validation(summary);},
  "alert-decision":async (form,data)=>{await post(`/alert/${form.dataset.id}/decision`,data);
    await openAlert(form.dataset.id);toast("Alert disposition saved.");await renderPage();},
  "rule-decision":async (form,data)=>{await post(`/audit/${form.dataset.id}/decision`,{
    approved:data.decision==="approve",reviewer:data.reviewer,notes:data.notes});
    await refreshData();await renderPage();toast("Analyst decision saved.");},
  scan:async (form,data)=>{const settings={};
    for (const [name,value] of Object.entries(data)) {
      if (!name.includes(".")) continue;
      const [key,prop]=name.split(".");
      (settings[key] ||= {})[prop]=prop==="severity"?value:Number(value);
    }
    const selected=new FormData(form).getAll("rule");
    const result=await post(`/scan/${state.dataset}`,{rules:selected,settings});
    closeDialog();goto("alerts");
    toast(`Scan completed with ${n(Object.values(result.counts).reduce((a,b)=>a+b,0))} alerts.`);},
  investigate:async (_,data)=>{state.objective=data.objective;
    const result=await post("/investigate",{rule:data.rule,objective:data.objective,use_model:data.method==="model",dataset:data.replay?state.dataset:null});
    state.job=result.job;state.trace=[];state.activeReport=null;await renderPage();pollJob(result.job);},
  manual:async (_,data)=>{state.manual=await post("/backtest",{rule:data.rule,lookback:Number(data.lookback),threshold:Number(data.threshold),
    split:data.split,dataset:data.replay?state.dataset:null});await renderPage();},
};
document.addEventListener("submit",async (event)=>{
  const form=event.target, name=form.dataset.form;
  if (!formHandlers[name]) return;
  event.preventDefault();
  const target=form.querySelector('button[type="submit"]');
  if (target) target.disabled=true;
  try {await formHandlers[name](form,Object.fromEntries(new FormData(form)));} catch (error) {
    if ($("dialog").open && $("dialog-error")) errorAt($("dialog-error"),error.message);
    else toast(error.message);
  } finally {if (target) target.disabled=false;}
});
document.addEventListener("change",async (event)=>{
  const item=event.target;
  if (item.id==="dataset") {
    selectDataset(item.value);
    if (state.page==="alerts") goto("alerts");
    else renderPage();
  }
  if (item.id==="transaction-file") startImport(item.files[0]);
  if (item.name?.startsWith("map_") && item.closest("#mapping-form")) {
    state.importConfirmed.add(item.name.slice(4));
  }
  if (item.id==="import-layout") {getMapping($("mapping-form"));showMapping();}
  if (item.name==="sheet" && item.closest("#mapping-form")) {
    const current = getMapping($("mapping-form"));
    try {
      state.importMeta = await api(`/import/inspect?${params({sheet:item.value})}`,multipart(state.importFile));
      state.importOptions = {...current,mapping:{...state.importMeta.mapping},layout:state.importMeta.layout};
      state.importConfirmed = new Set();
      if ($("dialog").open) showMapping();
    } catch (error) {errorAt($("dialog-error"),error.message);}
  }
  if (item.id==="lab-rule") {state.selectedRule=item.value;state.manual=null;state.activeReport=null;renderPage();}
});
window.addEventListener("hashchange",()=>{if (state.data) renderPage();});
async function start() {
  for (const node of document.querySelectorAll("[data-icon]")) node.innerHTML=icon(node.dataset.icon);
  try {
    state.dataset=localStorage.getItem("driftline.dataset") || "";
    const health=await api("/health");
    $("db-label").textContent=health.database==="postgresql"?"PostgreSQL connected":"SQLite connected";
    await refreshData();
    await renderPage();
  } catch (error) {
    errorAt($("main"),error.message);
    $("main").insertAdjacentHTML("beforeend",button("Retry connection","retry"));
  }
}
start();
