/**
 * Browser smoke test with the backend mocked (no API key, no Python needed).
 * Upload -> analyze -> streamed text renders -> boxes land on the right pixels -> still aligned after a resize.
 */
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";

const BOX = [120, 45, 380, 410]; // [ymin, xmin, ymax, xmax]
const SSE =
  [
    ["text", { delta: "## Findings\n- Cracked beam " }],
    ["text", { delta: "on the upper left.\n" }],
    ["box", { id: 0, label: "Cracked Support Beam", box_2d: BOX, severity: "HIGH" }],
    ["box", { id: 1, label: "Water Leakage", box_2d: [600, 500, 800, 700], severity: "MED" }],
    ["telemetry", { transcription_ms: null, ttft_ms: 812, total_ms: 3150, image_width: 1600, image_height: 800, model: "gpt-4o", boxes: 2 }],
    ["done", {}],
  ]
    .map(([event, data]) => `event: ${event}\r\ndata: ${JSON.stringify(data)}\r\n\r\n`)
    .join("") + ": ping\r\n\r\n";

async function mockBackend(page: Page) {
  await page.route("**/health", (r) => r.fulfill({ json: { status: "ok", llm_configured: true, model: "gpt-4o" } }));
  await page.route("**/api/analyze", (r) =>
    r.fulfill({ status: 200, headers: { "content-type": "text/event-stream" }, body: SSE }),
  );
}

async function expectBoxAligned(page: Page) {
  // Where the image pixels actually are on screen (object-contain math from the DOM itself)
  const img = await page.getByTestId("grounding-image").evaluate((el: HTMLImageElement) => {
    const r = el.getBoundingClientRect();
    const s = Math.min(r.width / el.naturalWidth, r.height / el.naturalHeight);
    const w = el.naturalWidth * s, h = el.naturalHeight * s;
    return { left: r.left + (r.width - w) / 2, top: r.top + (r.height - h) / 2, w, h };
  });
  // Read the drawn rectangle's geometry (independent of the stroke width and the entry animation)
  const rect = await page.getByTestId("grounding-box").first().locator("rect").evaluate((el: SVGRectElement) => {
    const svg = el.ownerSVGElement!.getBoundingClientRect();
    return { x: svg.left + el.x.baseVal.value, y: svg.top + el.y.baseVal.value, w: el.width.baseVal.value, h: el.height.baseVal.value };
  });
  expect(Math.abs(rect.x - (img.left + (BOX[1] / 1000) * img.w))).toBeLessThan(1);
  expect(Math.abs(rect.y - (img.top + (BOX[0] / 1000) * img.h))).toBeLessThan(1);
  expect(Math.abs(rect.w - ((BOX[3] - BOX[1]) / 1000) * img.w)).toBeLessThan(1);
  expect(Math.abs(rect.h - ((BOX[2] - BOX[0]) / 1000) * img.h)).toBeLessThan(1);
}

test("upload, stream, draw aligned boxes, survive a resize, hover + toggle", async ({ page }) => {
  await mockBackend(page);
  await page.setViewportSize({ width: 1400, height: 900 });
  await page.goto("/");
  await expect(page.getByText("Backend online")).toBeVisible();

  await page.getByTestId("file-input").setInputFiles(path.join(__dirname, "fixtures", "wide.png"));
  await page.getByTestId("query-input").fill("Highlight the cracked beam");
  await page.getByTestId("analyze-button").click();

  await expect(page.getByTestId("analysis-text")).toContainText("Cracked beam on the upper left.");
  await expect(page.getByTestId("grounding-box")).toHaveCount(2);
  await expect(page.getByTestId("latency")).toContainText("812 ms");
  await expectBoxAligned(page);

  await page.setViewportSize({ width: 760, height: 1000 }); // narrow layout: canvas reflows
  await page.waitForTimeout(300);
  await expectBoxAligned(page);

  await page.getByTestId("grounding-box").first().hover();
  await expect(page.getByTestId("box-inspector")).toContainText("Cracked Support Beam");
  await expect(page.getByTestId("box-inspector")).toContainText("120, 45, 380, 410");

  await page.getByTestId("toggle-boxes").click();
  await expect(page.getByTestId("grounding-box")).toHaveCount(0);
});
