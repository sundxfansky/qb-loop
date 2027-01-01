// Test an isolated, fresh instance twice, with a restart between runs.
const { chromium } = require("playwright-core");
const assert = require("node:assert/strict");
const password = process.env.LOOP_TEST_PASSWORD;
const initial = password + "-initial";
const port = Number(process.env.LOOP_TEST_PORT || 18787);
(async () => {
  assert.ok(password?.length >= 12);
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const p = await browser.newPage({
      viewport: { width: 320, height: 560 },
      hasTouch: true,
    });
    p.setDefaultTimeout(8000);
    const errors = [];
    p.on("pageerror", (e) => errors.push(e.message));
    await p.goto("http://127.0.0.1:" + port + "/");
    await p.waitForSelector("#login");
    if (process.argv[2] === "setup") {
      assert.ok(await p.isVisible("#repeat"));
      await p.fill("#admin", initial);
      await p.fill("#repeat", password);
      await p.tap("#signIn");
      assert.match(await p.textContent("#auth .err"), /不一致/);
      await p.fill("#repeat", initial);
      await p.tap("#signIn");
      await p.tap("#settings .close");
      await p.tap("#editPassword");
      await p.fill("#currentPassword", initial);
      await p.fill("#newPassword", password);
      await p.fill("#repeatPassword", password);
      await p.tap("#changePassword .primary");
      await p.waitForSelector("#security", { state: "hidden" });
      await p.tap("#logout");
      await p.waitForSelector("#login");
      console.log(
        "PASS first-run setup, confirmation mismatch, change password and logout",
      );
    } else {
      assert.equal(process.argv[2], "restart");
      assert.ok(await p.isHidden("#repeat"));
      await p.fill("#admin", initial);
      await p.tap("#signIn");
      await p.waitForFunction(() =>
        document.querySelector("#auth .err").textContent.includes("不正确"),
      );
      await p.fill("#admin", password);
      await p.tap("#signIn");
      await p.tap("#settings .close");
      assert.ok(await p.isVisible("#panel"));
      assert.equal(
        await p.evaluate(
          () => document.documentElement.scrollWidth - innerWidth,
        ),
        0,
      );
      console.log(
        "PASS restart, previous password rejected, new password accepted",
      );
    }
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch((e) => {
  console.error(e);
  process.exitCode = 1;
});
