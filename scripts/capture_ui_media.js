// Capture README media from the three consoles (/pos/, /hq/, /mobile/) of a running stack.
//
// Produces in OUT_DIR (deviceScaleFactor 2):
//   - ui-pos-overview.png    store console, overview
//   - ui-pos-tool-agent.png  store console, a compound question with its tool-call timeline
//   - ui-pos-draft-diff.png  store console, a draft edit proposed in chat, before it is applied
//   - ui-hq-dashboard.png    head-office console, five stores and an HQ-only tool answer
//   - ui-hq-forbidden.png    head-office console, the 403 the server returns for an owner-only action
//   - ui-mobile.png          mobile web: overview, order draft, chat (three screens side by side)
//
// Nothing is mocked and no application function is called from this script: every step is
// real Playwright typing and clicking against the live API. Run it against a freshly seeded
// stack; it creates drafts but confirms nothing.

const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright");

const BASE_URL = process.env.BASE_URL || "http://127.0.0.1:8000";
const OUT_DIR = process.env.OUT_DIR || "docs/media";
const REGION = { locale: "ko-KR", timezoneId: "Asia/Seoul" };
const COMPOUND = "지금 곧 품절될 것 중에 어제 많이 팔린 거 추가 발주안 만들어줘";
const EDIT = "브라우니만 10개 줄여줘";

async function open(browser, url, viewport, extra = {}) {
  const context = await browser.newContext({ viewport, deviceScaleFactor: 2, ...REGION, ...extra });
  const page = await context.newPage();
  page.setDefaultTimeout(20000);
  page.on("pageerror", (error) => {
    throw error;
  });
  await page.goto(`${BASE_URL}${url}`);
  await page.waitForSelector('body[data-ready="true"]');
  await page.evaluate(() => document.fonts.ready);
  return page;
}

async function go(page, key) {
  await page.locator(`[data-nav="${key}"]`).first().click();
  await page.locator(`[data-screen="${key}"]`).waitFor();
  await page.waitForLoadState("networkidle");
}

async function ask(page, message) {
  const answers = page.locator('[data-chat-message="assistant"]');
  const before = await answers.count();
  await page.locator("[data-chat-input]").fill(message);
  await page.locator("[data-chat-send]").click();
  await page.waitForFunction(
    (count) =>
      document.body.dataset.chatPending !== "true" &&
      document.querySelectorAll('[data-chat-message="assistant"]').length > count,
    before,
  );
  return answers.last();
}

async function shot(page, name) {
  await page.waitForTimeout(250);
  await page.screenshot({ path: path.join(OUT_DIR, name) });
  console.log(`captured ${name}`);
}

async function startDraftFromFirstOption(page) {
  await go(page, "orders");
  const screen = page.locator('[data-screen="orders"]');
  await screen.locator("[data-order-option]").first().click();
  await screen.locator('[data-action="create_draft"]').first().click();
  await screen.locator("[data-draft-version]").waitFor();
}

async function captureStoreConsole(browser) {
  const page = await open(browser, "/pos/", { width: 1440, height: 900 });
  await go(page, "overview");
  await shot(page, "ui-pos-overview.png");

  const answer = await ask(page, COMPOUND);
  const timeline = answer.locator("[data-tool-timeline]");
  await timeline.locator("summary").click();
  await timeline.locator("[data-tool-call]").nth(1).waitFor();
  await timeline.evaluate((element) => element.scrollIntoView({ block: "center" }));
  await shot(page, "ui-pos-tool-agent.png");

  await startDraftFromFirstOption(page);
  const edit = await ask(page, EDIT);
  const card = edit.locator("[data-diff-card]");
  await card.locator('[data-action="apply_draft_patch"]').waitFor();
  await card.evaluate((element) => element.scrollIntoView({ block: "end" }));
  await shot(page, "ui-pos-draft-diff.png");
  await page.context().close();
}

async function captureHeadOffice(browser) {
  const page = await open(browser, "/hq/", { width: 1440, height: 900 });
  const answer = await ask(page, "전체 점포 매출 비교해줘");
  await answer.locator("[data-tool-timeline-toggle]").click();
  await answer.locator("[data-tool-call]").nth(1).waitFor();
  await shot(page, "ui-hq-dashboard.png");

  await go(page, "alerts");
  const screen = page.locator('[data-screen="alerts"]');
  await screen.getByRole("button", { name: "확인 처리" }).first().click();
  await screen.locator("[data-forbidden-notice]").first().waitFor();
  await shot(page, "ui-hq-forbidden.png");
  await page.context().close();
}

async function captureMobile(browser) {
  const phone = { width: 390, height: 844 };
  const page = await open(browser, "/mobile/", phone, { isMobile: true, hasTouch: true });
  const frames = [];
  const frame = async () => {
    await page.waitForTimeout(250);
    frames.push((await page.screenshot()).toString("base64"));
  };

  await go(page, "home");
  await frame();

  await startDraftFromFirstOption(page);
  await frame();

  await go(page, "chat");
  const edit = await ask(page, EDIT);
  const card = edit.locator("[data-diff-card]");
  await card.locator('[data-action="apply_draft_patch"]').waitFor();
  await card.evaluate((element) => element.scrollIntoView({ block: "end" }));
  await frame();
  await page.context().close();

  // Lay the three phone screens out side by side on a plain page and capture that.
  const gap = 28;
  const board = await browser.newPage({
    viewport: { width: phone.width * 3 + gap * 4, height: phone.height + gap * 2 },
    deviceScaleFactor: 2,
  });
  await board.setContent(
    `<body style="margin:0;background:#eef1f5;display:flex;gap:${gap}px;padding:${gap}px">` +
      frames
        .map(
          (data) =>
            `<img src="data:image/png;base64,${data}" width="${phone.width}" height="${phone.height}"` +
            ` style="border-radius:22px;box-shadow:0 8px 24px rgba(15,23,42,.16)">`,
        )
        .join("") +
      "</body>",
  );
  await board.evaluate(() => Promise.all([...document.images].map((image) => image.decode())));
  await board.screenshot({ path: path.join(OUT_DIR, "ui-mobile.png") });
  console.log("captured ui-mobile.png");
  await board.close();
}

(async () => {
  fs.mkdirSync(OUT_DIR, { recursive: true });
  const browser = await chromium.launch();
  await captureStoreConsole(browser);
  await captureHeadOffice(browser);
  await captureMobile(browser);
  await browser.close();
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
