"use strict";
// The Radarr import (#256, ADR-0036): the Importer button and the takeover choice under the dry run,
// the confirmation of the one write made to Radarr, and a full-width sheet that follows the run.
const arrNumber = (n) => Number(n).toLocaleString(say("en-GB", "fr-FR"));
const arrReasons = () => ({
  verified_path: say("Verified path", "Chemin vérifié"),
  read: say("Read from Radarr", "Lu dans Radarr"),
  wanted_film: say("Wanted film followed", "Film voulu suivi"),
  never_propose: say("Excluded: never proposed", "Exclu : jamais proposé"),
  switches_ticked: say("Follow settings ticked", "Réglages des suivis cochés"),
  switch_ticked: say("Setting ticked", "Réglage coché"),
  hardlinks_on: say("Linking into the library on", "Lien dans la bibliothèque activé"),
  hardlinks_off: say("Radarr did not use hardlinks", "Radarr n’utilisait pas les liens"),
  naming_template: say("Naming template copied", "Modèle de nommage repris"),
  no_rename: say("Radarr did not rename", "Radarr ne renommait pas"),
  no_naming: say("No naming format", "Aucun format de nommage"),
  no_library: say("No library for it", "Aucune bibliothèque correspondante"),
  naming_token: say("Naming token not supported", "Jeton de nommage non pris en charge"),
  missing_tmdb_id: say("No TMDb id", "Sans identifiant TMDb"),
  no_file: say("No file", "Aucun fichier"),
  no_file_unmonitored: say("No file, not monitored", "Aucun fichier, non surveillé"),
  unmapped_root: say("Root folder without match", "Dossier racine sans correspondance"),
  unproven_root: say("Unproven folder", "Dossier non prouvé"),
  no_import_history: say("No import history", "Aucun historique d’import"),
  ambiguous_import_history: say("Ambiguous import history", "Historique d’import ambigu"),
  duplicate_destination: say("Same destination for two films", "Même destination pour deux films"),
  file_missing_or_size_differs: say("File missing or size differs", "Fichier absent ou taille différente"),
  ambiguous_torrent: say("Several possible torrents", "Plusieurs torrents possibles"),
  torrent_missing: say("Torrent not found", "Torrent introuvable"),
  torrent_file_differs: say("Torrent file differs", "Fichier du torrent différent"),
  usenet: say("Usenet: out of scope", "Usenet : hors du périmètre"),
});
function arrInfo(text, label) {
  const holder = document.createElement("span");
  holder.innerHTML = TLInfo.html(text, label || say("More information", "Plus d’infos"));
  return holder.firstChild;
}
function arrCopy(value) {
  const node = element("button", say("Copy", "Copier"), "ai-copy");
  node.type = "button";
  node.onclick = async () => {
    try { await navigator.clipboard.writeText(value); } catch {}
    node.textContent = say("Copied", "Copié");
    node.classList.add("done");
    setTimeout(() => { node.textContent = say("Copy", "Copier"); node.classList.remove("done"); }, 1600);
  };
  return node;
}
function arrHeading(text, tip) {
  const head = element("h4", text, "ai-heading");
  if (tip) head.append(" ", arrInfo(tip));
  return head;
}

// ---- The button, the takeover choice, and the confirmation ---------------------------------------------
function arrControls(onImport) {
  const root = element("div", undefined, "ai-controls");
  let takeover = "wait";
  // Busy only once the Owner has confirmed: the dialog opens on a button that is still itself.
  const client = environment.client_id;
  const go = element("button", say("Import", "Importer"), "primary");
  go.type = "button";
  go.onclick = async () => {
    if (go.disabled) return;
    if (takeover === "disable") {
      try {
        const clients = (await request("arr", { action: "download-clients", app: "radarr" })).filter((c) => c.enabled);
        if (!(await arrConfirmDisable(clients))) return;
      } catch (problem) { TLToast.error(problem); return; }
    }
    await TLToast.busy(go, () => guard(() => {
      if (client !== environment.client_id)
        throw Error(say("Wait for the selected client's settings.", "Attendez les paramètres du client sélectionné."));
      return onImport(takeover === "disable");
    }));
  };
  const why = arrInfo(say("Reads films, follows and settings from Radarr. Asks nothing.", "Lit les films, les suivis et les réglages de Radarr. Ne demande rien."));
  const row = element("div", undefined, "ai-go");
  row.append(go, why);
  const group = element("fieldset", undefined, "ai-takeover");
  group.append(element("legend", say("Taking over from Radarr", "Reprise de Radarr")));
  const options = [
    ["wait", say("Wait until Radarr stops", "Attendre l’arrêt de Radarr"),
      say("The default. TorrentLinker does not touch Radarr’s folders while Radarr answers, and writes nothing to Radarr.", "Par défaut. TorrentLinker ne touche pas aux dossiers de Radarr tant qu’il répond, et n’écrit rien dans Radarr.")],
    ["disable", say("Disable Radarr’s clients now", "Désactiver les clients de Radarr maintenant"),
      say("TorrentLinker turns off Radarr’s download clients itself, so it can take over at once. It is the only write ever made to Radarr.", "TorrentLinker désactive lui-même les clients de téléchargement de Radarr et prend la main tout de suite. C’est la seule écriture faite dans Radarr.")],
  ];
  for (const [value, label, tip] of options) {
    const line = element("label", undefined, "ai-option");
    const radio = document.createElement("input");
    radio.type = "radio"; radio.name = "arr-takeover"; radio.value = value; radio.checked = value === takeover;
    radio.onchange = () => { takeover = value; };
    line.append(radio, " ", label, " ", arrInfo(tip));
    group.append(line);
  }
  root.append(row, group);
  return root;
}
function arrConfirmDisable(clients) {
  return new Promise((resolve) => {
    const dialog = element("dialog", undefined, "ai-confirm");
    dialog.setAttribute("aria-labelledby", "ai-confirm-title");
    const title = element("h3", say("Disable Radarr’s clients?", "Désactiver les clients de Radarr ?"));
    title.id = "ai-confirm-title";
    const strong = element("p", say("This is the only write TorrentLinker will ever make to Radarr.", "C’est la seule écriture que TorrentLinker fera jamais dans Radarr."), "ai-strong");
    const detail = element("p", say("Radarr’s download clients are switched to “disabled”, nothing else. You can enable them again from Radarr.", "Les clients de téléchargement de Radarr passent à « désactivé », rien d’autre. Vous pouvez les réactiver depuis Radarr."), "muted");
    const list = element("ul", undefined, "ai-clients");
    for (const client of clients) {
      const li = element("li", client.name || client.implementation);
      if (client.implementation && client.implementation !== client.name) li.append(element("span", client.implementation, "muted"));
      list.append(li);
    }
    const actions = element("div", undefined, "settings-actions");
    const no = element("button", say("Cancel", "Annuler")), yes = element("button", say("Disable the clients", "Désactiver les clients"), "primary");
    no.type = yes.type = "button";
    let accepted = false;
    no.onclick = () => dialog.close();
    yes.onclick = () => { accepted = true; dialog.close(); };
    dialog.onclose = () => { dialog.remove(); resolve(accepted); };
    actions.append(no, yes);
    dialog.append(title, strong, detail);
    if (clients.length) dialog.append(list);
    dialog.append(actions);
    document.body.append(dialog);
    dialog.showModal();
  });
}

// ---- The run: status, what to delete, buckets, what was ticked -----------------------------------------
function arrAgo(epoch) {
  const s = Math.max(1, Math.round(Date.now() / 1000 - epoch));
  if (s < 90) return say(`${s} s ago`, `il y a ${s} s`);
  if (s < 5400) return say(`${Math.round(s / 60)} min ago`, `il y a ${Math.round(s / 60)} min`);
  return say(`${Math.round(s / 3600)} h ago`, `il y a ${Math.round(s / 3600)} h`);
}
const arrState = (imp) => ({ running: "running", interrupted: "running", waiting: "waiting", taken_over: "done", rolled_back: "rolled" }[imp.status] || "running");
const arrStateLabel = (imp) => ({
  running: say("In progress", "En cours"),
  waiting: say("Waiting for Radarr to stop", "En attente de l’arrêt de Radarr"),
  done: say("Done", "Terminé"),
  rolled: say("Rolled back", "Annulé"),
}[arrState(imp)]);
// A command (docker stop radarr) gets a code chip and a copy button; a sentence stays text.
const arrIsCommand = (hint) => /^[a-z][a-z0-9_-]*( \S+)+$/.test(hint) && !/[.…!]$/.test(hint);
function arrStage(imp) {
  const state = arrState(imp);
  const box = element("div", undefined, "ai-stage ai-" + state);
  const title = element("div", undefined, "ai-stage-title"), line = element("p", undefined, "muted");
  if (state === "running") {
    title.append(element("span", undefined, "ai-spin"), say("Import in progress", "Import en cours"));
    const bar = element("div", undefined, "ai-bar ai-indet");
    bar.append(element("span"));
    const read = Object.values(imp.counts).reduce((a, b) => a + b, 0);
    line.textContent = imp.error || `${arrNumber(read)} ` + say("titles read", "titres lus");
    box.append(title, bar, line);
  } else if (state === "waiting") {
    title.append(element("span", undefined, "ai-dot"), say("Waiting for Radarr to stop", "En attente de l’arrêt de Radarr"), " ",
      arrInfo(say("Your films are imported. TorrentLinker leaves Radarr’s folders alone as long as Radarr answers, so two organisers never run together. Stop the Radarr container, or disable its download clients: TorrentLinker takes over by itself, with no further click.", "Vos films sont importés. TorrentLinker ne touche pas aux dossiers de Radarr tant qu’il répond : deux organisateurs ne tournent jamais ensemble. Arrêtez le conteneur Radarr, ou désactivez ses clients de téléchargement : TorrentLinker prend la main seul, sans autre clic.")));
    line.textContent = say("Radarr still answers", "Radarr répond encore") +
      (imp.last_probe ? " · " + say("checked ", "vérifié ") + arrAgo(imp.last_probe) : "");
    box.append(title, line, element("p", say("TorrentLinker does not touch Radarr’s folders yet.", "TorrentLinker ne touche pas encore aux dossiers de Radarr."), "ai-lead"));
    if (imp.stop_hint) {
      const hint = element("div", undefined, "ai-hint");
      if (arrIsCommand(imp.stop_hint)) hint.append(element("code", imp.stop_hint), arrCopy(imp.stop_hint));
      else hint.append(element("span", imp.stop_hint));
      box.append(hint);
    }
  } else if (state === "rolled") {
    const out = imp.rollback, made = (...kinds) => out.removed.filter((r) => kinds.includes(r.kind)).length;
    title.append(element("span", "↺", "ai-ok"), say("Import rolled back", "Import annulé"), " ",
      arrInfo(say("Unchanged records were removed, the ones you changed since were kept. Nothing was written to Radarr, and the files stay where Tâches put them.", "Les enregistrements inchangés ont été retirés, ceux que vous avez modifiés depuis sont gardés. Rien n’a été écrit dans Radarr, et les fichiers restent où Tâches les a rangés.")));
    line.textContent = `${arrNumber(made("movie", "episode"))} ` + say("follows removed", "suivis retirés") + ` · ${arrNumber(made("adoption"))} ` + say("adopted downloads removed", "téléchargements adoptés retirés") +
      ` · ${arrNumber(out.unticked.length)} ` + say("settings unticked", "réglages décochés") + " · " + arrAgo(out.at);
    box.append(title, line);
    return box;
  } else {
    title.append(element("span", "✓", "ai-ok"), say("TorrentLinker has taken over", "TorrentLinker a pris la main"));
    line.textContent = imp.takeover?.how === "confirmed"
      ? say("Radarr’s clients were disabled at import.", "Les clients de Radarr ont été désactivés à l’import.")
      : say("Radarr no longer answers.", "Radarr ne répond plus.");
    box.append(title, line);
  }
  const disabled = imp.takeover ? imp.takeover.how === "confirmed" : false;
  box.append(element("p", disabled ? say("Takeover: disable Radarr’s clients", "Reprise : clients de Radarr désactivés") : say("Takeover: wait until Radarr stops", "Reprise : attendre l’arrêt de Radarr"), "ai-mode"));
  return box;
}
function arrCleanup(imp) {
  const wrap = element("div");
  wrap.append(arrHeading(say("You can delete", "Vous pouvez supprimer"), say("TorrentLinker never deletes these for you. Do it by hand, in your Docker host and in Prowlarr.", "TorrentLinker ne supprime rien de tout ça. À faire à la main, sur votre hôte Docker et dans Prowlarr.")));
  const list = element("ul", undefined, "ai-delete");
  const labels = {
    container: say("Radarr container", "Conteneur Radarr"), app: say("The Radarr app", "L’application Radarr"),
    volume: say("Volume / AppData", "Volume / AppData"), folder: say("Folder / AppData", "Dossier / AppData"),
    prowlarr_app: say("Radarr’s entry in Prowlarr", "Entrée de Radarr dans Prowlarr"),
  };
  for (const item of imp.deletable) {
    const li = element("li");
    const text = element("span", undefined, "ai-delete-text");
    const url = item.kind === "prowlarr_app" ? /entry for (.+)\.$/.exec(item.detail)?.[1] : "";
    const detail = item.kind === "prowlarr_app"
      ? say(`Prowlarr › Settings › Apps › ${url || "Radarr"}`, `Prowlarr › Paramètres › Applications › ${url || "Radarr"}`) : item.detail;
    text.append(element("span", labels[item.kind] || item.label, "ai-delete-label"));
    if (detail) text.append(element("code", detail));
    li.append(text);
    if (detail) li.append(arrCopy(detail));
    list.append(li);
  }
  wrap.append(list);
  return wrap;
}
function arrBuckets(imp) {
  const wrap = element("div"), labels = arrReasons();
  wrap.append(arrHeading(say("Result", "Résultat"), say("Each count opens the reasons. The full report stays downloadable from the dry run.", "Chaque total ouvre les raisons. Le rapport complet reste téléchargeable depuis la simulation.")));
  const names = { imported: say("Imported", "Importés"), skipped: say("Skipped", "Ignorés"), conflicted: say("Conflicts", "En conflit"), unsupported: say("Unsupported", "Non pris en charge") };
  for (const [key, label] of Object.entries(names)) {
    const details = element("details", undefined, "ai-bucket ai-b-" + key), summary = element("summary");
    summary.append(element("span", label), element("strong", arrNumber(imp.counts[key])));
    details.append(summary);
    for (const [reason, count] of Object.entries(imp.reasons[key] || {})) {
      const line = element("div", undefined, "ai-reason");
      line.append(element("span", labels[reason] || reason.replaceAll("_", " ")), element("b", arrNumber(count)));
      details.append(line);
    }
    wrap.append(details);
  }
  const adopted = imp.status === "rolled_back" ? null : arrAdopted(imp);
  if (adopted) wrap.append(adopted);
  return wrap;
}
function arrTicked(imp) {
  const wrap = element("div"), imported = imp.reasons.imported || {}, list = element("ul", undefined, "ai-ticked");
  const made = imp.records.created + imp.records.updated + imp.records.unchanged;
  const items = [];
  if (made) items.push([say("Follows", "Suivis"), say(`${arrNumber(made)} films`, `${arrNumber(made)} films`)]);
  if (imported.switches_ticked) items.push(
    [say("Automatic download", "Télécharger automatiquement")], [say("Each title keeps its library", "Chaque titre garde sa bibliothèque")],
    [say("Try another release", "Essayer une autre release")], [say("Daily limits lifted", "Limites journalières levées")]);
  if (imported.switch_ticked) items.push([say("Trust the names", "Faire confiance aux noms")]);
  if (imported.hardlinks_on) items.push([say("Link into the library", "Lier dans la bibliothèque")]);
  if (imported.naming_template) items.push([say("Naming template", "Modèle de nommage")]);
  if (!items.length) return wrap;
  wrap.append(arrHeading(say("Settings ticked", "Réglages cochés"), say("Each one is a switch on an existing feature, ticked from what Radarr did. You can change them later in Settings.", "Chacun est un interrupteur sur une fonction existante, coché d’après ce que faisait Radarr. Vous pourrez les changer ensuite dans Paramètres.")));
  for (const [label, value] of items) {
    const li = element("li");
    li.append(element("span", "✓", "ai-check"), element("span", label));
    if (value) li.append(element("code", value));
    list.append(li);
  }
  wrap.append(list);
  return wrap;
}
function arrBody(imp, onRollback) {
  const body = element("div", undefined, "ai-body");
  body.append(arrStage(imp));
  if (arrState(imp) === "done" && imp.deletable?.length) body.append(arrCleanup(imp));
  body.append(arrBuckets(imp));
  if (arrState(imp) === "rolled") body.append(arrKept(imp));
  else body.append(arrTicked(imp));
  if (imp.profiles?.length) { const p = arrProfiles(imp.profiles); p.classList.add("ai-wide"); body.append(p); }
  if (arrState(imp) === "done" && onRollback) { const bar = arrRollbackBar(imp, onRollback); bar.classList.add("ai-wide"); body.append(bar); }
  return body;
}
const arrBlank = () => ({
  status: "running", counts: { imported: 0, skipped: 0, conflicted: 0, unsupported: 0 }, reasons: {},
  records: { created: 0, updated: 0, unchanged: 0 }, takeover: null, stop_hint: "", deletable: [], error: "", adopted: [], profiles: [],
});

// ---- #257: what each quality profile becomes ---------------------------------------------------------------
const arrFields = () => ({ quality: say("Quality", "Qualité"), audio: say("Language", "Langue"), group: say("Release group", "Groupe de release"), size: say("Size", "Taille") });
const arrGo = (bytes) => `${Math.round(bytes / 1024 ** 3 * 10) / 10}`.replace(".", say(".", ",")) + say(" GB", " Go");
function arrRulesText(profile) {
  const rules = profile.rules || {}, quality = rules.required?.quality || [], parts = [];
  if (quality.length) parts.push(say("Requires ", "Exige ") + quality.join(say(" or ", " ou ")));
  else parts.push(say("Accepts every quality", "Accepte toutes les qualités"));
  if (rules.preferred?.quality?.length) parts.push(say("prefers ", "préfère ") + rules.preferred.quality[0]);
  parts.push(profile.upgrade_allowed && profile.upgrade_to ? say("upgrades up to ", "mise à niveau jusqu’à ") + profile.upgrade_to : say("no upgrade", "pas de mise à niveau"));
  if (rules.min_size && rules.max_size) parts.push(say("size ", "taille ") + arrGo(rules.min_size) + say(" to ", " à ") + arrGo(rules.max_size));
  else if (rules.max_size) parts.push(say("size up to ", "taille jusqu’à ") + arrGo(rules.max_size));
  else if (rules.min_size) parts.push(say("size from ", "taille à partir de ") + arrGo(rules.min_size));
  else parts.push(say("no size limit", "aucune limite de taille"));
  return parts.join(" · ");
}
function arrFormatBecomes(profile, format) {
  const field = arrFields()[format.field] || format.field;
  if (format.field === "size") return say("Size: limit", "Taille : limite");
  const tongue = { fr: say("French", "français"), en: say("English", "anglais") };
  const values = (format.values || []).map((v) => (format.field === "audio" && tongue[v]) || v).join(", ");
  const rules = profile.rules || {};
  const how = format.score < 0 ? say("avoids", "évite") : rules.required?.[format.field] ? say("requires", "exige") : say("prefers", "préfère");
  return `${field} : ${how} ${values}`;
}
function arrProfileRow(profile) {
  const details = element("details", undefined, "ai-profile"), summary = element("summary");
  const dropped = profile.custom_formats?.dropped || [], translated = profile.custom_formats?.translated || [];
  const name = element("span", undefined, "ai-profile-name");
  name.append(element("b", profile.name), element("span", "→", "ai-arrow"), element("span", profile.release_score?.name || profile.name));
  const tail = element("span", undefined, "ai-profile-tail");
  if (dropped.length) tail.append(element("span", say(`${dropped.length} dropped`, `${dropped.length} abandonné${dropped.length > 1 ? "s" : ""}`), "ai-chip ai-chip-warn"));
  summary.append(name, tail);
  details.append(summary, element("p", arrRulesText(profile), "ai-rules"));
  for (const note of profile.notes || []) details.append(element("p", note, "muted ai-rules"));
  if (translated.length) {
    const head = element("h5", say("Custom formats translated", "Formats personnalisés repris") + " · " + translated.length, "ai-sub");
    const list = element("ul", undefined, "ai-formats");
    for (const f of translated) {
      const li = element("li");
      li.append(element("span", f.name), element("span", "→", "ai-arrow"), element("span", arrFormatBecomes(profile, f), "muted"));
      list.append(li);
    }
    details.append(head, list);
  }
  if (dropped.length) {
    const head = element("h5", say("Dropped", "Abandonnés") + " · " + dropped.length, "ai-sub");
    head.append(" ", arrInfo(say("ReleaseScore cannot test these. They are left out, so a release they used to forbid or favour is scored without them.", "ReleaseScore ne sait pas les tester. Ils sont laissés de côté : une release qu’ils interdisaient ou favorisaient est notée sans eux.")));
    const list = element("ul", undefined, "ai-formats ai-dropped");
    for (const f of dropped) {
      const li = element("li");
      li.append(element("span", f.name), element("span", say(f.reason, f.reason_fr || "Critère non pris en charge : non repris"), "muted"));
      list.append(li);
    }
    details.append(head, list);
  }
  return details;
}
const arrProfilesTip = () => say("Each Radarr quality profile becomes a ReleaseScore profile: allowed qualities, cutoff and size limits are translated, and so are the custom formats that test resolution, source, language, release group or size.", "Chaque profil de qualité de Radarr devient un profil ReleaseScore : qualités autorisées, seuil et limites de taille sont traduits, tout comme les formats personnalisés qui testent la résolution, la source, la langue, le groupe de release ou la taille.");
function arrProfiles(profiles) {
  const list = element("div", undefined, "ai-profiles"), wrap = element("div");
  for (const profile of profiles) list.append(arrProfileRow(profile));
  wrap.append(arrHeading(say("Quality profiles", "Profils de qualité") + " · " + profiles.length, arrProfilesTip()), list);
  return wrap;
}

// ---- #258: downloads adopted at import, and the rollback ---------------------------------------------------
const ARR_ADOPTED_SHOWN = 6;
const arrAdoptReasons = () => ({
  usenet: say("Usenet: out of scope", "Usenet : hors du périmètre"),
  torrent_missing: say("Torrent not found", "Torrent introuvable"),
  no_follow: say("No follow", "Sans suivi"),
});
function arrAdopted(imp) {
  if (!imp.adopted?.length) return null;
  const details = element("details", undefined, "ai-bucket ai-b-adopted"), summary = element("summary");
  const label = element("span", say("Downloads in progress adopted", "Téléchargements en cours adoptés"));
  label.append(" ", arrInfo(say("Downloads still in Radarr’s queue at import. Each title got a follow, and once Radarr is taken over the torrent is ranged into its library when it completes.", "Téléchargements encore dans la file de Radarr à l’import. Chaque titre a reçu un suivi, et une fois Radarr remplacé, le torrent est rangé dans sa bibliothèque à la fin du téléchargement.")));
  summary.append(label, element("strong", arrNumber(imp.adopted.length)));
  details.append(summary);
  for (const row of imp.adopted.slice(0, ARR_ADOPTED_SHOWN)) {
    const line = element("div", undefined, "ai-adopt"), text = element("span", undefined, "ai-adopt-text");
    text.append(element("span", row.film || row.title), element("code", row.release || row.title));
    if (row.folder) line.title = row.folder;
    const tags = element("span", undefined, "ai-adopt-tags");
    tags.append(element("span", `${row.progress ?? 0} %`, "muted"));
    if (arrAdoptReasons()[row.reason]) tags.append(element("span", arrAdoptReasons()[row.reason], "muted"));
    if (row.follow) tags.append(element("span", say("Follow", "Suivi"), "ai-chip"));
    if (row.range) tags.append(element("span", "Auto", "ai-chip"));
    line.append(text, tags);
    details.append(line);
  }
  const more = imp.adopted.length - ARR_ADOPTED_SHOWN;
  if (more > 0) details.append(element("p", say(`and ${more} more`, `et ${more} autres`), "muted ai-more"));
  return details;
}
const arrSwitchLabels = () => ({
  "follows.auto": say("Automatic download", "Télécharger automatiquement"),
  "follows.keep_library": say("Each title keeps its library", "Chaque titre garde sa bibliothèque"),
  "follows.retry": say("Try another release", "Essayer une autre release"),
  "follows.daily_gb": say("Daily limits lifted", "Limites journalières levées"),
  "follows.daily_torrents": say("Daily limits lifted", "Limites journalières levées"),
  "follows.upgrade": say("Automatic upgrades", "Mises à niveau automatiques"),
  trust_names: say("Trust the names", "Faire confiance aux noms"),
  link_into_library: say("Link into the library", "Lier dans la bibliothèque"),
});
function arrKeptTitle(row) {
  if (row.kind !== "switch") return row.title;
  return arrSwitchLabels()[row.id] || (row.id.startsWith("naming:") ? say("Naming template", "Modèle de nommage") : row.title);
}
function arrKeptReason(row) {
  const fields = row.fields || [];
  if (fields.includes("recreated")) return say("Follow deleted then recreated", "Suivi supprimé puis recréé");
  if (fields.includes("profile")) return say("Quality profile changed", "Profil de qualité changé");
  if (fields.includes("library") || fields.includes("keep_library")) return say("Library folder changed", "Dossier de bibliothèque changé");
  if (fields.includes("auto")) return say("Follow paused", "Suivi mis en pause");
  if (row.reason === "used_by_kept_follow") return say("Used by a follow that was kept", "Utilisé par un suivi gardé");
  return say("Changed since the import", "Modifié depuis l’import");
}
function arrKept(imp) {
  const kept = imp.rollback.kept, wrap = element("div");
  wrap.append(arrHeading(say("Kept because changed since", "Gardés car modifiés depuis") + " · " + kept.length,
    say("You changed these after the import, so the rollback left them alone. Remove them by hand if you want them gone.", "Vous les avez modifiés après l’import : l’annulation n’y a pas touché. Retirez-les à la main si vous n’en voulez plus.")));
  const list = element("ul", undefined, "ai-formats ai-kept");
  for (const row of kept) {
    const li = element("li");
    li.append(element("span", arrKeptTitle(row)), element("span", arrKeptReason(row), "muted"));
    list.append(li);
  }
  wrap.append(list);
  return wrap;
}
function arrRollbackBar(imp, onRollback) {
  const bar = element("div", undefined, "ai-rollback");
  const text = element("span", say("Not what you wanted?", "Ce n’est pas ce que vous attendiez ?"), "muted");
  text.append(" ", arrInfo(say("Removes what the import created, keeps what you changed since. Writes nothing to Radarr.", "Retire ce que l’import a créé, garde ce que vous avez modifié depuis. N’écrit rien dans Radarr.")));
  const go = element("button", say("Roll back the import", "Annuler l’import"), "ai-danger");
  go.type = "button";
  go.onclick = async () => { if (await arrConfirmRollback(imp)) await TLToast.busy(go, () => guard(() => onRollback(imp.run_id))); };
  bar.append(text, go);
  return bar;
}
function arrConfirmRollback(imp) {
  return new Promise((resolve) => {
    const dialog = element("dialog", undefined, "ai-confirm");
    dialog.setAttribute("aria-labelledby", "ai-rollback-title");
    const title = element("h3", say("Roll back the Radarr import?", "Annuler l’import de Radarr ?"));
    title.id = "ai-rollback-title";
    const strong = element("p", say("Records the import created and you did not touch are removed.", "Les enregistrements créés par l’import et que vous n’avez pas touchés sont retirés."), "ai-strong");
    const list = element("ul", undefined, "ai-effects");
    const rows = [
      ["−", say("Follows, adopted downloads and library links from this import: removed if unchanged", "Suivis, téléchargements adoptés et liens de bibliothèque de cet import : retirés s’ils sont inchangés")],
      ["=", say("Those you changed since: kept, and listed afterwards", "Ceux que vous avez modifiés depuis : gardés, puis listés")],
      ["○", say("Settings ticked by the import: unticked", "Réglages cochés par l’import : décochés")],
      ["✓", say("Nothing is written to Radarr. Files stay where Tâches put them", "Rien n’est écrit dans Radarr. Les fichiers restent où Tâches les a rangés")],
    ];
    for (const [mark, text] of rows) {
      const li = element("li");
      li.append(element("span", mark, "ai-mark"), element("span", text));
      list.append(li);
    }
    const detail = element("p", undefined, "muted");
    detail.append(say("Downloads adopted at import keep downloading. ", "Les téléchargements adoptés à l’import continuent. "), arrInfo(say("Only their follow is undone, so they are no longer ranged automatically when they complete.", "Seul leur suivi est défait : ils ne seront plus rangés automatiquement à la fin.")));
    const actions = element("div", undefined, "settings-actions");
    const no = element("button", say("Keep the import", "Garder l’import")), yes = element("button", say("Roll back the import", "Annuler l’import"), "ai-danger");
    no.type = yes.type = "button";
    let accepted = false;
    no.onclick = () => dialog.close();
    yes.onclick = () => { accepted = true; dialog.close(); };
    dialog.onclose = () => { dialog.remove(); resolve(accepted); };
    actions.append(no, yes);
    dialog.append(title, strong, list, detail, actions);
    document.body.append(dialog);
    dialog.showModal();
  });
}

// ---- The flow, appended under the dry run --------------------------------------------------------------
function arrImportFlow() {
  const flow = element("div", undefined, "ai-flow"), controls = element("div");
  const summary = element("section", undefined, "ai-card ai-summary");
  const text = element("div"), line = element("p", undefined, "muted");
  text.append(element("h3", say("Radarr import", "Import de Radarr")), line);
  const sheet = element("dialog", undefined, "ai-sheet");
  const header = element("div", undefined, "ai-sheet-head");
  const badge = element("span", undefined, "ai-badge");
  const close = element("button", say("Close", "Fermer"));
  close.type = "button"; close.onclick = () => sheet.close();
  header.append(element("h3", say("Radarr import", "Import de Radarr")), badge, close);
  const content = element("div", undefined, "ai-sheet-content");
  sheet.append(header, content);
  summary.append(text, button(say("See the import", "Voir l’import"), async () => { sheet.showModal(); }));
  summary.hidden = true;
  flow.append(controls, summary, sheet);
  let timer = 0;
  const rollback = async (runId) => {   // the rollback answers with its own result: the sheet shows the run's status
    await request("arr", { action: "rollback", app: "radarr", value: { run_id: runId } });
    render(await request("arr", { action: "import-status", app: "radarr" }));
  };
  const render = (imp) => {
    summary.hidden = false;
    content.replaceChildren(arrBody(imp, rollback));
    line.textContent = `${arrNumber(imp.counts.imported)} ` + say("imported", "importés") + " · " + arrStateLabel(imp);
    badge.className = "ai-badge ai-" + arrState(imp);
    badge.textContent = arrStateLabel(imp);
    if (["done", "rolled"].includes(arrState(imp))) { clearInterval(timer); timer = 0; }
  };
  const poll = () => {
    if (timer) return;
    timer = setInterval(async () => {
      if (!flow.isConnected) { clearInterval(timer); timer = 0; return; }
      try {
        const next = await request("arr", { action: "import-status", app: "radarr" });
        if (next.status) render(next);
      } catch {}
    }, 2000);
  };
  const start = async (confirmed) => {
    render(arrBlank());
    sheet.showModal();
    poll();
    try {
      render(await request("arr", { action: "import", app: "radarr", value: confirmed ? { confirm_disable_clients: true } : {} }));
    } catch (error) {
      clearInterval(timer); timer = 0;
      throw error;
    }
  };
  controls.hidden = true;
  controls.append(arrControls(start));
  request("arr", { action: "import-status", app: "radarr" }).then((imp) => {
    if (!imp.status) return;
    render(imp);
    if (!["done", "rolled"].includes(arrState(imp))) poll();
  }).catch(() => {});
  // Before the import, the sheet opens on the quality profiles of the dry run.
  const showControls = (report) => {
    controls.hidden = false;
    controls.querySelector(".ai-profiles-open")?.remove();
    if (!report?.profiles?.length) return;
    const open = element("button", say("Quality profiles", "Profils de qualité") + " · " + report.profiles.length, "ai-profiles-open");
    open.type = "button";
    open.onclick = () => {
      const lead = element("p", undefined, "muted");
      lead.append(say("What the import will do. Nothing is written yet.", "Ce que fera l’import. Rien n’est encore écrit."));
      badge.className = "ai-badge"; badge.textContent = say("Dry run", "Simulation");
      content.replaceChildren(lead, arrProfiles(report.profiles));
      sheet.showModal();
    };
    controls.querySelector(".ai-go").append(open);
  };
  return { node: flow, showControls };
}
