"use strict";

const $ = id => document.getElementById(id);

// 외부 공지와 guest 이름은 신뢰할 수 없는 문자열이므로 HTML로 해석하지 않고 텍스트로만 삽입
function el(tag, props, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter(c => c != null));
  return node;
}

const percent = x => `${(100 * x).toFixed(1)}%`;
const ratio = (used, total) => total ? used / total : 0;

function bytes(n) {
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let i = 0;
  n = n || 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  return `${n.toFixed(i && n < 100 ? 1 : 0)}\u00a0${units[i]}`;
}

function duration(seconds) {
  const d = Math.floor(seconds / 86400), h = Math.floor(seconds % 86400 / 3600), m = Math.floor(seconds % 3600 / 60);
  return d ? `${d}일 ${h}시간` : h ? `${h}시간 ${m}분` : `${m}분`;
}

function when(t) {
  if (!t) return "없음";
  const date = new Date(t * 1000);
  return date.toLocaleString("ko-KR", {
    year: date.getFullYear() === new Date().getFullYear() ? undefined : "numeric",
    month: "long", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  });
}

// 값, 설명, 사용률 막대. 90% 이상은 색과 함께 글자로 표시
function gauge(value, detail, level) {
  const high = level >= 0.9;
  const nodes = [el("strong", { className: high ? "critical" : "" }, value), " ", el("span", { className: "label" }, detail)];
  if (high) nodes.push(" ", el("span", { className: "flag" }, "높음"));
  if (level != null) {
    const bar = el("i");
    bar.style.width = `${Math.min(100, 100 * level)}%`;
    nodes.push(el("div", { className: high ? "bar high" : "bar" }, bar));
  }
  return nodes;
}

// 좁은 화면에서는 제목 줄 대신 각 칸의 data-label을 표시하고 값이 없는 칸은 숨김
function fill(id, rows, empty) {
  const heads = [...$(id).closest("table").querySelectorAll("th")].map(th => th.textContent);
  for (const row of rows) [...row.cells].forEach((cell, i) => {
    cell.dataset.label = heads[i];
    cell.classList.toggle("none", cell.textContent === "-");
  });
  const next = rows.length ? rows : [el("tr", {}, el("td", { colSpan: heads.length }, empty))];
  const now = [...$(id).rows];
  if (now.length !== next.length) return $(id).replaceChildren(...next);
  // 내용이 바뀐 칸만 교체해 선택한 글자와 키보드 초점을 유지
  next.forEach((row, i) => {
    if (now[i].cells.length !== row.cells.length) return now[i].replaceWith(row);
    now[i].className = row.className;
    [...row.cells].forEach((cell, j) => {
      const old = now[i].cells[j];
      if (!old.isEqualNode(cell)) old.replaceWith(cell);
    });
  });
}

const cells = (...contents) => el("tr", {}, ...contents.map(c => el("td", {}, ...[c].flat())));
const dot = state => el("span", { className: `dot ${state}` });

// 패키지 이름과 버전이 하이픈에서 줄바꿈되지 않도록 공백 단위로 묶음
const words = text => text.split(" ").flatMap(w => [el("span", { className: "word" }, w), " "]);

function tile(id, value, detail, level) {
  const [, number, note] = $(id).children;
  number.textContent = value;
  number.className = level || "";
  note.textContent = detail;
}

// --- 탭 ---

// 선택한 탭은 주소의 # 뒤에 남아 새로고침해도 유지
function showTab() {
  const tabs = [...$("tabs").children];
  const current = tabs.find(tab => tab.hash === location.hash.split("/")[0]) || tabs[0];
  for (const tab of tabs) {
    tab.setAttribute("aria-current", tab === current);
    $(`panel-${tab.hash.slice(1)}`).hidden = tab !== current;
  }
  // 긴 목록을 내려 보다가 탭을 바꾸면 새 탭의 첫 줄부터 표시
  scrollTo(0, Math.min(scrollY, $("panels").offsetTop - $("tabs").offsetHeight));
}

addEventListener("hashchange", showTab);
showTab();

// 다른 탭을 보는 중에도 90% 이상인 값이 있음을 탭 이름 옆에 표시
function mark(name, nodes) {
  const count = nodes.reduce((sum, node) => sum + node.querySelectorAll(".flag").length, 0);
  $(`high-${name}`).textContent = count ? `높음 ${count}` : "";
}

// --- 시스템과 VM/CT ---

function usage({ used, total }) {
  if (total == null) return gauge("확인 필요", "", null);
  return total ? gauge(percent(used / total), `${bytes(used)} / ${bytes(total)}`, used / total) : gauge("없음", "", null);
}

const STATES = { running: "실행 중", stopped: "정지", paused: "일시 정지", suspended: "절전" };

function guestRow(g) {
  const on = g.status === "running";
  const state = g.template ? "템플릿" : STATES[g.status] || "알 수 없음";
  const level = (value, text) => on ? el("td", { className: "gauge" }, ...gauge(percent(value), text, value)) : el("td", {}, "-");
  return el("tr", { className: on ? "" : "off" },
    el("td", {}, dot(on ? "running" : STATES[g.status] ? "" : "unknown"), state),
    el("td", {}, String(g.vmid)),
    el("td", {}, g.name || "이름 없음"),
    el("td", {}, g.type === "qemu" ? "VM" : "CT"),
    level(g.cpu, `${g.maxcpu}코어`),
    level(ratio(g.mem, g.maxmem), `${bytes(g.mem)} / ${bytes(g.maxmem)}`),
    // PVE는 VM 내부의 디스크 사용량을 제공하지 않으므로 VM은 할당 크기만 표시
    g.type === "lxc" && on ? level(ratio(g.disk, g.maxdisk), `${bytes(g.disk)} / ${bytes(g.maxdisk)}`)
      : el("td", {}, g.maxdisk == null ? "-" : `${bytes(g.maxdisk)} 할당`),
    el("td", {}, on ? duration(g.uptime) : "-"));
}

// 업데이트한 QEMU는 VM을 다시 시작해야 적용되므로 해당 VM 아래에 안내
const guestRows = g => [guestRow(g), g.restart
  ? el("tr", { className: "notice" }, el("td", { colSpan: 8 }, "업데이트 후 VM 재시작 또는 host 재부팅 필요")) : null].filter(Boolean);

let latest;

// host별 하위 탭. 선택한 host는 주소의 #vm-ct/ 뒤에 남고, host가 하나면 탭을 숨김
function showGuests() {
  if (!latest) return;
  const { node, guests } = latest;
  const names = [...new Set([node.name, ...guests.map(g => g.node)])].sort();
  const wanted = location.hash.split("/")[1];
  const current = names.includes(wanted) ? wanted : node.name;
  const tabs = $("nodes");
  tabs.hidden = names.length < 2;
  if (names.join() !== [...tabs.children].map(a => a.textContent).join())
    tabs.replaceChildren(...names.map(name => el("a", { href: `#vm-ct/${name}` }, name)));
  for (const a of tabs.children) a.setAttribute("aria-current", a.textContent === current);
  const rows = guests.map(guestRows);
  fill("guests", rows.filter((_, i) => guests[i].node === current).flat(), "표시할 항목 없음");
  mark("vm-ct", rows.flat());
}

addEventListener("hashchange", showGuests);

function showLive({ node, guests }) {
  latest = { node, guests };
  document.title = `${node.name} 현황`;
  const about = [`PVE ${node.version}`, `커널 ${node.kernel}`, node.model, `가동 ${duration(node.uptime)}`];
  // 내용이 같으면 그대로 두어 선택한 글자를 유지
  if ($("name").textContent + $("about").textContent !== node.name + about.join("")) {
    $("name").textContent = node.name;
    $("about").replaceChildren(...about.map(text => el("span", {}, text)));
  }
  $("now-cpu").replaceChildren(...gauge(percent(node.cpu), `${node.cpus}스레드`, node.cpu));
  $("now-memory").replaceChildren(...usage(node.memory));
  $("now-load").replaceChildren(...gauge(node.load[0].toFixed(2), `5분 ${node.load[1].toFixed(2)} · 15분 ${node.load[2].toFixed(2)}`, null));
  $("now-rootfs").replaceChildren(...usage(node.rootfs));
  $("now-swap").replaceChildren(...usage(node.swap));
  $("now-wait").replaceChildren(...gauge(percent(node.wait), "CPU 시간 비율", null));
  showGuests();
  const real = guests.filter(g => !g.template);
  tile("tile-guests", `${real.filter(g => g.status === "running").length} / ${real.length}`, "실행 중 / 전체");
  mark("system", [$("panel-system")]);
}

// --- 24시간 그래프 ---

const W = 1000, H = 100;
const peak = (...values) => rows => 1.1 * Math.max(...rows.flatMap(r => values.map(value => value(r) ?? 0)));
const TRACES = [
  { id: "cpu", title: "CPU", format: percent, top: () => 1, series: [{ value: r => r.cpu }] },
  { id: "memory", title: "메모리", format: bytes, top: rows => Math.max(...rows.map(r => r.memtotal || 0)), series: [{ value: r => r.memused }] },
  { id: "load", title: "부하 평균", format: v => v.toFixed(2), top: peak(r => r.loadavg), series: [{ value: r => r.loadavg }] },
  { id: "network", title: "네트워크", format: v => `${bytes(v)}/s`, top: peak(r => r.netin, r => r.netout),
    series: [{ name: "수신", value: r => r.netin }, { name: "송신", value: r => r.netout }] },
];

function svg(tag, attrs) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  return node;
}

// 계열이 둘이면 가운데 기준선에서 첫 계열은 위로, 둘째 계열은 아래로 그림
function trace({ id, title, format, top, series }, rows, x, ticks) {
  const max = top(rows) || 1;
  const base = H / series.length;
  const plot = svg("svg", { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", role: "img" });
  for (const y of [0, base, H]) plot.append(svg("line", { x1: 0, x2: W, y1: y, y2: y }));
  for (const i of ticks) plot.append(svg("line", { x1: x(i), x2: x(i), y1: 0, y2: H }));
  series.forEach((s, n) => {
    // 기록이 없는 구간은 잇지 않고 비움
    const runs = [];
    let open = false;
    rows.forEach((r, i) => {
      const v = s.value(r);
      if (v != null && !open) runs.push([]);
      open = v != null;
      if (open) runs.at(-1).push([x(i).toFixed(1), (base + (n ? 1 : -1) * base * Math.min(1, v / max)).toFixed(1)]);
    });
    plot.append(
      svg("path", { class: "area", d: runs.map(run => `M${run[0][0]},${base}L${run.join("L")}V${base}Z`).join("") }),
      svg("path", { class: "curve", d: runs.map(run => `M${run.join("L")}`).join("") }));
  });
  const cursor = svg("line", { y1: 0, y2: H, class: "cursor", visibility: "hidden" });
  plot.append(cursor);
  const limit = () => el("span", {}, format(max).replace(/\.0(?=\D)/, ""));
  $(`trace-${id}`).replaceChildren(el("div", { className: "scale" }, limit(), series.length > 1 ? limit() : null), plot);

  const read = i => series.map(s => {
    const v = s.value(rows[i]);
    return el("span", {}, `${s.name ? `${s.name} ` : ""}${v == null ? "-" : format(v)}`);
  });
  return {
    plot,
    describe: i => plot.setAttribute("aria-label", `${title} 24시간 추이. 최근 값 ${read(i).map(node => node.textContent).join(", ")}`),
    show(i, active) {
      cursor.setAttribute("x1", x(i));
      cursor.setAttribute("x2", x(i));
      cursor.setAttribute("visibility", active ? "visible" : "hidden");
      $(`read-${id}`).replaceChildren(...read(i));
    },
  };
}

function showHistory(rows) {
  if (!rows.length) { $("at").textContent = "기록 없음"; return; }
  const x = i => rows.length > 1 ? i * W / (rows.length - 1) : 0;
  const dates = rows.map(r => new Date(r.time * 1000));
  const ticks = dates.flatMap((date, i) => i && date.getHours() % 6 === 0 && date.getHours() !== dates[i - 1].getHours() ? [i] : []);
  const traces = TRACES.map(t => trace(t, rows, x, ticks));

  // 네 그래프에서 같은 시각의 값을 함께 표시
  function show(i, active) {
    for (const t of traces) t.show(i, active);
    $("at").textContent = `${when(rows[i].time)} 기록`;
  }
  let last = rows.length - 1;
  while (last > 0 && rows[last].cpu == null) last--;
  show(last, false);
  for (const { plot, describe } of traces) {
    describe(last);
    plot.addEventListener("pointermove", e => {
      const box = plot.getBoundingClientRect();
      show(Math.max(0, Math.min(rows.length - 1, Math.round((e.clientX - box.left) / box.width * (rows.length - 1)))), true);
    });
    plot.addEventListener("pointerleave", () => show(last, false));
  }

  // 양쪽 끝의 글자는 그래프 밖으로 넘치므로 생략
  $("axis").replaceChildren(...ticks.filter(i => x(i) > 0.06 * W && x(i) < 0.94 * W).map(i => {
    const hour = dates[i].getHours();
    const label = el("span", {}, hour ? `${hour}시` : dates[i].toLocaleDateString("ko-KR", { month: "long", day: "numeric" }));
    label.style.left = `${100 * x(i) / W}%`;
    return label;
  }));
}

// --- 보안 ---

const FINDING = { patch: "패치 있음", check: "직접 확인", none: "패치 없음" };

// 확인하지 못한 상태를 "취약점 없음"으로 읽지 않도록 모든 출처에 확인 시각 또는 실패를 표시
function source(name, { checked, failed }) {
  const text = failed ? `확인 실패 (마지막 성공 ${when(checked)})` : checked ? `${when(checked)} 확인` : "확인 중";
  return el("span", { className: failed ? "warning" : "" }, `${name}: ${text}`);
}

let vulnerabilities = [], unknown = true, shown;

function vulnerabilityRow(v) {
  return cells(
    [dot(v.state), FINDING[v.state]],
    v.source,
    [el("a", { href: v.url, target: "_blank", rel: "noreferrer" }, v.id), v.date && el("div", { className: "label" }, v.date)],
    words(v.installed),
    v.patch ? words(v.patch) : v.state === "patch" ? ["배포됨. ", el("span", { className: "word" }, "apt update 후 확인")] : "-",
    v.dependency ? "의존성" : "-",
    v.text);
}

function showVulnerabilities() {
  const filters = [...$("filters").querySelectorAll("[name]")].filter(f => f.value.trim());
  const rows = vulnerabilities.filter(v => filters.every(f => f.name === "text"
    ? `${v.id} ${v.installed} ${v.text}`.toLowerCase().includes(f.value.trim().toLowerCase())
    : String(v[f.name]) === f.value));
  $("count").textContent = unknown && !vulnerabilities.length ? "확인 필요"
    : filters.length ? `${rows.length}건 표시 / 전체 ${vulnerabilities.length}건` : `${rows.length}건`;
  fill("vulnerabilities", rows.map(vulnerabilityRow), unknown ? "표시할 항목 없음. 확인하지 못한 출처가 있음" : "표시할 항목 없음");
}

function showSecurity({ updates, sources, vulnerabilities: found }) {
  vulnerabilities = found;
  unknown = Object.values(sources).some(s => s.failed || !s.checked);
  // 내용이 같으면 다시 그리지 않아 링크의 키보드 초점과 선택한 글자를 유지
  const next = JSON.stringify([found, unknown]);
  if (next !== shown) showVulnerabilities();
  shown = next;

  const fixable = found.filter(v => v.state === "patch"), proxmox = fixable.filter(v => v.source === "Proxmox");
  const check = found.filter(v => v.state === "check").length;
  tile("tile-patch", fixable.length ? `${fixable.length}건` : unknown || check ? "확인 필요" : "없음",
    (unknown ? "일부 출처를 확인하지 못함" : `Proxmox ${proxmox.length} · Debian ${fixable.length - proxmox.length}`)
      + (check ? ` · 직접 확인 ${check}` : ""),
    fixable.length ? "critical" : unknown || check ? "warning" : "");
  const old = Date.now() / 1000 - updates.checked > 7 * 86400;
  tile("tile-updates", updates.failed ? "확인 실패" : `${updates.items.length}건`,
    `패키지 목록 변경 ${when(updates.checked)}${old ? " (7일 이상 지남)" : ""}`,
    updates.failed || old ? "warning" : "");

  $("sources").replaceChildren(source("Proxmox 공지", sources.proxmox), source("Debian security tracker", sources.debian));
  $("command").hidden = !fixable.length && !updates.items.length;
  $("updates-title").textContent = `대기 중인 업데이트 ${updates.failed ? "(확인 실패)" : `${updates.items.length}건`}`;
  fill("updates", updates.items.map(u => cells(words(u.package), u.old ? words(u.old) : "신규", words(u.new), u.origin || "-", u.title || "-")),
    updates.failed ? "업데이트 목록 확인 실패" : "표시할 항목 없음");
}

$("filters").addEventListener("input", showVulnerabilities);

// --- 주기적 갱신 ---

// 단위는 초. every는 조회 간격, limit은 응답을 기다리는 시간
const JOBS = [
  { name: "live", show: showLive, every: 3, limit: 10 },
  { name: "history", show: showHistory, every: 60, limit: 60 },
  { name: "security", show: showSecurity, every: 60, limit: 60 },
];
// 실패가 이어질 때 서버 기록에 같은 오류가 빠르게 쌓이지 않도록 간격을 늘림
const RETRY = 10;

async function poll(job) {
  const { name, show, every, limit } = job;
  const turn = job.turn = Symbol();
  let wait = every;
  try {
    const res = await fetch(`/api/${name}`, { signal: AbortSignal.timeout(limit * 1000) });
    if (!res.ok) throw new Error(`/api/${name}: HTTP ${res.status}`);
    const data = await res.json();
    // 탭이 다시 보여 새로 조회했으면 먼저 보낸 요청의 결과는 버림
    if (job.turn !== turn) return;
    show(data);
    $(`stale-${name}`).hidden = true;
    if (name === "live") $("updated").textContent = `${new Date().toTimeString().slice(0, 8)} 갱신`;
  } catch (error) {
    if (job.turn !== turn) return;
    console.error(error);
    $(`stale-${name}`).hidden = false;
    wait = RETRY;
  }
  if (!document.hidden) job.timer = setTimeout(poll, wait * 1000, job);
}

// 탭이 가려지면 조회를 멈추고 다시 보이면 바로 갱신
function resume() {
  for (const job of JOBS) {
    clearTimeout(job.timer);
    if (!document.hidden) poll(job);
  }
}

document.addEventListener("visibilitychange", resume);
resume();
