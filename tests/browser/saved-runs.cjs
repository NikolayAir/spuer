const assert = require("node:assert/strict");
const { mkdirSync } = require("node:fs");
const { join } = require("node:path");
const { chromium, webkit } = require("playwright");

const [port, extreme, longRun] = process.argv.slice(2);
const workspace = `http://127.0.0.1:${port}/runs`;
const screenshots = process.env.SPUER_BROWSER_SCREENSHOTS;
const expectedDifference = "−999,999,999,999,001.00";

async function screenshot(page, name) {
  if (!screenshots) return;
  mkdirSync(screenshots, { recursive: true });
  await page.screenshot({ path: join(screenshots, `${name}.png`) });
}

async function navigation(page, link, query, target, block = "center") {
  const previous = await link.evaluate((element, alignment) => {
    element.scrollIntoView({ block: alignment });
    element.focus({ preventScroll: true });
    return { top: element.getBoundingClientRect().top, scroll: window.scrollY };
  }, block);
  await Promise.all([
    page.waitForURL(url => query.test(url.search), { waitUntil: "domcontentloaded" }),
    page.keyboard.press("Enter"),
  ]);
  await page.waitForFunction(id => document.activeElement.id === id && !location.hash, target);
  return previous;
}

async function assertResultVisible(page, selector) {
  const visible = await page.locator(selector).evaluate(element => {
    const header = document.querySelector(".topbar");
    const top = getComputedStyle(header).position === "sticky" ? header.offsetHeight : 0;
    const bounds = element.getBoundingClientRect();
    return bounds.top >= top && bounds.bottom <= innerHeight;
  });
  assert(visible, `${selector} should be visible`);
}

async function assertPageFits(page) {
  assert(await page.evaluate(() => document.documentElement.scrollWidth === document.documentElement.clientWidth));
  for (const id of ["theme", "text-size"]) {
    const bounds = await page.locator(`#${id}`).boundingBox();
    assert(bounds && bounds.x >= 0 && bounds.x + bounds.width <= page.viewportSize().width + 1);
  }
}

async function readAmount(page, engine) {
  const region = page.locator(".table-region");
  await page.getByLabel("Text size").selectOption("large");
  await page.getByLabel("Colour theme").selectOption("night");
  await page.waitForFunction(() => !document.querySelector(".table-region").hasAttribute("data-sticky-fund"));
  await assertPageFits(page);
  await page.locator("#needs-review").focus();
  await page.keyboard.press(engine === webkit ? "Alt+Tab" : "Tab");
  assert(await region.evaluate(element => document.activeElement === element));
  for (let step = 0; step < 30; step++) {
    await page.keyboard.press("ArrowRight");
    if (await region.evaluate(element => element.scrollLeft >= element.scrollWidth - element.clientWidth - 1)) break;
  }
  const box = await page.locator("tbody td.amount").last().evaluate(cell => {
    const container = cell.closest(".table-region");
    const range = new Range();
    range.selectNodeContents(cell);
    const value = range.getBoundingClientRect();
    const clip = container.getBoundingClientRect();
    const clipped = value.left < clip.left || value.right > clip.right ||
      value.top < clip.top || value.bottom > clip.bottom;
    const y = value.top + value.height / 2;
    const samples = Math.ceil(value.width);
    let obstructed = 0;
    for (let i = 0; i < samples; i++) {
      const x = value.left + (i + 0.5) * value.width / samples;
      if (!cell.contains(document.elementFromPoint(x, y))) obstructed++;
    }
    return {
      text: cell.textContent.trim(),
      width: value.width,
      available: container.clientWidth,
      clipped,
      obstructed,
      scroll: container.scrollLeft,
    };
  });
  assert.equal(box.text, expectedDifference);
  assert(box.scroll > 0 && !box.clipped && box.obstructed === 0, `amount visibility: ${JSON.stringify(box)}`);
  await screenshot(page, `corrected-320-large-${engine.name()}`);
  await page.keyboard.press("ArrowLeft");
  assert((await region.evaluate(element => element.scrollLeft)) < box.scroll);

  await page.getByLabel("Text size").selectOption("medium");
  await page.waitForFunction(() => document.querySelector(".table-region").hasAttribute("data-sticky-fund"));
  await page.getByLabel("Text size").selectOption("large");
  await page.setViewportSize({ width: 460, height: 700 });
  await page.waitForFunction(() => document.querySelector(".table-region").hasAttribute("data-sticky-fund"));
  return box;
}

async function verifyDelayedNavigation(page, engine, longRun) {
  await page.goto(`${workspace}/${longRun}?view=needs-review`);
  const next = page.getByRole("navigation", { name: "Group result pages after table" })
    .getByRole("link", { name: "Next" });
  await next.evaluate(link => {
    link.scrollIntoView({ block: "center" });
    link.focus({ preventScroll: true });
  });

  const script = "**/static/results.js";
  let releaseScript;
  const held = new Promise(resolve => { releaseScript = resolve; });
  await page.route(script, async route => {
    await held;
    await route.continue();
  }, { times: 1 });

  const skipLink = page.getByRole("link", { name: "Skip to content" });
  const position = () => page.evaluate(() => [scrollY, document.querySelector(".table-region").scrollLeft]);
  let before;
  try {
    await Promise.all([
      page.waitForURL(url => url.searchParams.get("page") === "2", { waitUntil: "commit" }),
      page.waitForRequest(script),
      page.keyboard.press("Enter"),
    ]);
    await skipLink.waitFor({ state: "attached" });
    assert.equal(await page.evaluate(() => new URLSearchParams(location.hash.slice(1)).get("results")), "selection-count");
    await page.keyboard.press(engine === webkit ? "Alt+Tab" : "Tab");
    assert(await skipLink.evaluate(link => link === document.activeElement), "Skip to content must have focus before results.js loads");
    before = await position();
  } finally {
    releaseScript();
  }

  await page.waitForLoadState("domcontentloaded");
  const after = await position();
  const focus = await page.evaluate(() => document.activeElement.textContent.trim());
  assert.deepEqual({ focus, position: after }, { focus: "Skip to content", position: before });
  assert.equal(new URL(page.url()).hash, "");
  await screenshot(page, `delayed-next-skip-focus-${engine.name()}`);
}

async function verify(engine) {
  const browser = await engine.launch();
  try {
    const page = await browser.newPage({ viewport: { width: 320, height: 700 }, reducedMotion: "reduce", colorScheme: "light" });
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.goto(`${workspace}/${extreme}`);
    const amount = await readAmount(page, engine);
    await page.setViewportSize({ width: 390, height: 700 });
    await page.goto(`${workspace}/${longRun}`);
    assert.equal(await page.getByLabel("Text size").inputValue(), "large");
    assert.equal(await page.getByLabel("Colour theme").inputValue(), "night");
    assert.deepEqual(await page.evaluate(() => [scrollY, document.activeElement.tagName]), [0, "BODY"]);

    const filter = page.locator("#needs-review");
    const beforeFilter = await navigation(page, filter, /view=needs-review/, "needs-review");
    const filterDrift = Math.abs(await filter.evaluate(el => el.getBoundingClientRect().top) - beforeFilter.top);
    assert(filterDrift < 2, `filter moved by ${filterDrift}px`);
    assert.equal((await page.locator("#selection-count").innerText()).trim(), "Showing 1–50 of 105 groups");

    const allGroups = page.locator("#all-groups");
    const beforeAll = await navigation(page, allGroups, /^\?history_page=1$/, "all-groups");
    assert(Math.abs(await allGroups.evaluate(el => el.getBoundingClientRect().top) - beforeAll.top) < 2);
    assert.equal((await page.locator("#selection-count").innerText()).trim(), "Showing 1–50 of 110 groups");
    await navigation(page, filter, /view=needs-review/, "needs-review");

    const topPager = page.getByRole("navigation", { name: "Group result pages", exact: true });
    const bottomPager = page.getByRole("navigation", { name: "Group result pages after table", exact: true });
    const beforeNext = await navigation(page, bottomPager.getByRole("link", { name: "Next" }), /[?&]page=2(?:&|$)/, "selection-count");
    assert.equal((await page.locator("#selection-count").innerText()).trim(), "Showing 51–100 of 105 groups");
    await assertResultVisible(page, "#selection-count");
    await assertResultVisible(page, "tbody tr:first-child");
    if (engine === chromium) await screenshot(page, "corrected-390-page-two");

    await page.goBack();
    assert.equal(new URL(page.url()).searchParams.get("page"), null);
    assert.equal((await page.locator("#selection-count").innerText()).trim(), "Showing 1–50 of 105 groups");
    await page.waitForFunction(previous => Math.abs(window.scrollY - previous) < 2, beforeNext.scroll);
    await page.goForward();
    assert.equal(new URL(page.url()).searchParams.get("page"), "2");
    assert.equal(new URL(page.url()).hash, "");
    await navigation(page, topPager.getByRole("link", { name: "Previous" }), /[?&]page=1(?:&|$)/, "selection-count");
    await assertResultVisible(page, "#selection-count");
    await assertResultVisible(page, "tbody tr:first-child");

    await verifyDelayedNavigation(page, engine, longRun);

    for (const width of [768, 1024, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      await assertPageFits(page);
    }
    await page.getByLabel("Text size").selectOption("medium");
    await page.getByLabel("Colour theme").selectOption("system");
    const background = () => page.locator("html").evaluate(el => getComputedStyle(el).backgroundColor);
    const light = await background();
    await page.emulateMedia({ colorScheme: "dark", reducedMotion: "reduce" });
    assert.notEqual(await background(), light);

    await page.goto(`${workspace}/${longRun}`);
    await navigation(page, topPager.getByRole("link", { name: "Next" }), /[?&]page=2(?:&|$)/, "selection-count", "nearest");
    assert.equal(await page.evaluate(() => scrollY), 0);
    await assertResultVisible(page, "tbody tr:first-child");
    if (engine === chromium) {
      await screenshot(page, "corrected-desktop-night");
      await page.getByLabel("Colour theme").selectOption("day");
      await screenshot(page, "corrected-desktop-day");
    }
    assert.deepEqual(errors, []);
    console.log(`${engine.name()} ${browser.version()}: ${amount.width.toFixed(1)}px amount fully visible in ${amount.available}px, filter drift ${filterDrift.toFixed(1)}px, pagination, native history and delayed navigation passed`);
  } finally {
    await browser.close();
  }
}

(async () => {
  for (const engine of [chromium, webkit]) {
    try {
      await verify(engine);
    } catch (error) {
      console.error(`${engine.name()}:`, error);
      process.exitCode = 1;
    }
  }
})();
