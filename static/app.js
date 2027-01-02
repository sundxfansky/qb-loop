"use strict";
const $ = (id) => document.getElementById(id);
const put = (id, text) => {
  if ($(id).textContent !== String(text)) $(id).textContent = text;
};
const ring = document.querySelector(".ring");
const states = {
  downloading: "下载中",
  stalledDL: "等待连接",
  forcedDL: "强制下载",
  queuedDL: "排队中",
  stoppedDL: "已停止",
  pausedDL: "已暂停",
  checkingDL: "校验中",
  moving: "移动中",
  checkingResumeData: "检查恢复数据",
  metaDL: "获取元数据",
  forcedMetaDL: "强制获取元数据",
  allocating: "分配空间",
  error: "下载错误",
  missingFiles: "文件缺失",
  uploading: "做种中",
  stalledUP: "等待上传",
  pausedUP: "已暂停做种",
  stoppedUP: "已停止做种",
  checkingUP: "校验中",
  queuedUP: "排队做种",
  forcedUP: "强制做种",
};
const active = new Set(["downloading", "stalledDL", "forcedDL", "queuedDL"]);
let state,
  pending,
  working = false,
  generation = 0,
  timer,
  controller;
let lastKey,
  logKey,
  networkError = "",
  noticeTimer;
const size = (n, unit = "GiB") => {
  if (!Number.isFinite(n) || n < 0) return "—";
  const base = unit === "GB" ? 1000 : 1024;
  const labels =
    base === 1000
      ? ["B", "kB", "MB", "GB", "TB", "PB"]
      : ["B", "KiB", "MiB", "GiB", "TiB", "PiB"];
  let i = 0;
  while (n >= base && i < labels.length - 1) {
    i++;
    n /= base;
  }
  return Number(n.toFixed(2)) + " " + labels[i];
};
const locked = () => state.enabled || state.pending || state.busy;
const selected = () =>
  state.torrents.find((t) => t.hash === $("torrent").value);
function notice(text) {
  clearTimeout(noticeTimer);
  $("notice").hidden = !text;
  put("notice", text);
  if (text) noticeTimer = setTimeout(() => ($("notice").hidden = true), 5000);
}
function login(message = "", setup = false) {
  document.querySelectorAll("dialog[open]").forEach((d) => d.close());
  document.querySelectorAll("form").forEach((f) => f.reset());
  $("torrent").replaceChildren();
  $("events").replaceChildren();
  $("auth").querySelector(".err").textContent = message;
  put("authTitle", setup ? "设置管理密码" : "登录控制台");
  put(
    "authIntro",
    setup
      ? "首次使用，请设置至少 12 个字符的控制台密码。请妥善保存。"
      : "输入控制台管理密码。",
  );
  put("signIn", setup ? "设置密码并登录" : "登录");
  $("admin").autocomplete = setup ? "new-password" : "current-password";
  $("admin").minLength = setup ? 12 : 0;
  $("repeatLabel").hidden = !setup;
  $("repeat").required = setup;
  $("panel").hidden = $("boot").hidden = true;
  $("login").hidden = false;
  state = dashboard = pending = lastKey = logKey = null;
  $("downloader").replaceChildren();
  delete $("downloader").dataset.key;
  $("jobList").replaceChildren();
  addingDevice = false;
  networkError = "";
  notice("");
  $("admin").focus();
}
async function api(path, body, signal) {
  const response = await fetch("/api/" + path, {
    signal,
    cache: "no-store",
    ...(path === "backup"
      ? {
          method: "POST",
          headers: {
            "Content-Type": "application/x-bittorrent",
            "X-QB-Loop": "1",
            "X-Torrent-Hash": body.hash,
            "X-Downloader": body.downloader,
          },
          body: body.file,
        }
      : body
        ? {
            method: "POST",
            headers: { "Content-Type": "application/json", "X-QB-Loop": "1" },
            body: JSON.stringify(body),
          }
        : {}),
  });
  if (response.status === 401 && path !== "login") {
    if (path === "state") {
      const auth = await response.json().catch(() => null);
      if (auth?.setup_required === true) return { setup_required: true };
    }
    return null;
  }
  if (path === "setup" && response.status === 409) return null;
  let data;
  try {
    data = await response.json();
  } catch {
    throw Error(
      "控制台返回异常（HTTP " + response.status + "），请检查反向代理。",
    );
  }
  if (!response.ok) {
    const error = Error(
      data.error || "请求失败（HTTP " + response.status + "）。",
    );
    error.loginRequired = data.login_required;
    throw error;
  }
  if (
    path !== "logout" &&
    (!Array.isArray(data?.downloaders) || !data.downloaders.length)
  )
    throw Error("控制台未返回有效状态。");
  return data;
}
function errorText(e) {
  if (e.name === "AbortError") return "请求超时，请检查控制台连接。";
  if (e instanceof TypeError) return "网络连接失败，请检查网络或反向代理。";
  return e.message;
}
function rule() {
  const rounds = $("maxRounds");
  const maximum = rounds.value === "" ? 0 : rounds.valueAsNumber;
  const unit = $("unit").value,
    amount = $("amount").valueAsNumber;
  const valid =
    Number.isInteger(amount) &&
    amount >= 1 &&
    amount <= 1000000 &&
    $("amount").validity.valid;
  return {
    unit,
    amount,
    maximum:
      rounds.validity.valid && Number.isInteger(maximum) ? maximum : null,
    limit: valid ? amount * (unit === "GB" ? 1e9 : 2 ** 30) : null,
  };
}
function roundsFor(t, limit, maximum) {
  const target = state.target;
  return t &&
    target?.hash === t.hash &&
    target.limit === limit &&
    target.content_path === t.content_path &&
    (target.max_rounds ?? 0) === maximum
    ? state.rounds
    : 0;
}
function invalid(t, { limit, maximum }) {
  if (networkError) return "状态同步失败，恢复连接后才能开启。";
  if (!state.connected) return "请先在「连接设置」中连接 qBittorrent。";
  if (!limit) return "重置阈值必须是 1 到 1,000,000 之间的整数。";
  if (maximum === null) return "最大轮次必须是 0 到 1,000,000 之间的整数。";
  if (!t)
    return $("filter").value
      ? "请从匹配结果中选择任务。"
      : "请选择未完成的下载任务，等待元数据加载后即可设置循环。";
  if (t.progress >= 1 || t.completed >= t.total_size)
    return "该任务已完成，请选择未完成的下载。";
  if (t.size !== t.total_size) return "请在 qB 中勾选这个任务的全部文件。";
  if (!t.content_path || !t.save_path || t.save_path === t.content_path)
    return "请在 qB 中给该任务设置独立的文件或目录。";
  if (
    ["error", "missingFiles", "metaDL", "forcedMetaDL", "unknown"].includes(
      t.state,
    )
  )
    return "任务暂不可用，请检查 qB 中的任务状态。";
  if (limit >= t.total_size)
    return (
      "阈值必须小于种子总大小（" + size(t.total_size, $("unit").value) + "）。"
    );
  return "";
}
function preview() {
  if (!state) return;
  const t = selected(),
    fallback = locked() ? state.target : null,
    info = t || fallback;
  const settings = rule();
  const { unit, amount, limit, maximum } = settings;
  const live = state.connected && !networkError;
  const done =
    live &&
    !state.pending &&
    !state.busy &&
    Number.isFinite(t?.completed) &&
    t.completed >= 0
      ? t.completed
      : null;
  const pc =
    done != null && limit
      ? Math.min(100, Math.floor((done * 1000) / limit) / 10)
      : null;
  put("progressTitle", state.enabled ? "本轮进度" : "进度预览");
  put("percent", pc == null ? "—" : pc + "%");
  if (pc == null) ring.removeAttribute("aria-valuenow");
  else ring.setAttribute("aria-valuenow", pc);
  $("arc").setAttribute("stroke-dasharray", (pc || 0) + " 100");
  $("arc").classList.toggle("empty", !pc);
  put(
    "remaining",
    state.busy
      ? "正在重置"
      : state.pending
        ? "待人工检查"
        : !live
          ? "等待连接"
          : !info
            ? "等待选择"
            : !limit
              ? "检查阈值"
              : pc == null
                ? "等待同步"
                : done >= limit
                  ? "已达阈值"
                  : "还差 " + size(limit - done, unit),
  );
  put("completed", size(done, unit));
  put("threshold", limit ? amount + " " + unit : "—");
  const count = roundsFor(info, limit, maximum);
  const finished = maximum > 0 && count >= maximum;
  if (!locked() && !networkError)
    put("mode", finished ? "已达最大轮次" : "循环已关闭");
  put(
    "rounds",
    maximum === null ? "—" : maximum ? count + " / " + maximum : count,
  );
  $("maxRounds").setAttribute("aria-invalid", String(maximum === null));
  put(
    "speed",
    done != null && Number.isFinite(t.dlspeed) && t.dlspeed >= 0
      ? size(t.dlspeed) + "/s"
      : "—",
  );
  put("name", info?.name || "尚未选择任务");
  put(
    "path",
    info?.content_path ||
      (live ? "在循环规则中选择一个未完成的下载" : "连接成功后可选择下载任务"),
  );
  put(
    "state",
    info
      ? (!live
          ? "未同步"
          : state.busy
            ? "重置中"
            : state.pending
              ? "待检查"
              : !t
                ? "任务不在列表"
                : states[t.state] || "未知状态") +
          " · " +
          size(info.total_size, unit)
      : "",
  );
  const error = invalid(t, settings);
  $("enable").disabled = working || locked() || !!error;
  $("amount").setAttribute(
    "aria-invalid",
    String(!limit || !!(t && limit >= t.total_size)),
  );
  let hint = error;
  if (state.busy) hint = "重置正在执行，请等待当前操作结束。";
  else if (state.pending) hint = "请检查原任务和备份。确认后循环仍保持关闭。";
  else if (state.enabled) {
    hint = !live
      ? "暂时无法读取任务状态。关闭循环可阻止后续重置。"
      : t?.progress >= 1
        ? "任务已完成，不会触发重置。请关闭循环后更换任务。"
        : !active.has(t?.state)
          ? "任务未处于下载状态，恢复下载后才会检查阈值。"
          : maximum
            ? "每 5 秒检查一次。"
            : "每 5 秒检查一次。关闭循环后，qB 中的下载会继续。";
  } else if (!error) {
    hint = !active.has(t.state)
      ? "此任务未在下载。恢复下载后，已达到阈值的任务会立即重置。"
      : done >= limit
        ? "已达阈值。开启后会立即删除此任务的数据并重下。"
        : "每 5 秒检查一次。达到阈值后，删除目标数据并重新下载。";
  }
  if (
    !error &&
    !locked() &&
    state.can_export === false &&
    !state.backups?.includes(t.hash)
  )
    hint = "当前版本需要原始 .torrent 文件，点击下一步选择并校验。" + hint;
  if (maximum && !state.pending && !state.busy && !error) {
    hint =
      (finished
        ? "已达最大轮次，循环已关闭。再次开启将从 0 计数。"
        : "还可重置 " +
          (maximum - count) +
          " 次，之后自动关闭循环，qB 继续下载。") + hint;
  }
  put("hint", hint);
  $("hint").classList.toggle(
    "warn",
    !locked() && !!t && (!!error || done >= limit),
  );
}
function options(wanted) {
  const pinned = locked() && state.target;
  let list = state.torrents.filter((t) => t.progress < 1 && t.total_size > 0);
  if (!pinned) {
    const reserved = new Set(
      state.jobs
        .filter((j) => j.enabled || j.pending || j.busy)
        .map((j) => j.target.hash),
    );
    list = list.filter((t) => !reserved.has(t.hash));
  }
  if (pinned)
    list = [state.torrents.find((t) => t.hash === pinned.hash) || pinned];
  const filter = $("filter");
  filter.hidden = !!pinned || (!filter.value && list.length < 6);
  const text = filter.hidden ? "" : filter.value.trim().toLowerCase();
  if (text)
    list = list.filter((t) =>
      (t.name + " " + t.hash).toLowerCase().includes(text),
    );
  const label = list.length
    ? "选择下载任务"
    : text
      ? "没有匹配的任务"
      : state.connected
        ? "没有可添加的下载任务"
        : "请先连接 qB";
  const key = JSON.stringify([
    label,
    ...list.map((t) => [t.hash, t.name, t.total_size]),
  ]);
  const hash = list.some((t) => t.hash === wanted) ? wanted : "";
  if (key !== lastKey) {
    const names = new Set(),
      duplicates = new Set();
    for (const t of list) {
      if (names.has(t.name)) duplicates.add(t.name);
      names.add(t.name);
    }
    $("torrent").replaceChildren(
      new Option(label, ""),
      ...list.map(
        (t) =>
          new Option(
            (duplicates.has(t.name) ? t.hash.slice(-6) + " · " : "") +
              t.name +
              " · " +
              size(t.total_size),
            t.hash,
          ),
      ),
    );
    lastKey = key;
  }
  if ($("torrent").value !== hash || $("torrent").selectedIndex < 0)
    $("torrent").value = hash;
  $("torrent").title = list.find((t) => t.hash === hash)?.name || label;
  $("torrent").disabled = working || locked() || !list.length;
}
function renderLogs() {
  const key = JSON.stringify(state.events);
  if (key === logKey) return;
  logKey = key;
  const box = $("events"),
    offset = box.scrollTop,
    height = box.scrollHeight;
  box.replaceChildren(
    ...state.events.map((e) => {
      const row = document.createElement("div"),
        stamp = document.createElement("time"),
        msg = document.createElement("span");
      const when = new Date(e.time);
      row.className = "entry " + e.level;
      stamp.dateTime = e.time;
      stamp.title = when.toLocaleString();
      stamp.textContent = when.toLocaleString("zh-CN", {
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hour12: false,
      });
      msg.textContent = (e.hash ? "[" + e.hash.slice(-6) + "] " : "") + e.text;
      row.append(stamp, msg);
      return row;
    }),
  );
  if (!state.events.length) put("events", "暂无记录");
  if (offset > 0) box.scrollTop = offset + box.scrollHeight - height;
}

let dashboard,
  addingDevice = false;
const inUse = (d) => d.jobs.some((j) => j.enabled || j.busy || j.pending);
const deviceLocked = () => !addingDevice && inUse(state);
const jobCount = (d) => d.jobs.filter((j) => j.enabled).length;

// Keep selection private to each browser. No request changes another user's view.
function showDashboard(
  data,
  id = state?.id,
  hash = state?.jobId,
  reset = false,
) {
  dashboard = data;
  const d =
    data.downloaders.find((item) => item.id === id) || data.downloaders[0];
  if (id !== d.id || hash == null) hash = d.jobs[0]?.target.hash || "";
  const job = d.jobs.find((j) => j.target.hash === hash);
  const next = {
    ...d,
    enabled: false,
    pending: false,
    busy: false,
    phase: "",
    target: null,
    rounds: 0,
    ...job,
    jobId: job?.target.hash || "",
    error: d.error || job?.error || "",
  };
  render(next, reset);
}

function switchJob(hash) {
  if (working) return;
  notice("");
  showDashboard(dashboard, state.id, hash, true);
}

function renderFleet() {
  const select = $("downloader");
  const labels = dashboard.downloaders.map((d) => [
    d.id,
    d.name +
      " · " +
      (d.connected ? "在线" : "未连接") +
      " · " +
      jobCount(d) +
      " 个已开启" +
      (d.jobs.some((j) => j.pending && !j.busy) ? " · 待检查" : ""),
  ]);
  const key = JSON.stringify(labels);
  if (select.dataset.key !== key) {
    select.replaceChildren(...labels.map(([id, text]) => new Option(text, id)));
    select.dataset.key = key;
  }
  select.value = state.id;
  for (const id of ["downloader", "addDevice", "newJob", "forget"])
    $(id).disabled = working;
  $("newJob").hidden = !state.jobs.length;
  $("forget").hidden = !state.jobId || locked();
  $("emptyJobs").hidden = !!state.jobs.length;
  put("jobStats", jobCount(state) + " / " + state.jobs.length + " 已开启");
  const list = $("jobList");
  const rows = new Map(state.torrents.map((t) => [t.hash, t]));
  const names = new Set(),
    duplicates = new Set();
  for (const { target } of state.jobs) {
    if (names.has(target.name)) duplicates.add(target.name);
    names.add(target.name);
  }
  const saved = new Map([...list.children].map((b) => [b.dataset.hash, b]));
  for (const j of state.jobs) {
    const t = j.target,
      h = t.hash,
      row = rows.get(h);
    let b = saved.get(h);
    if (!b) {
      b = document.createElement("button");
      b.className = "job";
      b.dataset.hash = h;
      b.append(
        ...["strong", "span", "span", "span"].map((tag) =>
          document.createElement(tag),
        ),
      );
      b.onclick = () => switchJob(h);
      list.append(b);
    }
    saved.delete(h);
    b.setAttribute("aria-pressed", String(state.jobId === h));
    b.disabled = working;
    const [name, progress, rounds, status] = b.children;
    name.textContent =
      (duplicates.has(t.name) ? h.slice(-6) + " · " : "") + t.name;
    b.title = t.name + " · " + h.slice(-6) + " · " + t.content_path;
    progress.textContent =
      (state.connected && !networkError && !j.pending && !j.busy
        ? size(row?.completed, t.unit)
        : "—") +
      " / " +
      t.amount +
      " " +
      t.unit;
    rounds.textContent = j.rounds + " / " + (t.max_rounds || "不限") + " 轮";
    status.className =
      "jobStatus " +
      (j.busy
        ? "activeJob"
        : j.pending || j.error
          ? "problemJob"
          : j.enabled
            ? "activeJob"
            : "");
    status.textContent = j.busy
      ? "重置中"
      : j.pending
        ? "待检查"
        : j.error
          ? "异常"
          : j.enabled
            ? !state.connected || networkError
              ? "等待重连"
              : row?.progress >= 1
                ? "已完成"
                : active.has(row?.state)
                  ? "运行中"
                  : "等待下载"
            : t.max_rounds && j.rounds >= t.max_rounds
              ? "已达上限"
              : "已关闭";
  }
  saved.forEach((b) => b.remove());
}

$("downloader").onchange = () => {
  notice("");
  showDashboard(dashboard, $("downloader").value, null, true);
};
$("newJob").onclick = () => {
  switchJob("");
  $("torrent").focus();
  $("rule").scrollIntoView({ block: "nearest" });
};
$("forget").onclick = () => {
  if (
    !locked() &&
    state.target &&
    window.confirm(
      "移除「" +
        state.target.name +
        "」的循环规则和计数？qB 中的下载与种子备份会保留。",
    )
  )
    post("forget", { downloader: state.id, hash: state.target.hash });
};
$("remove").onclick = () => {
  if (
    !addingDevice &&
    !state.jobs.length &&
    window.confirm(
      "移除下载器「" + state.name + "」的连接信息？不会修改 qB 中的任务。",
    )
  )
    post("remove", { downloader: state.id }, $("configure"));
};

function render(s, reset = false) {
  const prev = state;
  const changed =
    reset ||
    !prev ||
    prev.id !== s.id ||
    prev.jobId !== s.jobId ||
    prev.url !== s.url ||
    prev.username !== s.username;
  const wasLocked = prev && locked();
  let wanted = $("torrent").value;
  state = s;
  renderFleet();
  $("boot").hidden = $("login").hidden = true;
  $("panel").hidden = false;
  if (changed || locked() || wasLocked) {
    $("filter").value = "";
    wanted = s.target?.hash || "";
    $("amount").value = s.target?.amount ?? 100;
    $("maxRounds").value = s.target?.max_rounds || "";
    $("unit").value = s.target?.unit || "GiB";
  }
  options(wanted);
  const online = !networkError && s.connected;
  put(
    "connection",
    networkError
      ? "同步中断"
      : s.connected
        ? "qB " + s.version + " 已连接"
        : "qB 未连接",
  );
  $("connection").classList.toggle("on", online);
  put(
    "mode",
    networkError
      ? "状态待同步"
      : s.phase ||
          (s.pending
            ? "待人工检查"
            : s.enabled
              ? online
                ? "循环已开启"
                : "等待重连"
              : "循环已关闭"),
  );
  $("mode").classList.toggle("on", online && s.enabled && !s.busy);
  const alert =
    networkError ||
    (s.pending && !s.busy
      ? "重置未完成。请检查 qB，必要时用数据卷中的 .torrent 恢复任务，再确认已人工检查。"
      : s.error);
  $("alert").hidden = !alert;
  put("alert", alert || "");
  for (const id of ["amount", "unit", "maxRounds", "filter"])
    $(id).disabled = working || locked();
  $("open").disabled = working;
  $("editPassword").disabled = working;
  $("logout").disabled = working;
  $("open").title = inUse(s) ? "关闭循环并处理未完成的重置后可修改连接" : "";
  $("disable").hidden = !s.enabled;
  $("disable").disabled = s.busy || working;
  $("enable").hidden = s.enabled || s.pending;
  $("recover").hidden = !s.pending || s.busy;
  $("recover").disabled = working || !!networkError;
  preview();
  if ($("confirmation").open && pending) {
    const { action, data } = pending,
      t = selected();
    const stale =
      changed ||
      (action === "recover"
        ? !s.pending || s.busy || data.hash !== s.target?.hash
        : locked() ||
          !!invalid(t, rule()) ||
          data.hash !== t?.hash ||
          data.content_path !== t?.content_path ||
          data.total_size !== t?.total_size);
    if (stale) {
      $("confirmation").close();
      pending = null;
      notice("任务或连接状态已变化，请重新核对后再确认。");
    }
  }
  if (
    $("settings").open &&
    (prev?.id !== s.id ||
      (!addingDevice && (inUse(prev) !== inUse(s) || prev.url !== s.url)))
  ) {
    $("settings").close();
    notice("连接或循环状态已变化，请重新检查设置。");
  }
  put(
    "stamp",
    s.sampled
      ? "上次同步 " + new Date(s.sampled * 1000).toLocaleTimeString("zh-CN")
      : "等待首次同步",
  );
  renderLogs();
}
function showFailure(text) {
  networkError = text + " 正在重试。";
  if (state) render(state);
  else {
    $("boot").hidden = false;
    put("bootMessage", networkError);
    $("retry").hidden = false;
  }
}
function schedule(delay = 4000) {
  clearTimeout(timer);
  if ($("login").hidden && !working) timer = setTimeout(sync, delay);
}
async function sync() {
  if (working || !$("login").hidden) return;
  const token = ++generation;
  controller?.abort();
  const request = new AbortController();
  controller = request;
  const timeout = setTimeout(() => request.abort(), 12000);
  $("retry").disabled = true;
  try {
    const data = await api("state", null, request.signal);
    if (token !== generation) return;
    if (!data || data.setup_required) {
      login(state ? "登录已过期，请重新登录。" : "", !!data?.setup_required);
      return;
    }
    networkError = "";
    showDashboard(data);
  } catch (e) {
    if (token === generation) showFailure(errorText(e));
  } finally {
    clearTimeout(timeout);
    if (token === generation) {
      $("retry").disabled = false;
      schedule();
    }
  }
}
function busy(form, on, action) {
  const button = form?.querySelector(":scope > button") || $(action);
  if (button) {
    if (on) {
      button.dataset.normal = button.textContent;
      button.textContent = {
        login: "正在登录…",
        setup: "正在设置…",
        password: "正在保存…",
        connect: "正在连接…",
        disable: "正在关闭…",
        forget: "正在移除…",
        remove: "正在移除…",
        enable: "正在校验并备份…",
        recover: "正在确认…",
        logout: "正在退出…",
      }[action];
    } else button.textContent = button.dataset.normal;
    button.disabled = on;
  }
  if (form) {
    form.setAttribute("aria-busy", String(on));
    form
      .querySelectorAll("input,select,.close,#remove")
      .forEach((el) => (el.disabled = on));
  }
  if (state) render(state);
}
async function post(action, body, form) {
  if (working) return;
  working = true;
  generation++;
  clearTimeout(timer);
  controller?.abort();
  const error = form?.querySelector(".err");
  if (error) error.textContent = "";
  notice("");
  busy(form, true, action);
  const request = new AbortController();
  const timeout = setTimeout(
    () => request.abort(),
    action === "connect" || action === "enable" ? 75000 : 15000,
  );
  let data, failed;
  try {
    if (
      action === "enable" &&
      !$("legacy").hidden &&
      $("torrentFile").files.length
    ) {
      const file = $("torrentFile").files[0];
      if (!file.size || file.size > 32 * 1024 * 1024)
        throw Error("请选择不超过 32 MiB 的 .torrent 文件。");
      put("apply", "正在上传并校验…");
      if (
        !(await api(
          "backup",
          { hash: body.hash, downloader: body.downloader, file },
          request.signal,
        ))
      ) {
        login("登录已过期，请重新登录。");
        return;
      }
      put("apply", "正在开启循环…");
    }
    data = await api(action, body, request.signal);
  } catch (e) {
    failed = errorText(e);
    if (action === "connect" && body.auth_mode === "auto" && e.loginRequired) {
      $("authMode").value = "password";
      authMode();
    }
  } finally {
    clearTimeout(timeout);
    working = false;
    busy(form, false, action);
  }
  if (failed) {
    if (error) {
      error.textContent = failed;
      error.scrollIntoView({ block: "nearest" });
    } else notice(failed);
    if (action === "login") $("admin").focus();
    schedule(500);
    return;
  }
  if (action === "logout" || !data) {
    login(
      action === "logout"
        ? ""
        : action === "setup"
          ? "管理密码已设置，请登录。"
          : "登录已过期，请重新登录。",
    );
    return;
  }
  form?.closest("dialog")?.close();
  $("admin").value = $("repeat").value = $("pass").value = "";
  networkError = "";
  if (action === "connect") showDashboard(data, data.selected_id, null, true);
  else if (action === "enable")
    showDashboard(data, body.downloader, body.hash, true);
  else if (action === "forget" || action === "remove")
    showDashboard(data, state.id, null, true);
  else showDashboard(data);
  if (action === "forget") notice("已移除规则，qB 中的任务保持原状。");
  if (action === "remove") notice("已移除下载器。");
  if (
    (action === "login" || action === "setup") &&
    !state.connected &&
    !inUse(state) &&
    dashboard.downloaders.length === 1 &&
    !state.has_password
  )
    $("open").click();
  if (action === "password") notice("管理密码已修改，其他设备已退出。");
  if (action === "connect")
    notice(
      (state.username ? "密码登录" : "免登录") +
        "连接成功，已读取 " +
        state.torrents.length +
        " 个任务。",
    );
  if (action === "disable") notice("已关闭循环，qB 任务保持原状。");
  if (action === "recover") notice("已解除锁定，循环仍保持关闭。");
  schedule(action === "enable" ? 600 : 4000);
}
function passwordsMatch(form, password, repeat) {
  if (password.value === repeat.value) return true;
  form.querySelector(".err").textContent = "两次输入的密码不一致。";
  repeat.select();
  return false;
}
$("auth").onsubmit = (e) => {
  e.preventDefault();
  const setup = !$("repeatLabel").hidden;
  if (setup && !passwordsMatch(e.currentTarget, $("admin"), $("repeat")))
    return;
  post(
    setup ? "setup" : "login",
    { password: $("admin").value },
    e.currentTarget,
  );
};
$("editPassword").onclick = () => {
  $("changePassword").reset();
  $("changePassword").querySelector(".err").textContent = "";
  $("security").showModal();
};
$("changePassword").onsubmit = (e) => {
  e.preventDefault();
  if (!passwordsMatch(e.currentTarget, $("newPassword"), $("repeatPassword")))
    return;
  post(
    "password",
    { current: $("currentPassword").value, password: $("newPassword").value },
    e.currentTarget,
  );
};
$("logout").onclick = () => post("logout", {});
$("disable").onclick = () =>
  post("disable", { downloader: state.id, hash: state.jobId });
function authMode() {
  const mode = $("authMode").value;
  $("credentials").hidden = mode !== "password";
  $("user").required = mode === "password";
  put(
    "authHint",
    deviceLocked()
      ? "关闭该下载器的所有循环并完成检查后可编辑连接。"
      : mode === "none"
        ? "仅使用 qB WebUI 地址连接，不发送账号密码。"
        : mode === "auto"
          ? "先尝试免登录。若 qB 要求登录，将显示用户名和密码输入框。"
          : "请填写 qB WebUI 的登录信息。",
  );
}
$("authMode").onchange = authMode;
$("open").onclick = () => openDevice(false);
$("addDevice").onclick = () => openDevice(true);
function openDevice(create) {
  if (working) return;
  addingDevice = create;
  put("settingsTitle", create ? "添加下载器" : "连接设置");
  $("remove").hidden =
    create || dashboard.downloaders.length < 2 || state.jobs.length > 0;
  $("deviceName").value = create ? "" : state.name;
  $("url").value = create ? "" : state.url;
  $("user").value = create ? "admin" : state.username || "admin";
  $("authMode").value = create
    ? "auto"
    : state.has_password
      ? "password"
      : state.connected && !state.username
        ? "none"
        : "auto";
  $("configure")
    .querySelectorAll("input,select")
    .forEach((el) => (el.disabled = deviceLocked()));
  $("save").hidden = deviceLocked();
  authMode();
  $("pass").value = "";
  $("pass").placeholder =
    !create && state.has_password
      ? "地址和用户名不变时留空沿用原密码"
      : "WebUI 密码";
  $("configure").querySelector(".err").textContent = "";
  $("settings").showModal();
}
$("configure").onsubmit = (e) => {
  e.preventDefault();
  if (!state || deviceLocked()) return;
  const passwordMode = $("authMode").value === "password";
  post(
    "connect",
    {
      downloader: state.id,
      create: addingDevice,
      name: $("deviceName").value,
      url: $("url").value,
      auth_mode: $("authMode").value,
      username: passwordMode ? $("user").value : "",
      password: passwordMode ? $("pass").value : "",
    },
    e.currentTarget,
  );
};
for (const id of ["torrent", "unit", "amount", "maxRounds", "filter"])
  $(id).oninput = () => {
    if (id === "torrent") {
      const choice = $("torrent").value;
      const next = state.jobs.find((j) => j.target.hash === choice);
      if (next && state.jobId !== choice) {
        switchJob(choice);
        return;
      }
      if (!next && state.jobId) {
        state = {
          ...state,
          jobId: "",
          target: null,
          rounds: 0,
          error: dashboard.downloaders.find((d) => d.id === state.id).error,
        };
        renderFleet();
      }
    }
    if (id === "filter" || id === "torrent") options($("torrent").value);
    preview();
  };
function confirmTarget(recovery) {
  if (working || networkError) return;
  const t = recovery ? state.target : selected();
  const settings = rule();
  const { unit, amount, limit, maximum } = settings;
  if (!t || (!recovery && (locked() || invalid(t, settings)))) return;
  const count = roundsFor(t, limit, maximum);
  const summary = maximum
    ? (count >= maximum ? "上次已达上限，本次从 0 计数。" : "") +
      "最多 " +
      maximum +
      " 轮，本次还可重置 " +
      (count >= maximum ? maximum : maximum - count) +
      " 次。达到上限后关闭循环，qB 继续下载。"
    : "不限轮次，直到手动关闭循环。";
  pending = {
    action: recovery ? "recover" : "enable",
    data: {
      downloader: state.id,
      hash: t.hash,
      amount,
      max_rounds: maximum,
      unit,
      content_path: t.content_path,
      total_size: t.total_size,
    },
  };
  put("confirmTitle", recovery ? "确认人工检查" : "确认循环删除数据");
  put(
    "warning",
    recovery
      ? "请确认已检查并处理上次中断的重置。确认后循环仍关闭。"
      : "每达到 " +
          amount +
          " " +
          unit +
          "，将删除此任务及其数据，再从头下载。" +
          summary +
          "已达阈值的活动任务会立即触发。请确认路径独立，重新添加会重置部分任务设置。",
  );
  put(
    "target",
    [
      state.name + " · " + state.url,
      t.name,
      size(t.total_size, unit),
      t.content_path,
      t.hash,
    ].join("\n"),
  );
  put("suffix", t.hash.slice(-6));
  const needsFile = !recovery && state.can_export === false;
  const saved = state.backups?.includes(t.hash);
  $("legacy").hidden = !needsFile;
  $("torrentFile").value = "";
  $("torrentFile").required = needsFile && !saved;
  put(
    "legacyInfo",
    saved
      ? "已保存匹配的种子。留空可沿用，也可重新上传。"
      : "此版本无法自动导出种子，请选择对应的 .torrent 文件（最大 32 MiB）。校验不通过时不会删除数据。",
  );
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
  if (!pending) return;
  const confirm = $("code").value.trim().toLowerCase();
  if (confirm !== pending.data.hash.slice(-6)) {
    $("confirm").querySelector(".err").textContent =
      "哈希末六位不匹配，请重新输入。";
    $("code").select();
    return;
  }
  post(pending.action, { ...pending.data, confirm }, e.currentTarget);
};
document
  .querySelectorAll(".close")
  .forEach((b) => (b.onclick = () => b.closest("dialog").close()));
document.querySelectorAll("dialog").forEach((dialog) => {
  dialog.addEventListener("cancel", (e) => {
    if (working) e.preventDefault();
  });
  dialog.addEventListener("close", () => {
    if (dialog.open) return;
    if (dialog.id === "settings") $("pass").value = "";
    else if (dialog.id === "security") $("changePassword").reset();
    else {
      pending = null;
      $("code").value = "";
      $("torrentFile").value = "";
    }
  });
});
$("retry").onclick = sync;
window.addEventListener("online", sync);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) sync();
});
sync();
