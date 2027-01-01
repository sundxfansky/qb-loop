"use strict";
const $ = (id) => document.getElementById(id);
const put = (id, value) => ($(id).textContent = value);
let state,
  pending,
  working = false,
  lastKey,
  generation = 0;
const size = (n, unit = "GiB") => {
  if (n == null) return "—";
  const base = unit === "GB" ? 1000 : 1024,
    labels =
      unit === "GB"
        ? ["B", "kB", "MB", "GB", "TB"]
        : ["B", "KiB", "MiB", "GiB", "TiB"];
  let i = 0;
  while (n >= base && i < 4) {
    i++;
    n /= base;
  }
  return Number(n.toFixed(2)) + " " + labels[i];
};
function login() {
  document.querySelectorAll("dialog[open]").forEach((d) => d.close());
  $("panel").hidden = true;
  $("login").hidden = false;
  state = null;
  lastKey = null;
  $("admin").focus();
}
async function api(path, body) {
  const r = await fetch(
    "/api/" + path,
    body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-QB-Loop": "1" },
          body: JSON.stringify(body),
        }
      : {},
  );
  const data = await r.json();
  if (r.status === 401 && path !== "login") {
    login();
    return null;
  }
  if (!r.ok) throw Error(data.error || "请求未完成，请稍后重试。");
  return data;
}
function alertBox(text) {
  $("alert").hidden = !text;
  put("alert", text);
}
function preview() {
  const t = state.torrents.find((t) => t.hash === $("torrent").value);
  const unit = $("unit").value,
    amount = Number($("amount").value);
  const limit = amount * (unit === "GB" ? 1e9 : 2 ** 30);
  const done = t?.completed ?? 0;
  const pc = limit ? Math.min(100, (done * 100) / limit) : 0;
  put("percent", t ? Number(pc.toFixed(1)) + "%" : "—");
  $("arc").setAttribute("stroke-dasharray", pc + " 100");
  put("remaining", t ? size(Math.max(0, limit - done), unit) : "—");
  put("completed", size(t?.completed, unit));
  put("threshold", amount + " " + unit);
  put("rounds", t && state.target?.hash === t.hash ? state.rounds : 0);
  put("speed", t && state.connected ? size(t.dlspeed) + "/s" : "—");
  put("name", t?.name || (state.enabled ? state.target.name : "尚未选择任务"));
  put(
    "path",
    t?.content_path ||
      (state.enabled
        ? state.target.content_path
        : "在循环规则中选择一个未完成的下载"),
  );
  const statuses = {
    downloading: "下载中",
    stalledDL: "等待连接",
    forcedDL: "强制下载",
    queuedDL: "排队中",
    stoppedDL: "已停止",
    pausedDL: "已暂停",
    checkingDL: "校验中",
    moving: "移动中",
  };
  put(
    "state",
    t ? (statuses[t.state] || t.state) + " · " + size(t.total_size) : "",
  );
  $("enable").disabled =
    !t ||
    !state.connected ||
    state.pending ||
    !(limit > 0 && limit < t.total_size) ||
    t.size !== t.total_size;
  put(
    "hint",
    state.enabled
      ? "每 5 秒检查一次。关闭循环后，qB 中的下载会继续。"
      : t && t.size !== t.total_size
        ? "请先在 qB 中选中这个任务的全部文件。"
        : t && limit >= t.total_size
          ? "阈值必须小于种子总大小。"
          : t && done >= limit
            ? "当前已达到阈值。开启后，活动任务将立即删除数据并重下。"
            : "每 5 秒检查一次。达到阈值后，删除目标数据并重新下载。",
  );
}
function render(s) {
  if (!s) return;
  const first = !state;
  state = s;
  $("login").hidden = true;
  $("panel").hidden = false;
  put("connection", s.connected ? "qB " + s.version + " 已连接" : "qB 未连接");
  $("connection").classList.toggle("on", s.connected);
  put(
    "mode",
    s.phase ||
      (s.enabled ? (s.connected ? "循环已开启" : "等待重连") : "循环已关闭"),
  );
  $("mode").classList.toggle("on", s.enabled && s.connected);
  alertBox(
    s.pending && !s.busy
      ? "重置未完成。请检查 qB，必要时用数据卷里的 .torrent 恢复任务，再确认已人工检查。"
      : s.error,
  );
  const locked = s.enabled || s.busy || s.pending;
  for (const id of ["open", "torrent", "amount", "unit"])
    $(id).disabled = locked;
  $("disable").hidden = !s.enabled;
  $("disable").disabled = s.busy;
  $("enable").hidden = s.enabled || s.pending;
  $("recover").hidden = !s.pending || s.busy;
  const list = s.torrents.filter(
    (t) => (t.progress < 1 && t.total_size > 0) || t.hash === s.target?.hash,
  );
  const key = JSON.stringify(list.map((t) => [t.hash, t.name, t.total_size]));
  const current = $("torrent").value;
  if (key !== lastKey) {
    $("torrent").replaceChildren(
      new Option(list.length ? "选择下载任务" : "没有可选任务", ""),
      ...list.map(
        (t) => new Option(t.name + " · " + size(t.total_size), t.hash),
      ),
    );
    lastKey = key;
    $("torrent").value = current;
  }
  if ((first || s.enabled || s.pending || !current) && s.target) {
    $("torrent").value = s.target.hash;
    $("amount").value = s.target.amount;
    $("unit").value = s.target.unit;
  }
  preview();
  put(
    "stamp",
    s.sampled
      ? "上次同步 " + new Date(s.sampled * 1000).toLocaleTimeString("zh-CN")
      : "等待首次同步",
  );
  $("events").replaceChildren(
    ...s.events.map((e) => {
      const row = document.createElement("div"),
        stamp = document.createElement("time");
      row.className = "entry " + e.level;
      stamp.title = new Date(e.time).toLocaleString();
      stamp.textContent = new Date(e.time).toLocaleTimeString("zh-CN");
      row.append(stamp, document.createTextNode(e.text));
      return row;
    }),
  );
  if (!s.events.length) put("events", "暂无记录");
}
async function post(action, body, form) {
  if (working) return;
  working = true;
  generation++;
  const err = form?.querySelector(".err"),
    button = form?.querySelector("button:last-child");
  if (err) err.textContent = "";
  if (button) button.disabled = true;
  try {
    const data = await api(action, body);
    if (!data) return;
    if (action === "logout") {
      login();
      return;
    }
    form?.closest("dialog")?.close();
    $("admin").value = "";
    $("pass").value = "";
    render(data);
    if (action === "login" && !data.connected && !data.enabled && !data.pending)
      $("open").click();
  } catch (e) {
    if (err) err.textContent = e.message;
    else alertBox(e.message);
  } finally {
    working = false;
    if (button) button.disabled = false;
  }
}
$("auth").onsubmit = (e) => {
  e.preventDefault();
  post("login", { password: $("admin").value }, e.currentTarget);
};
$("logout").onclick = () => post("logout", {});
$("disable").onclick = () => post("disable", {});
$("open").onclick = () => {
  $("url").value = state.url;
  $("user").value = state.username;
  $("pass").value = "";
  $("pass").placeholder = state.has_password
    ? "地址和用户名不变时留空沿用原密码"
    : "WebUI 密码";
  $("configure").querySelector(".err").textContent = "";
  $("settings").showModal();
};
$("configure").onsubmit = (e) => {
  e.preventDefault();
  post(
    "connect",
    {
      url: $("url").value,
      username: $("user").value,
      password: $("pass").value,
    },
    e.currentTarget,
  );
};
for (const id of ["torrent", "unit", "amount"]) $(id).oninput = preview;
function confirmTarget(recovery) {
  const t = recovery
    ? state.target
    : state.torrents.find((t) => t.hash === $("torrent").value);
  if (!t) return;
  const unit = $("unit").value,
    amount = Number($("amount").value);
  pending = {
    action: recovery ? "recover" : "enable",
    data: {
      hash: t.hash,
      amount,
      unit,
      content_path: t.content_path,
      total_size: t.total_size,
    },
  };
  put("confirmTitle", recovery ? "确认人工检查" : "确认循环删除数据");
  put(
    "warning",
    recovery
      ? "确认你已检查并处理未完成的重置。确认后循环仍然关闭。"
      : "每达到 " +
          amount +
          " " +
          unit +
          " 将删除此任务及其数据，再从头下载。已达阈值的活动任务会立即触发。请确保路径独立，重新添加会重置部分任务设置。",
  );
  put(
    "target",
    [t.name, size(t.total_size), t.content_path, t.hash].join("\n"),
  );
  put("suffix", t.hash.slice(-6));
  put("apply", recovery ? "已检查，解除锁定" : "确认并开启循环");
  $("code").value = "";
  $("confirm").querySelector(".err").textContent = "";
  $("confirmation").showModal();
}
$("rule").onsubmit = (e) => {
  e.preventDefault();
  confirmTarget(false);
};
$("recover").onclick = () => confirmTarget(true);
$("confirm").onsubmit = (e) => {
  e.preventDefault();
  post(
    pending.action,
    { ...pending.data, confirm: $("code").value.trim().toLowerCase() },
    e.currentTarget,
  );
};
document
  .querySelectorAll(".close")
  .forEach((b) => (b.onclick = () => b.closest("dialog").close()));
async function sync() {
  const token = generation;
  if (!working && $("login").hidden) {
    try {
      const data = await api("state");
      if (token === generation) render(data);
    } catch {
      alertBox("控制台暂时不可用，正在重试。");
    }
  }
  setTimeout(sync, 4000);
}
sync();
