"use strict";

async function arrConnections(root) {
  const sources = await request("arr", { action: "state" });
  root.replaceChildren();
  for (const app of ["Sonarr", "Radarr"]) {
    const id = app.toLowerCase(), saved = sources[id];
    const fields = box(root, app);
    const url = inputOf("url", saved?.url || "", app === "Sonarr" ? "http://sonarr:8989" : "http://radarr:7878");
    const key = inputOf("password");
    const result = note(saved ? `${saved.instance_name} · ${app} ${saved.version}` : "");
    result.setAttribute("role", "status");
    fields.append(labelled(say("Address", "Adresse"), url), labelled(say("API key", "Clé API"), key));
    const actions = element("div", undefined, "settings-actions");
    for (const [action, label] of [
      ["test", say("Test", "Tester")],
      ["connect", say("Save connection", "Enregistrer la connexion")],
    ]) {
      actions.append(button(label, async () => {
        const value = { url: url.value.trim(), api_key: key.value || undefined };
        const status = await request("arr", { action, app: id, value });
        if (action === "connect") await arrConnections(root);
        else result.textContent = `${status.instance_name} · ${app} ${status.version}`;
      }));
    }
    if (saved) actions.append(button(say("Disconnect", "Déconnecter"), async () => {
      await request("arr", { action: "disconnect", app: id });
      await arrConnections(root);
    }));
    const preview = element("div");
    if (saved && id === "radarr") actions.append(button(say("Preview import", "Simuler l’importation"), async () => {
      const report = await request("arr", {action: "preview", app: id});
      showImportPreview(preview, report);
    }));
    fields.append(actions, result, preview);
  }
}

function showImportPreview(root, report) {
  root.replaceChildren();
  const relations = {
    docker_path_alias: say("Docker path alias", "Alias de chemin Docker"),
    hardlink: say("Hardlink", "Lien physique"),
    independent_copy: say("Independent copy", "Copie indépendante"),
  };
  for (const mapping of report.roots) {
    const details = element("details"), proof = mapping.proof;
    details.append(element("summary", mapping.source + " → " +
      (mapping.local || say("Unmapped", "Sans correspondance")) + " · " +
      (proof ? relations[proof.relationship] : say("Unverified", "Non vérifié"))));
    if (proof) details.append(element("p", proof.source_path + " → " + proof.local_path),
      element("p", proof.client_id + " · " + proof.download_id + " · " + proof.size + " B"),
      element("p", proof.client_path + " → " + proof.torrent_local_path));
    root.append(details);
  }
  const buckets = {
    imported: say("Ready to import", "Prêts à importer"), skipped: say("Skipped", "Ignorés"),
    conflicted: say("Conflicts", "Conflits"), unsupported: say("Unsupported", "Non pris en charge"),
  };
  for (const [bucket, label] of Object.entries(buckets)) {
    const details = element("details");
    details.append(element("summary", label + " · " + report.counts[bucket]));
    for (const row of report.records[bucket].slice(0, 20))
      details.append(element("p", [row.kind, row.title || "#" + row.id, row.reason.replaceAll("_", " ")].join(" · ")));
    root.append(details);
  }
  root.append(button(say("Download full report", "Télécharger le rapport complet"), async () => {
    if (environment.mode === "desktop") {
      await request("arr", {action: "download-preview", value: report});
      return;
    }
    const a = element("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], {type: "application/json"}));
    a.download = "torrentlinker-import-preview.json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }));
}
