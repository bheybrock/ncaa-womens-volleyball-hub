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
    '<header class="site"><div class="bar"><a class="brand" href="index.html"><span class="ball">🏐</span> NCAA <span class="v">Volleyball</span></a>' +
    '<nav class="main" aria-label="Main">' + nav + '</nav><button type="button" class="theme-btn" id="theme-btn" aria-label="Switch between dark and light theme" title="Dark / light"></button></div></header>');
  var root = document.documentElement;
  function curTheme() { return root.dataset.theme || "dark"; }
  function paint() { document.getElementById("theme-btn").textContent = curTheme() === "dark" ? "☀️" : "🌙"; }
  paint();
  document.getElementById("theme-btn").addEventListener("click", function () {
    var t = curTheme() === "dark" ? "light" : "dark";
    root.dataset.theme = t;
    try { localStorage.setItem("theme", t); } catch (e) {}
    paint();
  });
  var reduce = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  // Little celebration: emoji confetti that rains from an element. Skipped for reduced motion.
  window.confetti = function (from) {
    if (reduce) return;
    var r = from ? from.getBoundingClientRect() : {left: innerWidth / 2, top: 80, width: 0, height: 0};
    var bits = ["🏐", "✨", "🎉", "💖", "⭐", "🏆"], layer = document.createElement("div");
    layer.className = "confetti"; layer.setAttribute("aria-hidden", "true");
    for (var i = 0; i < 28; i++) {
      var b = document.createElement("span");
      b.textContent = bits[i % bits.length];
      b.style.left = (r.left + r.width / 2) + "px"; b.style.top = (r.top + r.height / 2) + "px";
      b.style.setProperty("--dx", (Math.random() * 360 - 180) + "px");
      b.style.setProperty("--dy", (Math.random() * -220 - 40) + "px");
      b.style.setProperty("--rot", (Math.random() * 720 - 360) + "deg");
      b.style.animationDelay = (Math.random() * 120) + "ms";
      layer.appendChild(b);
    }
    document.body.appendChild(layer);
    setTimeout(function () { layer.remove(); }, 2200);
  };
  var brand = document.querySelector(".brand");
  brand.addEventListener("click", function (e) { if (page === "index") e.preventDefault(); window.confetti(brand.querySelector(".ball")); });
  document.body.insertAdjacentHTML("beforeend",
    '<footer class="site"><p>Women\'s NCAA Division I volleyball. Box scores and the tournament bracket come from the NCAA, ' +
    'through an <b>unofficial</b> community API (<a href="https://ncaa-api.henrygd.me">ncaa-api.henrygd.me</a>). ' +
    'Scores, rankings and conferences come from <a href="https://www.espn.com/womens-college-volleyball/">ESPN</a>. ' +
    "Not affiliated with the NCAA or ESPN. Made with 💖 for volleyball fans.</p>" +
    "<p><b>Court positions are estimates.</b> They are worked out from play-by-play text and team rotations, not measured, " +
    "so treat them as a fun guess. Statistics may contain errors.</p>" +
    '<p id="built"></p></footer>');
  getJSON("meta.json").then(function (m) {
    document.getElementById("built").textContent = "Games through " + m.games_through + " · site updated " + m.built;
  }, function () {});
})();
