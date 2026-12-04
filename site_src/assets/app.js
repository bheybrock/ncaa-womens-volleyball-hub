/* Shared helpers: header, footer, data loading. Plain JavaScript, no libraries. */
(function () {
  var NAV = [["index.html", "Teams", ["index", "team", "player"]], ["standings.html", "Standings", ["standings"]],
             ["bracket.html", "Bracket", ["bracket"]], ["players.html", "Players", ["players"]]];
  var page = document.body.dataset.page;

  window.esc = function (s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c];
    });
  };
  window.getJSON = function (path) {
    return fetch("data/" + path).then(function (r) {
      if (!r.ok) throw new Error(path + " (" + r.status + ")");
      return r.json();
    });
  };
  window.param = function (name) { return new URLSearchParams(location.search).get(name); };
  window.fail = function (msg) {
    document.getElementById("content").innerHTML = '<div class="notice warn">' + esc(msg) + "</div>";
  };
  window.teamLink = function (id, name) {
    return id ? '<a href="team.html?id=' + id + '">' + esc(name) + "</a>" : esc(name);
  };

  var nav = NAV.map(function (n) {
    var on = n[2].indexOf(page) >= 0;
    return '<a href="' + n[0] + '"' + (on ? ' class="active" aria-current="page"' : "") + ">" + n[1] + "</a>";
  }).join("");
  document.body.insertAdjacentHTML("afterbegin",
    '<header class="site"><div class="bar"><a class="brand" href="index.html">🏐 NCAA <span>Volleyball</span></a>' +
    '<nav class="main" aria-label="Main">' + nav + "</nav></div></header>");
  document.body.insertAdjacentHTML("beforeend",
    '<footer class="site"><p>Women\'s NCAA Division I volleyball. Box scores and the tournament bracket come from the NCAA, ' +
    'through an <b>unofficial</b> community API (<a href="https://ncaa-api.henrygd.me">ncaa-api.henrygd.me</a>). ' +
    'Scores, rankings and conferences come from <a href="https://www.espn.com/womens-college-volleyball/">ESPN</a>. ' +
    "Not affiliated with the NCAA or ESPN.</p>" +
    "<p><b>Court positions are estimates.</b> They are worked out from play-by-play text and team rotations, not measured, " +
    "so treat them as a fun guess. Statistics may contain errors.</p>" +
    '<p id="built"></p></footer>');
  getJSON("meta.json").then(function (m) {
    document.getElementById("built").textContent = "Games through " + m.games_through + " · site updated " + m.built;
  }, function () {});
})();
