"use strict";
/* The Suivis tab of the RSS page, beside Abonnements (#245): one row per followed film, its state, its
   last search, the release found, and Valider / Ignorer / ⋯. The header holds the automatic-download
   default and the daily limits (#246). */
const feedFollow = { tab: "subs", filter: "all" };
const feedFollowFilters = () => [
  ["all", feedText("All", "Tous"), () => true],
  ["found", feedText("To review", "À valider"), (f) => f.state === "found"],
  ["waiting", feedText("Waiting", "En attente"), (f) => f.state === "waiting"],
  ["sent", feedText("Sent", "Envoyés"), (f) => f.state === "sent"],
  ["library", feedText("In the library", "Dans la bibliothèque"), (f) => f.state === "library"],
];
// Called by loadFeeds once the side head is drawn; true when the Suivis tab took the page over.
async function feedFollowsHook(sequence) {
  const head = $("feeds-side-head");
  let list = [];
  try { await TLFollow.load(); list = TLFollow.list(); } catch { /* the tab still draws, empty */ }
  if (sequence !== loadSequence) return true;
  const toValidate = list.filter((f) => f.state === "found").length;
  const tabs = element("div", undefined, "follow-tabs");
  tabs.setAttribute("role", "tablist");
  const tab = (id, label, extra) => {
    const b = element("button", label, "follow-tab");
    b.type = "button"; b.setAttribute("role", "tab"); b.setAttribute("aria-selected", String(feedFollow.tab === id)); b.dataset.tab = id;
    if (extra) b.append(element("span", String(extra), "follow-tab-count"));
    b.onclick = () => { feedFollow.tab = id; feedFollow.filter = "all"; loadFeeds(); };
    return b;
  };
  tabs.append(tab("subs", feedText("Subscriptions", "Abonnements")), tab("follows", feedText("Follows", "Suivis"), toValidate));
  head.firstElementChild.replaceWith(tabs);
  if (feedFollow.tab !== "follows") { $("follows-body")?.remove(); return false; }
  head.lastElementChild.hidden = true; // « Nouvel abonnement » does not apply here
  $("feeds-community").hidden = true; $("feeds-empty").hidden = true; $("feeds-body").hidden = true;
  $("feeds-sidebar").replaceChildren(...feedFollowFilters().map(([id, label, test]) => {
    const b = element("button", undefined, "feed-row");
    b.type = "button"; b.setAttribute("aria-current", String(feedFollow.filter === id));
    const n = list.filter(test).length;
    b.append(element("span", label, "feed-row-name"), element("span", "", "feed-row-detail muted"), element("span", n ? String(n) : "", "feed-row-badge" + (id === "found" && n ? " has-unread" : "")));
    b.onclick = () => { feedFollow.filter = id; loadFeeds(); };
    return b;
  }));
  feedFollowsBody(list, toValidate);
  return true;
}
function feedFollowsBody(list, toValidate) {
  let body = $("follows-body");
  if (!body) { body = element("div", undefined, "follows-body"); body.id = "follows-body"; document.querySelector(".feed-main").append(body); }
  const [, label, test] = feedFollowFilters().find(([id]) => id === feedFollow.filter), rows = list.filter(test);
  const titles = element("div", undefined, "feed-titles");
  titles.append(
    element("h2", feedFollow.filter === "all" ? feedText("Follows", "Suivis") : label),
    element("p", feedText(`${list.length} followed films${toValidate ? ` · ${toValidate} to review` : ""}`, `${list.length} films suivis${toValidate ? ` · ${toValidate} à valider` : ""}`), "muted"),
  );
  const info = element("span");
  info.innerHTML = TLInfo.html(feedText(
    "A follow is the Owner’s wish to have a film: it looks on every Indexer (the c411 Catalogue, RSS, paced searches) and waits for your approval, or sends the best verified release on its own when Download automatically is on. You follow a film from Médias.",
    "Un suivi est la volonté de l’Owner d’avoir un film : il cherche sur tous les Indexers (Catalogue c411, RSS, recherches espacées) et attend votre validation, ou envoie seul la meilleure release vérifiée si Télécharger automatiquement est actif. On suit un film depuis Médias."), feedText("More info", "Plus d’infos"));
  const header = element("div", undefined, "feed-header");
  header.append(titles, info.firstChild);
  body.replaceChildren(header, TLFollow.globalBar());
  const wrap = element("div", undefined, "table-wrap"), table = element("table"), thead = element("thead"), hr = element("tr");
  for (const h of [feedText("Film", "Film"), feedText("State", "État"), feedText("Release found", "Release trouvée"), ""]) hr.append(element("th", h));
  thead.append(hr); table.append(thead);
  const tbody = element("tbody");
  if (!rows.length) { const tr = element("tr"), td = element("td", feedText("No follow here.", "Aucun suivi ici."), "muted"); td.colSpan = 4; tr.append(td); tbody.append(tr); }
  for (const f of rows) {
    const tr = element("tr"); tr.dataset.follow = f.id;
    const film = element("td"), cell = element("div", undefined, "follow-film"), name = element("div");
    name.append(element("strong", f.title), element("div", `${f.year} · ${TLFollow.libraryName(f.library)}${f.auto ? feedText(" · auto", " · auto") : ""}`, "muted"));
    cell.append(TLFollow.posterNode(f), name); film.append(cell);
    const stateCell = element("td");
    stateCell.append(TLFollow.badge(f), element("div", f.last_search ? feedText("Search ", "Recherche ") + TLFollow.ago(f.last_search) : feedText("Not searched yet", "Pas encore cherché"), "muted follow-last"));
    const releaseCell = element("td"), line = TLFollow.foundLine(f);
    if (line) releaseCell.append(line); else releaseCell.append(element("span", TLFollow.stateNote(f), "muted"));
    const actions = element("td", undefined, "follow-row-actions");
    if (f.state === "found") actions.append(TLFollow.review(f));
    actions.append(feedIconMenu(TLFollow.menuItems(f)));
    tr.append(film, stateCell, releaseCell, actions);
    tbody.append(tr);
  }
  table.append(tbody); wrap.append(table); body.append(wrap);
}
document.addEventListener("follows-changed", () => { if (typeof loadFeeds === "function") loadFeeds(); });
