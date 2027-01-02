// Run the production page with an isolated state fixture. No request goes to a real qB.
const { chromium } = require("playwright-core");
const assert = require("node:assert/strict");
const path = require("node:path");
const g = 2 ** 30;
const task = {
  hash: "a".repeat(40),
  name: "数据集" + "X".repeat(180),
  content_path: "/media/" + "Z".repeat(320),
  save_path: "/media",
  total_size: 1024 * g,
  size: 1024 * g,
  completed: 40 * g,
  progress: 40 / 1024,
  dlspeed: 32 * 2 ** 20,
  state: "downloading",
};
const target = { ...task, amount: 100, unit: "GiB", limit: 100 * g };
const fixture = {
  connected: true,
  version: "v5.1.0",
  events: Array.from({ length: 50 }, (_, i) => ({
    time: new Date().toISOString(),
    level: "ok",
    text: "日志 " + i,
  })),
  torrents: [task],
  enabled: false,
  target,
  rounds: 4,
  url: "http://localhost:8080",
  username: "admin",
  sampled: Math.round(Date.now() / 1000),
  error: "",
  pending: false,
  busy: false,
};
function response() {
  const { target, rounds, busy, phase, pending, enabled, ...d } = fixture;
  return {
    downloaders: [
      {
        ...d,
        id: "demo",
        name: "本地测试",
        jobs: [{ target, rounds, busy, phase, pending, enabled }],
      },
    ],
  };
}
(async () => {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const p = await browser.newPage({ viewport: { width: 360, height: 680 } });
    const errors = [];
    p.on("pageerror", (e) => errors.push(e.message));
    p.setDefaultTimeout(5000);
    let status = 502,
      enableCalls = 0,
      backupCalls = 0;
    await p.route("**/*", async (r) => {
      const u = new URL(r.request().url());
      assert.equal(u.origin, "http://localhost:18542");
      const resource = u.pathname;
      if (resource === "/api/state") {
        if (status !== 200)
          return r.fulfill({
            status,
            contentType: "text/html",
            body: "<h1>Bad Gateway</h1>",
          });
        return r.fulfill({ json: response() });
      }
      if (resource === "/api/connect") {
        const data = r.request().postDataJSON();
        assert.equal(data.auth_mode, "auto");
        assert.equal(data.password, "");
        assert.equal(data.username, "");
        return r.fulfill({
          status: 400,
          json: { error: "请登录", login_required: true },
        });
      }
      if (resource === "/api/backup") {
        backupCalls++;
        assert.equal(r.request().headers()["x-downloader"], "demo");
        assert.equal(r.request().headers()["x-torrent-hash"], task.hash);
        if (backupCalls === 1)
          return r.fulfill({ status: 400, json: { error: "哈希不一致" } });
        fixture.backups = [task.hash];
        return r.fulfill({ json: response() });
      }
      if (resource === "/api/enable") {
        enableCalls++;
        assert.equal(r.request().postDataJSON().downloader, "demo");
        assert.equal(r.request().postDataJSON().max_rounds, 3);
        if (fixture.backups?.length) {
          fixture.target = { ...target, max_rounds: 3 };
          fixture.rounds = 0;
          fixture.enabled = true;
          return r.fulfill({ json: response() });
        }
        await new Promise((resolve) => setTimeout(resolve, 500));
        return r.fulfill({ status: 400, json: { error: "种子备份失败" } });
      }
      if (resource === "/api/recover") {
        fixture.pending = false;
        return r.fulfill({ json: response() });
      }
      assert.ok(
        ["/", "/app.js", "/style.css", "/icon.svg"].includes(resource),
        resource,
      );
      return r.fulfill({
        path: path.join(
          __dirname,
          "..",
          "static",
          resource === "/" ? "index.html" : resource.slice(1),
        ),
      });
    });
    const sync = async () => {
      const response = p.waitForResponse((r) => r.url().endsWith("/api/state"));
      await p.evaluate(() => window.dispatchEvent(new Event("online")));
      await (await response).finished();
      await p.evaluate(
        () =>
          new Promise((resolve) =>
            requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
          ),
      );
    };
    const overflow = async () =>
      assert.equal(
        await p.evaluate(
          () => document.documentElement.scrollWidth - innerWidth,
        ),
        0,
      );
    await p.goto("http://localhost:18542/");
    await p.waitForSelector("#retry");
    assert.match(await p.textContent("#bootMessage"), /502/);
    status = 200;
    await p.click("#retry");
    await p.waitForSelector("#panel");
    assert.equal(await p.inputValue("#torrent"), task.hash);
    assert.equal(await p.textContent("#percent"), "40%");
    assert.equal(await p.inputValue("#maxRounds"), "");
    assert.equal(await p.textContent("#rounds"), "4");
    for (const val of ["-1", "1.5", "1000001"]) {
      await p.fill("#maxRounds", val);
      assert.ok(await p.isDisabled("#enable"));
      assert.match(await p.textContent("#hint"), /最大轮次/);
    }
    await p.fill("#maxRounds", "0");
    assert.equal(await p.textContent("#rounds"), "4");
    await p.fill("#maxRounds", "3");
    assert.equal(await p.textContent("#rounds"), "0 / 3");
    for (const val of ["-50", "", "0", "1.5", "1000001"]) {
      await p.fill("#amount", val);
      assert.equal(await p.textContent("#percent"), "—");
      assert.ok(await p.isDisabled("#enable"));
      assert.match(await p.textContent("#hint"), /整数/);
    }
    await p.selectOption("#torrent", "");
    await p.fill("#amount", "88");
    await p.selectOption("#unit", "GB");
    await sync();
    assert.equal(await p.inputValue("#amount"), "88");
    assert.equal(await p.inputValue("#maxRounds"), "3");
    assert.equal(await p.inputValue("#unit"), "GB");
    assert.equal(await p.inputValue("#torrent"), "");
    console.log(
      "PASS startup error, retry, input validation, edits survive polling",
    );
    await p.selectOption("#torrent", task.hash);
    await p.fill("#maxRounds", "3");
    await p.evaluate(() => (document.getElementById("events").scrollTop = 200));
    await sync();
    assert.equal(
      await p.evaluate(() => document.getElementById("events").scrollTop),
      200,
    );
    for (const width of [320, 360, 390, 550, 551, 768, 900, 901, 1024, 1440]) {
      await p.setViewportSize({ width, height: 650 });
      await overflow();
      assert.ok(
        await p.evaluate(
          () =>
            document.querySelector(".ring b").getBoundingClientRect().width <
            document.querySelector(".ring").getBoundingClientRect().width,
        ),
      );
    }
    await p.setViewportSize({ width: 320, height: 480 });
    await p.click("#enable");
    await p.waitForSelector("#confirmation");
    assert.match(await p.textContent("#warning"), /最多 3 轮/);
    assert.equal(
      await p.evaluate(() => {
        const d = document.querySelector("#confirmation");
        return d.scrollWidth - d.clientWidth;
      }),
      0,
    );
    await p.fill("#code", "000000");
    await p.click("#apply");
    assert.equal(enableCalls, 0);
    await p.fill("#code", task.hash.slice(-6));
    await p.click("#apply");
    assert.ok(await p.isDisabled("#apply"));
    await p.keyboard.press("Escape");
    assert.ok(await p.isVisible("#confirmation"));
    await p.waitForFunction(() =>
      document.querySelector("#confirm .err").textContent.includes("备份失败"),
    );
    assert.equal(enableCalls, 1);
    fixture.torrents = [{ ...task, content_path: "/other" }];
    await sync();
    assert.ok(!(await p.isVisible("#confirmation")));
    console.log(
      "PASS logs scroll, 10 viewport widths, short dialog, wrong confirmation, slow submit, task changes",
    );
    fixture.torrents = Array.from({ length: 12 }, (_, i) => ({
      ...task,
      hash: i.toString(16).repeat(40),
    }));
    await sync();
    await p.fill("#filter", "bbbbbb");
    assert.equal(await p.locator("#torrent option").count(), 2);
    await p.selectOption("#torrent", "b".repeat(40));
    await p.fill("#filter", "");
    await sync();
    assert.equal(await p.inputValue("#torrent"), "b".repeat(40));
    assert.match(
      await p.locator("#torrent option:checked").textContent(),
      /bbbbbb/,
    );
    fixture.torrents = [];
    await sync();
    assert.equal(
      await p.evaluate(() => document.querySelector("#torrent").selectedIndex),
      0,
    );
    fixture.torrents = [
      { ...task, progress: 1, state: "uploading", completed: task.total_size },
    ];
    await sync();
    assert.ok(await p.isDisabled("#enable"));
    assert.equal(await p.locator("#torrent option").count(), 1);
    fixture.torrents = [task];
    await sync();
    await p.selectOption("#torrent", task.hash);
    await p.fill("#maxRounds", "3");
    fixture.connected = false;
    await sync();
    assert.equal(await p.textContent("#percent"), "—");
    assert.equal(await p.textContent("#speed"), "—");
    assert.ok(await p.isDisabled("#enable"));
    fixture.connected = true;
    status = 503;
    await sync();
    assert.match(await p.textContent("#alert"), /503/);
    assert.equal(await p.textContent("#completed"), "—");
    status = 200;
    await sync();
    assert.ok(await p.isEnabled("#enable"));
    console.log(
      "PASS search, duplicates, removed/finished downloads, disconnect and proxy recovery",
    );
    Object.assign(fixture, {
      version: "v4.3.9",
      can_export: false,
      backups: [],
    });
    await sync();
    await p.click("#enable");
    await p.waitForSelector("#torrentFile");
    await p.fill("#code", "aaaaaa");
    await p.click("#apply");
    assert.equal(backupCalls, 0);
    assert.equal(enableCalls, 1);
    for (const name of ["wrong", "correct"]) {
      await p.setInputFiles("#torrentFile", {
        name: name + ".torrent",
        mimeType: "application/x-bittorrent",
        buffer: Buffer.from(name),
      });
      await p.click("#apply");
      if (name === "wrong") {
        await p.waitForFunction(() =>
          document
            .querySelector("#confirm .err")
            .textContent.includes("哈希不一致"),
        );
        assert.equal(enableCalls, 1);
      }
    }
    await p.waitForSelector("#disable");
    assert.ok(await p.isDisabled("#maxRounds"));
    fixture.rounds = 2;
    await sync();
    assert.equal(await p.textContent("#rounds"), "2 / 3");
    assert.match(await p.textContent("#hint"), /还可重置 1 次/);
    assert.equal(backupCalls, 2);
    assert.equal(enableCalls, 2);
    await p.click("#open");
    assert.ok(await p.isDisabled("#authMode"));
    await p.click("#settings .close");
    fixture.enabled = false;
    fixture.rounds = 3;
    await sync();
    assert.equal(await p.textContent("#mode"), "已达最大轮次");
    assert.equal(await p.textContent("#rounds"), "3 / 3");
    assert.ok(await p.isEnabled("#maxRounds"));
    await p.click("#enable");
    assert.match(await p.textContent("#warning"), /从 0 计数/);
    assert.equal(await p.getAttribute("#torrentFile", "required"), null);
    await p.click("#confirmation .close");
    console.log(
      "PASS legacy backup required, mismatch blocked, retry, reuse, locked settings",
    );
    Object.assign(fixture, {
      target,
      rounds: 4,
      pending: true,
      busy: true,
      enabled: true,
      phase: "正在删除指定任务及数据",
      torrents: [],
    });
    await sync();
    assert.ok(await p.isDisabled("#disable"));
    assert.equal(await p.textContent("#rounds"), "4");
    assert.equal(await p.textContent("#name"), task.name);
    Object.assign(fixture, { busy: false, enabled: false, phase: "" });
    await sync();
    await p.click("#recover");
    await p.fill("#code", "aaaaaa");
    await p.click("#apply");
    await p.waitForSelector("#enable");
    assert.ok(await p.isDisabled("#enable"));
    await p.click("#open");
    assert.equal(await p.inputValue("#authMode"), "auto");
    assert.ok(await p.isHidden("#pass"));
    await p.selectOption("#authMode", "none");
    assert.ok(await p.isHidden("#pass"));
    await p.selectOption("#authMode", "auto");
    await p.click("#save");
    await p.waitForSelector("#pass");
    assert.equal(await p.inputValue("#authMode"), "password");
    await p.fill("#pass", "local-test");
    status = 401;
    await sync();
    await p.waitForSelector("#login");
    assert.ok(!(await p.isVisible("#settings")));
    assert.equal(await p.inputValue("#pass"), "");
    assert.deepEqual(errors, []);
    console.log(
      "PASS busy state, missing target recovery, expired session, no page errors",
    );
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
