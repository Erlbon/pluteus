/* "Random mix" on the home page, and "Play all" and "Shuffle" for a folder page, shown inside the shell. Random mix asks the server for a mix
   from all libraries. The other two ask for the audio files of the folder (and, as the user chose in Settings, the folders below it). Each hands
   the list to the player in the shell (window.parent.plShell), which keeps playing while you browse or read. Shuffle asks for the list for a mix
   (without what a mix never holds: pluteus/mix.py) and plays it in random order. */
(function () {
  "use strict";
  var shell = null;
  try { shell = window.parent !== window ? window.parent.plShell : null; } catch (e) { shell = null; }
  var main = document.querySelector("main[data-queue]"), mix = document.getElementById("mix");
  if (shell && mix) {
    var start = document.getElementById("mix-play"), note = document.getElementById("mix-status");
    mix.hidden = false;
    start.addEventListener("click", function () {
      start.disabled = true;
      note.textContent = "Looking for something to play\u2026";
      fetch(mix.dataset.url + "?kind=" + document.getElementById("mix-kind").value, { credentials: "same-origin" })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          note.textContent = data.items.length ? "" : "Nothing to play was found.";
          if (data.items.length) shell.playQueue(data.items, 0);
        }).catch(function () { note.textContent = "The server did not answer."; })
        .then(function () { start.disabled = false; });
    });
  }
  if (!shell || !main) return;
  var heading = main.querySelector("h1");
  if (!heading) return;
  function make(label) {
    var b = document.createElement("button");
    b.type = "button"; b.className = "pl-btn pl-play-all"; b.textContent = label; b.hidden = true;
    return b;
  }
  var button = make("Play all"), shuffle = make("Shuffle");
  shuffle.style.marginLeft = "8px";
  heading.insertAdjacentElement("afterend", shuffle);
  heading.insertAdjacentElement("afterend", button);
  var items = null;
  fetch(main.dataset.queue, { credentials: "same-origin" })
    .then(function (r) { return r.ok ? r.json() : { items: [] }; })
    .then(function (data) {
      items = (data && data.items) || [];
      if (!items.length) return;
      button.textContent = "Play all (" + items.length + (data.truncated ? "+" : "") + ")";
      button.hidden = false;
      shuffle.hidden = false;
    }).catch(function () { /* no buttons */ });
  button.addEventListener("click", function () { if (items && items.length) shell.playQueue(items, 0); });
  shuffle.addEventListener("click", function () {
    shuffle.disabled = true;
    fetch(main.dataset.queue + "?mix=1", { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : { items: [] }; })
      .then(function (data) {
        if (data && data.items) shell.playShuffled(data.items);
      }).catch(function () { /* nothing to play */ })
      .then(function () { shuffle.disabled = false; });
  });
})();
