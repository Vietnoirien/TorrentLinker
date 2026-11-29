"use strict";
function requestReleaseTable(options, selected, choose) {
  const scroll = requestNode("div", undefined, "request-comparison");
  const table = requestNode("table"), heading = table.createTHead().insertRow();
  for (const label of ["Release", "Tracker", say("Size", "Taille"), say("Seeds", "Sources"), "ReleaseScore", "Note C411", "Zen/j"]) {
    const th = requestNode("th", label); th.scope = "col"; heading.append(th);
  }
  const body = table.createTBody();
  for (const release of options) {
    const tr = body.insertRow(), label = requestNode("label"), input = requestNode("input");
    input.type = "radio"; input.name = "request-release"; input.checked = release.hash === selected;
    input.onchange = () => choose(release.hash);
    label.append(input, document.createTextNode(release.name)); tr.insertCell().append(label);
    const decimal = v => v == null ? "—" : Number(v).toLocaleString(undefined, {maximumFractionDigits: 2});
    for (const value of [release.tracker || "—", requestBytes(release.size), release.seeders ?? "—", release.score ?? "—", decimal(release.torrent_note), decimal(release.estimated_zen_per_day)]) tr.insertCell().textContent = value;
  }
  scroll.append(table);
  const assumptions = options.find(r => r.hash === selected)?.zen_assumptions;
  if (assumptions) {
    const details = requestNode("details"); details.append(requestNode("summary", say("C411 estimate assumptions", "Hypothèses de l’estimation C411")));
    const a = assumptions;
    details.append(requestNode("p", typeof a === "string" ? a : [
      a.class, `${a.seed_hours} h/j`, `${a.seed_days} ${say("days seeded", "jours de partage")}`,
      `+${a.additional_seeders} ${say("seeders", "sources")}`,
      `${say("Tree bonus", "Bonus arbre")} ${(a.tree_bonus * 100).toLocaleString()} %`, `${say("Badge bonus", "Bonus badge")} ${(a.badge_bonus * 100).toLocaleString()} %`,
      say("Standalone estimate; current seeding portfolio excluded.", "Estimation individuelle hors portefeuille en seed."),
    ].join(" · "))); scroll.append(details);
  }
  return scroll;
}
function requestTotals(selection) {
  const releases = [...new Map(selection.map(s => [s.release.hash, s.release])).values()];
  const c411 = release => String(release.tracker || "").toLowerCase().includes("c411");
  const selectedIds = new Set(selection.map(s => s.row.id)), hashes = new Set(releases.map(r => r.hash));
  const margin = requestReview.margin;
  const transferring = new Set((margin.transfers || []).filter(t => !t.client_id || t.client_id === margin.client_id).map(t => t.hash));
  const other = Array.isArray(margin.reservations)
    ? margin.reservations.filter(r => c411(r) && !transferring.has(r.hash) && !hashes.has(r.hash) && !r.request_ids.every(id => selectedIds.has(id))).reduce((n,r) => n + r.size, 0)
    : Math.max(0, (margin.pending || 0) - selection.reduce((n,s) => n + (s.row.size || 0), 0));
  const known = releases.every(r => Number.isFinite(r.size));
  const size = known ? releases.reduce((n,r) => n+r.size, 0) : null;
  const debit = known && releases.every(r => r.tracker) ? releases.filter(r => c411(r) && !transferring.has(r.hash)).reduce((n,r) => n+r.size, 0) : null;
  const free = Number.isFinite(margin.capacity) && Number.isFinite(margin.downloading) ? margin.capacity - margin.downloading - other : null;
  return {size, debit, other, free, after: free != null && debit != null ? free - debit : null};
}
function requestStat(label, value, detail) {
  const card = requestNode("article", undefined, "pf-panel request-stat");
  card.append(requestNode("small", label), requestNode("strong", value), requestNode("span", detail));
  return card;
}
function requestCapacity(selection) {
  const root = $("request-capacity"); if (!root) return;
  const t = requestTotals(selection), m = requestReview.margin;
  const stale = m.stale ? say(" · stale measurement", " · mesure ancienne") : "";
  root.replaceChildren(requestStat(say("C411 margin", "Marge C411"), requestBytes(t.free),
    `${say("Capacity", "Capacité")} ${requestBytes(m.capacity)} · ${say("Downloading", "En cours")} ${requestBytes(m.downloading)} · ${say("Other requests", "Autres demandes")} ${requestBytes(t.other)}${stale}`));
  root.firstChild.append(requestGauge(Number.isFinite(m.downloading) ? m.downloading + t.other : null, m.capacity));
  const ledger = requestNode("details");
  ledger.append(requestNode("summary", say("C411 margin details", "Détail de la marge C411")));
  if (m.updated_at) ledger.append(requestNode("p", new Date(typeof m.updated_at === "number" ? m.updated_at * 1000 : m.updated_at).toLocaleString()));
  for (const transfer of m.transfers || []) ledger.append(requestNode("p", `${transfer.name} · ${requestBytes(transfer.size)}`));
  if (m.unattributed_bytes) ledger.append(requestNode("p", `${say("Unknown tracker", "Tracker inconnu")} · ${requestBytes(m.unattributed_bytes)}`));
  for (const reservation of m.reservations || []) {
    const r = requestReview.rows.find(row => reservation.request_ids.includes(row.id));
    ledger.append(requestNode("p", `${r?.title || reservation.hash} · ${reservation.tracker} · ${requestBytes(reservation.size)}`));
  }
  root.firstChild.append(ledger);
  requestStorageCards(root);
}
function requestImpact(panel, selection) {
  panel.replaceChildren();
  if (!selection.length) return;
  const t = requestTotals(selection);
  const c = requestStat(say("C411 after acceptance", "Marge C411 après acceptation"), requestBytes(t.after), `${say("Selection", "Sélection")} ${requestBytes(t.debit)}`);
  if (t.after != null && t.after < 0) c.classList.add("request-warning");
  panel.append(c);
  for (const {free, stale, paths, bytes} of requestDiskImpact(selection)) {
    const after = free != null && bytes != null ? free - bytes : null;
    const disk = requestStat(say("Destination after acceptance", "Destination après acceptation"), requestBytes(after),
      [...paths, `${say("Selection", "Sélection")} ${requestBytes(bytes)}`, stale && say("Stale", "Ancienne")].filter(Boolean).join(" · "));
    if (after != null && after < 0) disk.classList.add("request-warning");
    panel.append(disk);
  }
  const groupSizes = new Map(), members = new Map();
  for (const {release} of selection) groupSizes.set(release.hash, (groupSizes.get(release.hash) || 0) + 1);
  for (const {row,release} of selection) {
    const size = Math.ceil(release.size / groupSizes.get(release.hash));
    const share = Math.ceil(Math.min(size, row.quoted ?? size) / row.participants.length);
    for (const p of row.participants) {
      const item = members.get(p.account) || {reserved: 0, charge: 0, count: 0, limits: p.limits};
      item.reserved += p.reserved; item.charge += share; item.count++; members.set(p.account, item);
    }
  }
  for (const [id, item] of members) {
    const m = requestReview.members.find(v => v.id === id);
    const quota = requestStat(m?.name || id, requestRemaining(m?.bytes_limit, m ? m.bytes_used - item.reserved + item.charge : undefined, requestBytes),
      `${say("Member charge", "Part du membre")} ${requestBytes(item.charge)} · ${say("Already reserved", "Déjà réservé")} ${requestBytes(item.reserved)}`);
    if ((item.limits.bytes_left != null && item.charge > item.limits.bytes_left) || (item.limits.count_left != null && item.count > item.limits.count_left)) {
      quota.classList.add("request-warning");
      quota.append(requestNode("strong", say("Weekly quota exceeded. The override will be recorded.", "Quota hebdomadaire dépassé. La dérogation sera consignée.")));
    }
    panel.append(quota);
  }
}
function requestDiskFree(destination) {
  if (!destination?.verified) return null;
  return requestReview.storage?.disks.find(d => d.id === destination.disk_id)?.available_bytes ?? null;
}
function requestDiskImpact(selection) {
  const charges = new Map(), unique = new Map(selection.map(s => [s.release.hash, s.release]));
  for (const release of unique.values()) {
    const s = requestReview.storageByCategory?.get(String(release.category || ""));
    const d = s?.destination;
    const disk = d?.verified && s.disks.find(v => v.id === d.disk_id);
    const id = disk?.id || "?";
    const charge = charges.get(id) || {free: disk?.available_bytes, stale: disk?.stale, paths: new Set(), bytes: 0};
    charge.paths.add(d?.client_path || say("Destination unknown", "Destination inconnue"));
    charge.bytes = charge.bytes == null || release.size == null ? null : charge.bytes + release.size;
    charges.set(id, charge);
  }
  return [...charges.values()];
}
async function loadRequestStorage(category = "", selection = []) {
  const client = requestReview.client;
  const categories = [...new Set([String(category || ""), ...selection.map(s => String(s.release.category || ""))])];
  const key = JSON.stringify([client, categories, requestReview.destinationId || ""]);
  if (requestReview.storageKey === key) return;
  const version = ++requestReview.storageVersion;
  requestReview.storageKey = key; requestReview.storage = null; requestReview.storageByCategory = null;
  const results = await Promise.all(categories.map(async value => {
    const query = new URLSearchParams({client_id:client});
    if (value) query.set("category", value);
    if (requestReview.destinationId) query.set("destination_id", requestReview.destinationId);
    let result;
    try { result = await api("requests/storage-options?" + query); }
    catch { result = {disks: [], transfers: [], destinations: [], clients: []}; }
    result.destination = result.destinations.find(d => d.id === result.selected_id);
    return [value, result];
  }));
  if (requestReview.storageVersion !== version || requestReview.client !== client) return;
  requestReview.storageByCategory = new Map(results);
  const result = results[0][1]; requestReview.storage = result;
  requestReview.destination = requestReview.destinationId && result.destination?.verified ? result.destination.local_path : "";
  const refresh = requestReview.updateImpact;
  if (refresh) refresh(); else requestCapacity([]);
}
function requestStorageCards(root) {
  const s = requestReview.storage, detail = $("request-storage");
  const unavailable = say("Unavailable", "Indisponible");
  const dest = s?.destination, free = requestDiskFree(dest);
  const disk = s?.disks.find(d => d.id === dest?.disk_id);
  root.append(requestStat(say("Total disk capacity", "Capacité totale des disques"), requestBytes(s?.total_bytes), `${say("Usable after reservations", "Utilisable après réservations")} · ${requestBytes(s?.available_bytes)}`),
    requestStat(say("Target destination", "Destination cible"), requestBytes(free), dest ? `${dest.client_path || dest.local_path} · ${disk?.source || unavailable}${disk?.stale ? say(" · stale", " · ancienne") : ""}` : say("Destination unknown", "Destination inconnue")));
  if (!detail) return;
  const wasOpen = detail.querySelector("details")?.open;
  detail.replaceChildren();
  if (!s) return;
  const controls = requestNode("div", undefined, "toolbar");
  const client = requestNode("select"); client.setAttribute("aria-label", say("Target client", "Client cible"));
  for (const option of s.clients) client.append(new Option(option.name, option.id));
  client.value = requestReview.client;
  client.onchange = e => guard(() => shellSelectClient(e.target.value), client);
  const destination = requestNode("select"); destination.setAttribute("aria-label", say("Destination", "Destination"));
  destination.append(new Option(say("Automatic destination", "Destination automatique"), ""));
  for (const d of s.destinations) {
    const option = new Option(d.client_path || d.local_path, d.id); option.disabled = !d.verified; destination.append(option);
  }
  destination.value = requestReview.destinationId || "";
  destination.onchange = () => {
    requestReview.destinationId = destination.value; requestReview.destination = "";
    requestReview.updateImpact?.();
  };
  if (s.clients.length) controls.append(client);
  if (s.destinations.length) controls.append(destination);
  const details = requestNode("details", undefined, "request-disks"); details.open = !!wasOpen;
  details.append(requestNode("summary", say("Disks, folders and transfers", "Disques, dossiers et transferts")));
  for (const path of s.unavailable_folders || []) details.append(requestNode("p", `${path} · ${unavailable}`));
  if (!s.disks.length) details.append(requestNode("p", unavailable));
  for (const d of s.disks) {
    const entry = requestNode("article", undefined, "pf-panel");
    entry.append(requestNode("strong", (d.folders || []).map(f => typeof f === "string" ? f : f.path || f.local_path).join(" · ") || d.id),
      requestNode("p", [
        `${say("Total", "Total")} ${requestBytes(d.total_bytes)}`,
        `${say("Free", "Libre")} ${requestBytes(d.free_bytes)}`,
        `${say("Safety margin", "Marge de sécurité")} ${requestBytes(d.margin_bytes)}`,
        `${say("Reserved", "Réservé")} ${requestBytes(d.reserved_bytes)}`,
        `${say("Usable", "Utilisable")} ${requestBytes(d.available_bytes)}`,
      ].join(" · ")));
    const measured = d.measured_at && new Date(typeof d.measured_at === "number" ? d.measured_at*1000 : d.measured_at);
    entry.append(requestNode("small", [d.source, measured && measured.toLocaleString(), d.stale && say("Stale", "Ancienne")].filter(Boolean).join(" · ")));
    details.append(entry);
  }
  for (const t of s.transfers) details.append(requestNode("p", [
    t.name, `${t.source_path} → ${t.destination_path}`, t.status, `${say("Reserved", "Réservé")} ${requestBytes(t.reserved_bytes)}`,
    t.verified && say("Verified", "Vérifié"), t.source_released && say("Source released", "Source libérée"),
  ].filter(Boolean).join(" · ")));
  detail.append(controls, details);
}
