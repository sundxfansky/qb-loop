const { chromium } = require("playwright-core");
const assert = require("node:assert/strict");
const [port, first, second] = process.argv.slice(2);
const local = (port) => "http://127.0.0.1:" + Number(port);
(async () => {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const p = await browser.newPage({
      viewport: { width: 360, height: 700 },
      hasTouch: true,
    });
    p.setDefaultTimeout(6000);
    const errors = [];
    p.on("pageerror", (e) => errors.push(e.message));
    p.on("dialog", (d) => d.accept());
    const noOverflow = async () =>
      assert.equal(
        await p.evaluate(
          () => document.documentElement.scrollWidth - innerWidth,
        ),
        0,
      );
    const connect = async (name, port, mode) => {
      await p.fill("#deviceName", name);
      await p.fill("#url", local(port));
      await p.selectOption("#authMode", mode);
      if (mode === "password") await p.fill("#pass", "local-test");
      await p.tap("#save");
      await p.waitForSelector("#settings", { state: "hidden" });
    };
    const enable = async (amount, max) => {
      await p.selectOption("#torrent", { index: 1 });
      await p.fill("#amount", String(amount));
      await p.fill("#maxRounds", String(max));
      await p.tap("#enable");
      await p.waitForSelector("#confirmation");
      await p.fill("#code", await p.textContent("#suffix"));
      await p.tap("#apply");
      await p.waitForSelector("#disable");
      assert.equal(await p.inputValue("#maxRounds"), String(max));
    };
    await p.goto(local(port));
    await p.fill("#admin", process.env.TEST_ADMIN);
    await p.tap("#signIn");
    await connect("主机 A", first, "password");
    const id = await p.inputValue("#downloader");
    await enable(100, 3);
    await p.tap("#newJob");
    assert.equal(await p.locator("#torrent option").count(), 2);
    await enable(60, 5);
    assert.equal(await p.locator(".job").count(), 2);
    await p.tap("#addDevice");
    assert.equal(await p.inputValue("#pass"), "");
    await connect("主机 B", second, "none");
    const other = await p.inputValue("#downloader");
    assert.notEqual(id, other);
    await enable(30, 2);
    await p.selectOption("#downloader", id);
    await p.locator(".job").nth(1).tap();
    assert.equal(await p.inputValue("#amount"), "60");
    await p.reload();
    await p.waitForSelector(".job");
    await p.selectOption("#downloader", id);
    assert.equal(await p.locator(".job").count(), 2);
    assert.equal(await p.inputValue("#amount"), "100");
    for (const width of [320, 390, 768, 1220]) {
      await p.setViewportSize({ width, height: width === 1220 ? 1150 : 760 });
      await noOverflow();
      if (process.env.FLEET_SCREEN && (width === 390 || width === 1220))
        await p.screenshot({
          path: process.env.FLEET_SCREEN + width + ".png",
          fullPage: true,
        });
    }
    await p.tap("#disable");
    await p.waitForSelector("#forget");
    assert.match(await p.textContent("#jobStats"), /1 \/ 2/);
    await p.tap("#forget");
    await p.waitForFunction(
      () => document.querySelectorAll(".job").length === 1,
    );
    assert.equal(await p.inputValue("#amount"), "60");
    await p.selectOption("#downloader", other);
    assert.equal(await p.inputValue("#amount"), "30");
    assert.ok(await p.isVisible("#disable"));
    await p.tap("#disable");
    await p.tap("#forget");
    await p.waitForSelector("#emptyJobs");
    await p.tap("#open");
    await p.tap("#remove");
    await p.waitForSelector("#settings", { state: "hidden" });
    assert.equal(await p.inputValue("#downloader"), id);
    assert.equal(await p.inputValue("#amount"), "60");
    assert.ok(await p.isVisible("#disable"));
    assert.deepEqual(errors, []);
    console.log(
      "PASS multi-WebUI setup, 3 independent rules, reload, switching, scoped disable and removal",
    );
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
