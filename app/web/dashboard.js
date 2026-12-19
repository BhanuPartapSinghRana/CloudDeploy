"use strict";
const $ = (s) => document.querySelector(s);
const icons = {
  grid: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  box: "M12 2 3 7v10l9 5 9-5V7z M3 7l9 5 9-5 M12 12v10 M7.5 4.5l9 5",
  out: "M6 18 19 5M6 5h13v13",
  moon: "M20 15A9 9 0 0 1 9 3a9 9 0 1 0 11 12Z",
  sun: "M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1 1m12 12 1 1M5 19l1-1M18 6l1-1M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0",
  layers: "M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5",
  refresh:
    "M20 10a8 8 0 0 0-14-4L3 9m0-6v6h6M4 14a8 8 0 0 0 14 4l3-3m0 6v-6h-6",
  plus: "M12 5v14M5 12h14",
  pulse: "M2 12h5l3-9 4 18 3-9h5",
  server: "M3 4h18v6H3z M3 14h18v6H3zM6 7h1m-1 10h1",
  db: "M3 6a9 4 0 1 0 18 0 9 4 0 1 0-18 0v12a9 4 0 0 0 18 0V6M3 12a9 4 0 0 0 18 0",
  chart: "M3 3v18h18M8 16v-5m5 5V5m5 11V9",
  arrow: "M4 12h16m-6-6 6 6-6 6",
  clock: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M12 6v6l4 2",
  check: "M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M7 12l3 3 7-7",
};
const icon = (name) =>
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true"><path d="' +
  icons[name] +
  '"/></svg>';
document
  .querySelectorAll("[data-i]")
  .forEach((el) => (el.innerHTML = icon(el.dataset.i)));
function theme(dark) {
  document.documentElement.classList.toggle("dark", dark);
  $("#theme").innerHTML = icon(dark ? "sun" : "moon");
  localStorage.theme = dark ? "dark" : "light";
}
theme(localStorage.theme === "dark");
$("#theme").onclick = () => theme(localStorage.theme !== "dark");
let series = [],
  stack = [null],
  next,
  requestId = 0;
const metrics = [
  ["Total requests", "pulse", "var(--blue)"],
  ["Success rate", "check", "var(--green)"],
  ["Avg. latency", "clock", "#9454eb"],
  ["Releases", "box", "#ed8924"],
];
function values(p) {
  return [
    p.requests,
    p.requests ? 100 * (1 - p.failures / p.requests) : null,
    p.requests ? (1000 * p.elapsed) / p.requests : null,
    p.releases,
  ];
}
function cards() {
  const total = { requests: 0, failures: 0, elapsed: 0, releases: 0 };
  for (const p of series) for (const k of Object.keys(total)) total[k] += p[k];
  const nums = values(total);
  $(".cards").innerHTML = metrics
    .map(([name, img, color], i) => {
      const a = series.map((p) => values(p)[i] ?? 0);
      const max = Math.max(...a, 1);
      const path = line(a.map((v, j) => [(100 * j) / 59, 33 - (v * 30) / max]));
      const num =
        nums[i] === null
          ? "—"
          : nums[i].toLocaleString(undefined, {
              maximumFractionDigits: i === 1 ? 2 : 1,
              notation: nums[i] > 99999 ? "compact" : "standard",
            }) + (i === 1 ? "%" : i === 2 ? "<small>ms</small>" : "");
      return (
        '<article><div class="metric"><i>' +
        icon(img) +
        "</i>" +
        name +
        '</div><div class="row"><strong>' +
        num +
        '</strong><svg class="spark" viewBox="0 0 100 36" preserveAspectRatio="none" aria-hidden="true">' +
        area(path, "s" + i, color, 100, 36) +
        "</svg></div></article>"
      );
    })
    .join("");
}
function line(points) {
  return "M" + points.map((p) => p.join(",")).join(" L");
}
function area(path, id, color, x, y) {
  return (
    '<defs><linearGradient id="' +
    id +
    '" x1="0" x2="0" y1="0" y2="1"><stop stop-color="' +
    color +
    '" stop-opacity=".25"/><stop offset="1" stop-color="' +
    color +
    '" stop-opacity=".015"/></linearGradient></defs><path d="' +
    path +
    " V" +
    y +
    " H" +
    x +
    ' Z" fill="url(#' +
    id +
    ')"/><path d="' +
    path +
    '" stroke="' +
    color +
    '" stroke-linecap="round" stroke-linejoin="round" fill="none" stroke-width="2.25"/>'
  );
}
function time(ts) {
  return new Date(ts * 1000).toLocaleTimeString([], {
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
    ...(+$("#range").value < 60 ? { second: "2-digit" } : {}),
  });
}
function plot() {
  if (!series.length || $("#summary").hidden) return;
  const svg = $("#graph"),
    w = svg.clientWidth - 54,
    h = svg.clientHeight - 34,
    left = 40;
  const max = Math.ceil(Math.max(4, ...series.map((p) => p.requests)) / 4) * 4;
  const x = (i) => left + (i * w) / 59,
    y = (v) => 10 + h * (1 - v / max);
  let s = "";
  for (let i = 0; i <= 4; i++) {
    let v = (i * max) / 4;
    s +=
      '<text x="32" y="' +
      (y(v) + 4) +
      '" text-anchor="end">' +
      v.toLocaleString("en", { notation: "compact" }) +
      '</text><path d="M40 ' +
      y(v) +
      "h" +
      w +
      '" stroke="var(--line)" stroke-dasharray="4 4"/>';
  }
  const ticks = w < 400 ? 3 : 6;
  for (let i = 0; i <= ticks; i++) {
    const j = Math.round((i * 59) / ticks);
    s +=
      '<text x="' +
      x(j) +
      '" y="' +
      (h + 31) +
      '" text-anchor="' +
      (i === ticks ? "end" : i === 0 ? "start" : "middle") +
      '">' +
      time(series[j].ts) +
      "</text>";
  }
  const path = (k) => line(series.map((p, i) => [x(i), y(p[k])]));
  svg.innerHTML =
    s +
    area(path("requests"), "area", "var(--blue)", left, h + 10) +
    '<path d="' +
    path("failures") +
    '" stroke="var(--red)" fill="none" stroke-width="1.6"/>';
  const tip = $("output");
  svg.onpointermove = (e) => {
    const j = Math.max(
        0,
        Math.min(
          59,
          Math.round(
            ((e.clientX - svg.getBoundingClientRect().left - left) * 59) / w,
          ),
        ),
      ),
      p = series[j];
    tip.textContent =
      time(p.ts) + "\n" + p.requests + " requests · " + p.failures + " errors";
    tip.hidden = false;
    tip.style.left =
      Math.max(0, Math.min(w + 48 - tip.offsetWidth, x(j) - 70)) + "px";
  };
  svg.onpointerleave = () => (tip.hidden = true);
  const t = +$("#range").value;
  $("#interval").textContent =
    "Per " + (t >= 60 ? t / 60 + " min" : t + " sec");
}
new ResizeObserver(plot).observe($("#plot"));
function table(rows, all) {
  const body = $("tbody");
  body.replaceChildren();
  next = rows.length > 10 ? rows[9].id : null;
  $("#next").disabled = !next;
  $("#prev").disabled = stack.length === 1;
  for (const r of rows.slice(0, all ? 10 : 5)) {
    const tr = body.insertRow();
    const name = tr.insertCell();
    name.className = "service";
    name.innerHTML = "<i>" + icon("box") + "</i>";
    name.append(r.service);
    const version = tr.insertCell().appendChild(document.createElement("code"));
    version.textContent = version.title = r.version;
    const tag = tr.insertCell().appendChild(document.createElement("span"));
    tag.className = "pill " + r.status;
    tag.textContent = {
      success: "Success",
      failed: "Failed",
      rolled_back: "Rolled back",
    }[r.status];
    tr.insertCell().textContent =
      r.duration_ms == null
        ? "—"
        : (r.duration_ms / 1000).toLocaleString() + " s";
    tr.insertCell().textContent = new Date(r.created_at).toLocaleString([], {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }
  $("#empty").hidden = rows.length > 0;
}
async function get(path) {
  const r = await fetch(path, { signal: AbortSignal.timeout(5000) });
  if (!r.ok) throw Error(r.status);
  return path === "/metrics" ? r.text() : r.json();
}
function badge(id, ok, good, bad) {
  $(id).className = "pill " + (ok ? "success" : "failed");
  $(id).textContent = ok ? good : bad;
}
async function refresh() {
  const id = ++requestId,
    all = location.hash === "#releases";
  $("#home").classList.toggle("active", !all);
  $("#history").classList.toggle("active", all);
  $("#summary").hidden = $("#view").hidden = all;
  $("#paging").hidden = !all;
  $("h1").textContent = all ? "Releases" : "Overview";
  document.title = "CloudDeploy · " + $("h1").textContent;
  $("#logtitle").textContent = all ? "Release history" : "Recent releases";
  const before = stack.at(-1);
  const results = await Promise.allSettled(
    [
      "/healthz",
      "/readyz",
      "/metrics",
      "/api/overview?minutes=" + $("#range").value,
      "/api/releases?limit=11" + (before ? "&before=" + before : ""),
    ].map(get),
  );
  if (id !== requestId) return;
  const [api, db, metrics, data, rows] = results.map((r) => r.value);
  badge("#api", api, "Healthy", "Offline");
  badge("#db", db, "Connected", "Unavailable");
  badge("#metrics", metrics, "Healthy", "Unavailable");
  const ok = results.every((r) => r.status === "fulfilled");
  badge("#live", ok, "Operational", "Degraded");
  $("#error").hidden = ok;
  $("#error").textContent =
    "Some checks failed. Displayed values may be stale. Retrying automatically.";
  if (rows) table(rows, all);
  if (data) {
    series = data.series;
    $("#environment").textContent = data.environment;
    $("#version").textContent = $("#version").title = data.version;
    cards();
    plot();
  }
  if (ok)
    $("#updated").textContent = "Updated " + new Date().toLocaleTimeString();
}
$("#refresh").onclick = $("#range").onchange = refresh;
$("#next").onclick = () => {
  if (next) stack.push(next);
  refresh();
};
$("#prev").onclick = () => {
  if (stack.length > 1) stack.pop();
  refresh();
};
window.onhashchange = () => {
  stack = [null];
  refresh();
};
const modal = $("dialog"),
  form = $("form");
$("#add").onclick = () => modal.showModal();
$("#close").onclick = () => modal.close();
modal.onclose = () => {
  form.reset();
  $("#formerror").textContent = "";
};
form.onsubmit = async (e) => {
  e.preventDefault();
  const { service, version, status, duration, token } = Object.fromEntries(
    new FormData(form),
  );
  const btn = $("form .primary");
  btn.disabled = true;
  try {
    const res = await fetch("/api/releases", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + token,
      },
      body: JSON.stringify({
        service,
        version,
        status,
        duration_ms: duration ? Math.round(Number(duration) * 1000) : null,
      }),
      signal: AbortSignal.timeout(8000),
    });
    if (!res.ok)
      throw Error(
        res.status === 401
          ? "Invalid release token."
          : res.status === 422
            ? "Check the service name and version tag."
            : "Could not record the release.",
      );
    modal.close();
    stack = [null];
    refresh();
  } catch (err) {
    $("#formerror").textContent = err.message;
  } finally {
    btn.disabled = false;
  }
};
refresh();
setInterval(() => {
  if (!document.hidden) refresh();
}, 10000);
