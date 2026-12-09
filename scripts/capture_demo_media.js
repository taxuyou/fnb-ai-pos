// Capture README media from the running demo console via real DOM events.
//
// Produces:
//   - frames in FRAMES_DIR (assembled into docs/media/pos-demo.gif by make_demo_gif.py)
//   - docs/media/pos-guardrail-trace.png (deviceScaleFactor 2)
//   - docs/media/pos-hq.png              (deviceScaleFactor 2)
//   - docs/media/pos-tool-agent.png      (deviceScaleFactor 2)
//   - docs/media/pos-draft-diff.png      (deviceScaleFactor 2)
//
// Nothing is mocked on the client and no application function is called from this
// script: every action is real Playwright typing and clicks against the live API.
// The two chat captures also scroll the chat panel so the question is at the top.

const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright");

const BASE_URL = process.env.BASE_URL || "http://127.0.0.1:8000";
const OUT_DIR = process.env.OUT_DIR || "docs/media";
const FRAMES_DIR = process.env.FRAMES_DIR || "frames";
// The console prints times in the browser's zone; capture as a browser in Korea would show them.
const REGION = { locale: "ko-KR", timezoneId: "Asia/Seoul" };

async function waitIdle(page) {
  await page.waitForFunction(() => Number(document.body.dataset.pending || "0") === 0, {
    timeout: 15000,
  });
  await page.waitForTimeout(180);
}

async function typeAndSend(page, message) {
  await page.click("#chat-input");
  await page.fill("#chat-input", "");
  await page.type("#chat-input", message, { delay: 18 });
  await page.click("#chat-send");
  await waitIdle(page);
}

async function setItemQty(page, productId, qty) {
  const input = page.locator(`input[data-product="${productId}"]`);
  await input.click({ clickCount: 3 });
  await page.keyboard.type(String(qty), { delay: 20 });
  await page.keyboard.press("Tab");
  await waitIdle(page);
}

async function captureMainFlowFrames(browser) {
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 }, ...REGION });
  page.on("pageerror", (error) => {
    throw error;
  });

  await page.goto(`${BASE_URL}/demo/`);
  await page.waitForSelector('body[data-ready="true"]', { timeout: 15000 });
  await waitIdle(page);

  let frameNo = 0;
  const snap = async (slug) => {
    frameNo += 1;
    const filename = `${String(frameNo).padStart(2, "0")}-${slug}.png`;
    await page.screenshot({ path: path.join(FRAMES_DIR, filename) });
    console.log(`frame ${filename}`);
  };

  // 1. Initial store operations console
  await snap("console-home");

  // 2. Ambiguous '주문' (customer order count -> sales agent)
  await typeAndSend(page, "전월 대비 배달 주문 건수 비교해줘");
  await snap("ambiguous-sales");

  // 3. Ambiguous '주문' (purchase order reference -> order agent proposal)
  await typeAndSend(page, "지난주 화요일처럼 주문해줘");
  await page.waitForSelector('button[data-action="create_draft"]');
  await snap("ambiguous-order");

  // 4. Click action button inside chat to create draft (DRAFT)
  await page.click('button[data-action="create_draft"]');
  await page.waitForSelector("#check-risk");
  await waitIdle(page);
  await snap("draft-created");

  // 5. Modify item P005 (row 5, visible alongside footer) below 80% & recalculate risk -> SHORTAGE
  const targetRow = page.locator("#order-table tbody tr").filter({
    has: page.locator('input[data-product="P005"]'),
  });
  const baselineText = await targetRow.locator("td").nth(4).textContent();
  const baseline = Number(String(baselineText || "50").replace(/[^0-9]/g, "")) || 50;
  const lowQty = Math.max(1, Math.floor(baseline * 0.5));
  await setItemQty(page, "P005", lowQty);
  await page.click("#check-risk");
  await page.waitForSelector("#order-table tr.risk-SHORTAGE");
  await waitIdle(page);
  await snap("risk-shortage");

  // 6. Adjust quantity back into safe range (+ small time-based offset) & recalculate -> LOW
  const offset = Math.floor(Date.now() / 1000) % 5;
  const safeQty = Math.max(Math.ceil(baseline * 0.85), baseline - 1 - offset);
  await setItemQty(page, "P005", safeQty);
  await page.click('button[data-step-inc="P006"]');
  await waitIdle(page);
  await page.click("#check-risk");
  await waitIdle(page);
  await snap("risk-checked-low");

  // 7. Confirm draft -> CONFIRMED
  await page.click("#confirm");
  await page.waitForSelector(".toast.CONFIRMED");
  await waitIdle(page);
  await snap("confirmed");

  // 8-10. Confirm again within 30s -> DUPLICATE toast + live countdown ticking down
  await page.click("#confirm");
  await page.waitForSelector(".toast.DUPLICATE");
  await waitIdle(page);
  await snap("duplicate-1");

  await page.waitForTimeout(1600);
  await snap("duplicate-2");

  await page.waitForTimeout(1600);
  await snap("duplicate-3");

  await page.close();
}

async function captureGuardrailTrace(browser) {
  const context = await browser.newContext({
    viewport: { width: 1280, height: 800 },
    deviceScaleFactor: 2,
    ...REGION,
  });
  const page = await context.newPage();
  page.on("pageerror", (error) => {
    throw error;
  });

  await page.goto(`${BASE_URL}/demo/`);
  await page.waitForSelector('body[data-ready="true"]', { timeout: 15000 });
  await waitIdle(page);

  // Trigger LLM guardrail block with disallowed intent via real DOM controls
  await page.selectOption("#llm-reply", "intent");
  await typeAndSend(page, "요즘 손님 반응 어때?");
  await page.waitForSelector(".trace-toggle.blocked");

  // Expand the execution basis trace drawer right inside the chat panel
  await page.click(".trace-toggle.blocked");
  await page.waitForSelector(".trace-drawer:not([hidden])");
  await page.waitForTimeout(150);

  // Also open the same HTTP call in the API Trace tab so full raw JSON & pipeline are visible
  await page.click(".trace-drawer .trace-drawer-head button");
  await page.waitForSelector("#view-trace:not([hidden])");
  await waitIdle(page);

  await page.screenshot({ path: path.join(OUT_DIR, "pos-guardrail-trace.png") });
  console.log("guardrail: captured pos-guardrail-trace.png");
  await context.close();
}

async function captureHq(browser) {
  const context = await browser.newContext({
    viewport: { width: 1280, height: 800 },
    deviceScaleFactor: 2,
    ...REGION,
  });
  const page = await context.newPage();
  page.on("pageerror", (error) => {
    throw error;
  });

  await page.goto(`${BASE_URL}/demo/`);
  await page.waitForSelector('body[data-ready="true"]', { timeout: 15000 });
  await waitIdle(page);

  await page.click('.nav button[data-view="hq"]');
  await page.waitForSelector("#hq-table tbody tr");
  await waitIdle(page);

  await page.click("#hq-as-owner");
  await page.waitForSelector("#hq-notice:not([hidden])");
  await waitIdle(page);

  await page.screenshot({ path: path.join(OUT_DIR, "pos-hq.png") });
  console.log("hq: captured pos-hq.png");
  await context.close();
}

async function captureChatProposal(browser, diff) {
  const page = await browser.newPage({
    viewport: { width: 1480, height: 1180 }, deviceScaleFactor: 2, ...REGION,
  });
  page.on("pageerror", (error) => { throw error; });
  await page.goto(`${BASE_URL}/demo/?view=orders`);
  await page.waitForSelector('body[data-ready="true"]');
  let bubble;
  if (diff) {
    await typeAndSend(page, "주말 대비 추천해줘");
    await page.locator('[data-action="create_draft"]').click();
    await page.waitForSelector("#check-risk");
    await typeAndSend(page, "소금빵과 크루아상 빼고 브라우니만 10개 줄여줘");
    bubble = page.locator(".msg-wrap.assistant").filter({ has: page.locator("[data-diff-card]") });
    await bubble.locator('[data-action="apply_draft_patch"]').waitFor();
  } else {
    await typeAndSend(page, "지금 곧 품절될 것 중에 어제 많이 팔린 거 추가 발주안 만들어줘");
    bubble = page.locator(".msg-wrap.assistant").last();
    await bubble.locator(".trace-toggle").click();
    await bubble.locator("[data-tool-timeline] li").nth(2).waitFor();
  }
  await page.locator(".msg-wrap.user").last().evaluate((element) => element.scrollIntoView({ block: "start" }));
  const filename = diff ? "pos-draft-diff.png" : "pos-tool-agent.png";
  await page.screenshot({ path: path.join(OUT_DIR, filename) });
  console.log(`captured ${filename}`);
  await page.close();
}

(async () => {
  fs.mkdirSync(OUT_DIR, { recursive: true });
  fs.rmSync(FRAMES_DIR, { recursive: true, force: true });
  fs.mkdirSync(FRAMES_DIR, { recursive: true });

  const browser = await chromium.launch();
  await captureMainFlowFrames(browser);
  await captureGuardrailTrace(browser);
  await captureHq(browser);
  await captureChatProposal(browser, false);
  await captureChatProposal(browser, true);
  await browser.close();
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
