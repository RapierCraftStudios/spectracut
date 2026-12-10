// Larkspur Analytics: a fictional demo product. All names and numbers are invented.
(function () {
  var pref = null;
  try { pref = localStorage.getItem("larkspur.theme"); } catch (e) {}
  var t = pref && pref !== "auto" ? pref : (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  document.documentElement.dataset.theme = t;
})();

var DAYS = [31, 34, 33, 38, 41, 39, 46, 44, 49, 52, 50, 57, 55, 61];
var CAMPAIGNS = [
  ["Spring Bloom launch", "Email + social", "48,210", "6.4%", "up"],
  ["Orchard referral push", "Referral", "31,885", "4.9%", "up"],
  ["Winter clearance recap", "Email", "22,140", "2.1%", "down"],
  ["Heron partner webinar", "Webinar", "17,602", "5.7%", "up"],
  ["Lantern retargeting", "Paid social", "14,330", "1.8%", "down"],
  ["Moss newsletter issue 41", "Newsletter", "12,975", "3.6%", "up"]
];

function chart(el, data, labels) {
  var W = 640, H = 230, p = 28, max = Math.max.apply(null, data) + 6, min = 0;
  var x = function (i) { return p + i * (W - 2 * p) / (data.length - 1); };
  var y = function (v) { return H - 24 - (v - min) / (max - min) * (H - 44); };
  var s = "";
  for (var g = 0; g <= 4; g++) { var gy = y(min + g * (max - min) / 4); s += '<line class="grid" x1="' + p + '" x2="' + (W - p) + '" y1="' + gy + '" y2="' + gy + '"/><text x="0" y="' + (gy + 4) + '">' + Math.round(min + g * (max - min) / 4) + "k</text>"; }
  var pts = data.map(function (v, i) { return x(i) + "," + y(v); });
  s += '<polygon class="ar" points="' + p + "," + y(0) + " " + pts.join(" ") + " " + x(data.length - 1) + "," + y(0) + '"/><polyline class="ln" points="' + pts.join(" ") + '"/>';
  labels.forEach(function (l, i) { if (l) s += '<text x="' + x(i * 3) + '" y="' + (H - 4) + '">' + l + "</text>"; });
  el.innerHTML = s;
}

function shell(page, title, sub) {
  var links = [["index.html", "Dashboard", "dash"], ["detail.html", "Campaign", "detail"], ["settings.html", "Settings", "settings"]];
  document.body.innerHTML = '<div class="shell"><nav><div class="brand"><i></i>Larkspur</div>' +
    links.map(function (l) { return '<a href="' + l[0] + '"' + (l[2] === page ? ' class="on"' : "") + ">" + l[1] + "</a>"; }).join("") +
    '</nav><main><h1>' + title + '</h1><p class="sub">' + sub + '</p><div id="view"></div></main></div>';
  return document.getElementById("view");
}

function kpi(label, value, delta, up) {
  return '<div class="card"><div class="kpi-label">' + label + '</div><div class="kpi-value">' + value + '</div><div class="kpi-delta ' + (up ? "up" : "down") + '">' + delta + "</div></div>";
}

function dashboard() {
  var v = shell("dash", "Good morning, Wren", "Last 14 days across all campaigns. Data refreshed 4 minutes ago.");
  var loading = /[?&]loading=1/.test(location.search);   // deliberate bad state: a fetch that never resolves
  if (loading) {
    v.innerHTML = '<div class="kpis">' + [1, 2, 3, 4].map(function () { return '<div class="card"><div class="skeleton" style="width:50%"></div><div class="skeleton" style="height:34px;width:70%"></div><div class="skeleton" style="width:35%"></div></div>'; }).join("") +
      '</div><div class="card"><div class="skeleton" style="height:210px"></div><div class="loadmsg">Loading…</div></div>';
    return;
  }
  v.innerHTML = '<div class="kpis">' + kpi("Visitors", "186,420", "+12.4% vs prior", 1) + kpi("Sign-ups", "9,318", "+8.1% vs prior", 1) + kpi("Conversion", "5.0%", "-0.3 pts vs prior", 0) + kpi("Revenue", "$48,920", "+15.9% vs prior", 1) + "</div>" +
    '<div class="grid2"><div class="card"><h2>Visitors per day</h2><svg class="chart" id="ch" viewBox="0 0 640 230" preserveAspectRatio="none"></svg></div>' +
    '<div class="card"><h2>Top campaigns</h2><table><tr><th>Campaign</th><th>Visits</th></tr>' + CAMPAIGNS.slice(0, 5).map(function (c) { return "<tr><td>" + c[0] + "<small>" + c[1] + "</small></td><td>" + c[2] + "</td></tr>"; }).join("") + "</table></div></div>";
  chart(document.getElementById("ch"), DAYS, ["Mar 1", "", "", "Mar 4", "", "", "Mar 7", "", "", "Mar 10", "", "", "Mar 13", ""]);
}

function detail() {
  var v = shell("detail", "Spring Bloom launch", '<span class="pill">Active</span> &nbsp; Email + social &middot; started Mar 1');
  v.innerHTML = '<div class="kpis">' + kpi("Visits", "48,210", "+22.0% vs plan", 1) + kpi("Click rate", "6.4%", "+1.1 pts", 1) + kpi("Sign-ups", "2,904", "+9.5%", 1) + kpi("Cost per sign-up", "$3.12", "-$0.40", 1) + "</div>" +
    '<div class="grid2"><div class="card"><h2>Daily visits</h2><svg class="chart" id="ch" viewBox="0 0 640 230" preserveAspectRatio="none"></svg></div>' +
    '<div class="card"><h2>Audience segments</h2><table><tr><th>Segment</th><th>Share</th></tr><tr><td>Returning readers</td><td>38%</td></tr><tr><td>Newsletter subscribers</td><td>27%</td></tr><tr><td>Social first-touch</td><td>21%</td></tr><tr><td>Partner referrals</td><td>14%</td></tr></table></div></div>' +
    '<div class="card" style="margin-top:16px"><h2>Top landing pages</h2><table><tr><th>Page</th><th class="hide-sm">Source</th><th>Visits</th><th>Conv.</th></tr>' +
    [["/spring/garden-kit", "email", "14,802", "7.2%"], ["/spring/seed-club", "social", "11,265", "6.8%"], ["/spring/workshops", "email", "9,418", "5.1%"], ["/blog/first-bloom", "partner", "6,230", "4.4%"]].map(function (r) { return "<tr><td>" + r[0] + '</td><td class="hide-sm">' + r[1] + "</td><td>" + r[2] + "</td><td>" + r[3] + "</td></tr>"; }).join("") + "</table></div>";
  chart(document.getElementById("ch"), DAYS.map(function (d) { return d * 0.9 + 4; }), ["Mar 1", "", "", "Mar 4", "", "", "Mar 7", "", "", "Mar 10", "", "", "Mar 13", ""]);
}

function settings() {
  var v = shell("settings", "Settings", "Workspace preferences for Heron Valley Co.");
  var cur = localStorage.getItem("larkspur.theme") || "auto";
  v.innerHTML = '<div class="card"><h2>Appearance</h2><div class="row"><div>Theme<small>Choose how Larkspur looks on this device</small></div><select id="th">' +
    ["auto", "light", "dark", "midnight"].map(function (o) { return "<option" + (o === cur ? " selected" : "") + ">" + o + "</option>"; }).join("") + "</select></div>" +
    '<div class="row"><div>Compact tables<small>Fit more rows on screen</small></div><div class="tog"></div></div></div>' +
    '<div class="card" style="margin-top:16px"><h2>Notifications</h2>' +
    [["Weekly digest", "A Monday summary of your top campaigns", 1], ["Anomaly alerts", "Tell me when visits move more than 25% in a day", 1], ["Billing notices", "Invoices and plan changes", 0]].map(function (r) { return '<div class="row"><div>' + r[0] + "<small>" + r[1] + '</small></div><div class="tog' + (r[2] ? " on" : "") + '"></div></div>'; }).join("") + "</div>" +
    '<div class="card" style="margin-top:16px"><h2>Workspace</h2><div class="row"><div>Name<small>Shown in reports and invites</small></div><input value="Heron Valley Co." aria-label="Workspace name"></div></div>';
  document.getElementById("th").onchange = function (e) { localStorage.setItem("larkspur.theme", e.target.value); location.reload(); };
}

document.addEventListener("DOMContentLoaded", function () {
  var p = document.body.dataset.page;
  ({dash: dashboard, detail: detail, settings: settings})[p]();
  document.body.dataset.ready = "1";
});
