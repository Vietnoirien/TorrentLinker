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
    fields.append(actions, result);
  }
}
