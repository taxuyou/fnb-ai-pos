// Browser-side rendering for capture_cli_media.sh. Every line comes from a
// command or its terminal output, except for explicitly counted omissions.
const fs = require("node:fs");
const Convert = require("ansi-to-html");
const { chromium } = require("playwright");

const read = (name) => fs.readFileSync(`/capture/${name}`, "utf8").replaceAll("\r\n", "\n");
const lines = (output) => output.replace(/\n$/, "").split("\n");
const plain = (line) => line.replace(/\x1b\[[\d;]*m/g, "");

function excerpt(output) {
  const all = lines(output);
  const title = all.findIndex((line) => plain(line).startsWith("시나리오 3."));
  const next = all.findIndex((line) => plain(line).startsWith("[3-2]"));
  const summary = all.findIndex((line) => plain(line).startsWith("요약:"));
  if (!(title > 0 && next > title && summary > next)) {
    throw new Error("Could not locate the scenario and summary in the walkthrough output.");
  }
  return [
    `… (${title}줄 생략)`,
    ...all.slice(title, next),
    `… (${summary - next}줄 생략)`,
    ...all.slice(summary),
  ].join("\n");
}

async function capture() {
  const browser = await chromium.launch();
  try {
    const page = await browser.newPage({
      viewport: { width: 1280, height: 960 },
      deviceScaleFactor: 2,
    });
    const transcript = [
      read("walkthrough.command") + excerpt(read("walkthrough.stdout")),
      read("tests.command") + lines(read("tests.stdout")).join("\n"),
    ].join("\n\n");
    const ansi = new Convert({ escapeXML: true, colors: { 2: "#79d79a" } });
    await page.setContent(`<!doctype html><html lang="ko"><meta charset="utf-8">
      <style>
        body { margin: 0; background: #13171c; color: #e7e9ec; }
        pre { display: inline-block; margin: 0; padding: 26px 30px;
          font: 18px/1.45 D2Coding, "Noto Sans Mono CJK KR", "DejaVu Sans Mono", monospace; }
      </style><pre>${ansi.toHtml(transcript)}</pre></html>`);
    await page.evaluate(() => document.fonts.ready);
    await page.locator("pre").screenshot({ path: "/capture/cli-walkthrough.png" });

    const docs = new URL("docs", process.env.BASE_URL.replace(/\/?$/, "/"));
    try {
      await page.goto(docs.toString(), { waitUntil: "domcontentloaded", timeout: 20000 });
      await page.locator(".swagger-ui .opblock-summary-path").first().waitFor({ timeout: 15000 });
    } catch (error) {
      console.warn(`Swagger UI did not render. Skipping its screenshot. ${error.message}`);
      return;
    }
    await page.evaluate(() => document.fonts.ready);
    // Grow the viewport to the end of the last tag section so that no operation
    // is cut off; the schema list below it is left out.
    const lastSection = await page.locator(".swagger-ui .opblock-tag-section").last().boundingBox();
    if (lastSection) {
      const height = Math.ceil(lastSection.y + lastSection.height + 16);
      await page.setViewportSize({ width: 1280, height });
      await page.evaluate(() => window.scrollTo(0, 0));
    }
    await page.screenshot({ path: "/capture/swagger-docs.png" });
  } finally {
    await browser.close();
  }
}
capture().catch((error) => { console.error(error); process.exitCode = 1; });
