/* A playlist's page: Play all, Shuffle, play from one song, and (for a playlist of your own) rename, delete, move and take off. The rows carry
   what the player needs and the place of the song in the stored list; songs you cannot open now are not shown, so the places may have gaps. */
(function () {
  "use strict";
  var main = document.querySelector("main[data-playlist]");
  if (!main) return;
  var shell = null, list = main.querySelector(".pl-songs"), api = main.dataset.api, note = main.querySelector(".pl-flash"), busy = false;
  try { shell = window.parent !== window ? window.parent.plShell : null; } catch (e) { shell = null; }

  function songs() { return list ? Array.prototype.slice.call(list.children) : []; }
  function items() {
    return songs().map(function (row) {
      var d = row.dataset;
      return { title: d.title, url: d.url, view: d.view, folder: d.folder, page: d.page || "", linkText: d.linkText || "" };
    });
  }
  function button(name) { return main.querySelector("[data-do='" + name + "']"); }
  if (shell && list) {
    ["play", "shuffle"].forEach(function (name) { button(name).hidden = false; });
    button("play").addEventListener("click", function () { shell.playQueue(items(), 0); });
    button("shuffle").addEventListener("click", function () { shell.playShuffled(items()); });
    list.addEventListener("click", function (e) {
      var link = e.target.closest("a.pl-recent-link");
      if (!link || e.ctrlKey || e.metaKey || e.shiftKey) return;
      e.preventDefault();
      shell.playQueue(items(), songs().indexOf(link.closest("li")));
    });
  }
  if (!api) return;

  function send(method, body, done) {
    if (busy) return;
    busy = true;
    fetch(api, { method: method, credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })
      .then(function (r) { return r.json(); }, function () { return { error: "The server did not answer." }; })
      .catch(function () { return { error: "That did not work." }; })
      .then(function (d) {
        busy = false;
        note.hidden = !d.error;
        note.textContent = d.error || "";
        if (!d.error) done(d);
      });
  }
  /* the stored places after one song was taken out at `from` and, when it only moved, put in again at `to` */
  function renumber(from, to) {
    songs().forEach(function (row) {
      var at = Number(row.dataset.index);
      if (at === from) at = to;
      else {
        if (at > from) at--;
        if (to !== null && at >= to) at++;
      }
      row.dataset.index = at;
    });
  }
  if (list) list.addEventListener("click", function (e) {
    var b = e.target.closest("button[data-row]");
    if (!b) return;
    var row = b.closest("li"), from = Number(row.dataset.index), op = b.dataset.row;
    if (op === "remove") {
      send("POST", { op: "remove", index: from, url: row.dataset.url }, function () {
        row.remove(); renumber(from, null);
        main.querySelector(".pl-song-count").textContent = songs().length;
      });
      return;
    }
    var other = op === "up" ? row.previousElementSibling : row.nextElementSibling;
    if (!other) return;
    var to = Number(other.dataset.index);
    send("POST", { op: "move", index: from, to: to, url: row.dataset.url }, function () {
      renumber(from, to);
      list.insertBefore(row, op === "up" ? other : other.nextElementSibling);
      b.focus();
    });
  });
  button("rename").addEventListener("click", function () {
    var heading = main.querySelector("h1"), name = window.prompt("New name", heading.textContent);
    if (name && name.trim() && name !== heading.textContent) send("POST", { op: "rename", name: name }, function (d) { heading.textContent = document.title = d.name; });
  });
  button("delete").addEventListener("click", function () {
    if (window.confirm("Delete this playlist? The songs themselves stay. You cannot get the playlist back.")) {
      send("DELETE", {}, function () { location.href = main.dataset.playlist; });
    }
  });
  var tidy = button("tidy");
  if (tidy) tidy.addEventListener("click", function () { send("POST", { op: "tidy" }, function () { location.reload(); }); });
})();
