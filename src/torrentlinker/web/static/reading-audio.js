"use strict";

// A Reading room player owns its session and reports to the same resume history as Media.
const readingAudio = (() => {
  let active = null;
  let generation = 0;
  let saved = Promise.resolve();

  function report(player, closing = false) {
    const {audio, row, session} = player;
    if (!player.started || !Number.isFinite(audio.duration)) return saved;
    row.position = audio.currentTime;
    row.progress_updated = Date.now() / 1000;
    row.watched = row.watched || row.position >= audio.duration * 0.95;
    const body = {
      token: session.token,
      report: {report_sequence: ++player.reportSequence, queue: [row.id], current_id: row.id,
        index: 0, position: row.position,
        duration: audio.duration, paused: audio.paused || closing, command_ack: player.sequence},
    };
    const path = "media/sessions/" + session.id;
    if (closing) {
      return fetch("api/" + path, {method: "POST", keepalive: true, credentials: "same-origin",
        headers: {"Content-Type": "application/json", "X-TorrentLinker": "1"},
        body: JSON.stringify(body)});
    }
    saved = saved.catch(() => {}).then(() => api(path, body));
    return saved;
  }

  function stop() {
    generation++;
    const player = active;
    active = null;
    if (player) {
      player.audio.pause();
      report(player);
      player.audio.removeAttribute("src");
      player.audio.load();
      player.host.replaceChildren();
    }
    return saved.catch(error => toast(error.message, "bad"));
  }

  async function play(book, index, host, onProgress) {
    const previous = stop();
    const version = generation;
    const row = book.chapters[index];
    const client = state.clientId || state.setup?.default_client_id || "default";
    await previous;
    if (!host.isConnected || version !== generation) return;
    const session = await api("media/sessions", {client_id: client});
    if (version !== generation) return;
    const result = await api("media/sessions/" + session.id, {
      token: session.token, action: "play", media_ids: [row.id],
    });
    if (version !== generation || !host.isConnected) return;

    $("media-audio").pause();
    $("media-video").pause();
    const audio = element("audio");
    audio.controls = true;
    const player = {host, audio, row, session, started: false, reportSequence: 0, sequence: result.commands[0].sequence};
    active = player;
    const title = element("h3", book.title);
    const choose = element("select");
    const chapterLabel = say("Chapter", "Chapitre");
    choose.setAttribute("aria-label", chapterLabel);
    book.chapters.forEach((chapter, i) => {
      const option = new Option((i + 1) + ". " + chapter.title, String(i));
      option.disabled = !chapter.available;
      choose.add(option);
    });
    choose.selectedIndex = index;
    choose.onchange = () => guard(() => play(book, choose.selectedIndex, host, onProgress));
    host.replaceChildren(title, choose, audio);
    audio.setAttribute("aria-label", row.title);
    audio.onloadedmetadata = () => {
      if (active !== player) return;
      if (row.position > 0 && !row.watched && row.position < audio.duration) audio.currentTime = row.position;
      player.started = true;
      audio.play().catch(error => {
        if (error.name !== "NotAllowedError" && active === player) toast(error.message, "bad");
      });
    };
    let last = Date.now();
    const save = () => {
      if (active !== player || !player.started) return;
      last = Date.now();
      guard(() => report(player));
    };
    audio.ontimeupdate = () => { if (!audio.paused && Date.now() - last >= 5000) save(); };
    audio.onpause = audio.onseeked = () => { if (active === player) { save(); onProgress(); } };
    audio.onended = () => {
      if (active !== player) return;
      save();
      onProgress();
      const next = book.chapters.findIndex((chapter, i) => i > index && chapter.available);
      if (next >= 0) guard(() => play(book, next, host, onProgress));
    };
    audio.onerror = () => {
      if (active === player) toast(say("This audio file could not be played.", "Impossible de lire ce fichier audio."), "bad");
    };
    audio.src = "api/media/items/" + encodeURIComponent(row.id) + "/stream?client_id=" + encodeURIComponent(client);
  }
  window.addEventListener("pagehide", () => { if (active) report(active, true).catch(() => {}); });
  return {play, stop};
})();
