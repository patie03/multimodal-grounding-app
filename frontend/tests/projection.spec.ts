/** Test 5: responsive coordinate projection (normalized 0-1000 -> rendered pixels). */
import { expect, test } from "@playwright/test";
import { projectBox, renderedImageRect } from "../src/lib/projection";

test("Test 5: [100,200,500,600] on a 1000x1000 image in a 500x500 container -> [50,100,250,300]", () => {
  const px = projectBox([100, 200, 500, 600], { width: 1000, height: 1000 }, { width: 500, height: 500 });
  expect(px).toEqual([50, 100, 250, 300]);
});

test("letterboxing: a wide image in a tall container is offset vertically, not stretched", () => {
  // 2000x1000 image in a 500x500 box -> drawn 500x250, centered with 125px bands above and below.
  const natural = { width: 2000, height: 1000 };
  const container = { width: 500, height: 500 };
  expect(renderedImageRect(natural, container)).toEqual({ left: 0, top: 125, width: 500, height: 250 });
  expect(projectBox([0, 0, 1000, 1000], natural, container)).toEqual([125, 0, 375, 500]);
  // The naive "percent of container" version would give [0, 0, 500, 500] (boxes in the black bands).
});

test("pillarboxing: a tall image in a wide container is offset horizontally", () => {
  const px = projectBox([500, 500, 1000, 1000], { width: 600, height: 1200 }, { width: 1000, height: 400 });
  // drawn 200x400, left offset 400 -> center point (500,500) lands at x=500, y=200
  expect(px).toEqual([200, 500, 400, 600]);
});

test("resizing the container keeps the box on the same image pixels", () => {
  const natural = { width: 1600, height: 800 };
  for (const container of [{ width: 800, height: 600 }, { width: 1280, height: 480 }, { width: 375, height: 700 }]) {
    const img = renderedImageRect(natural, container);
    const [top, left] = projectBox([250, 250, 750, 750], natural, container);
    // relative position inside the drawn image is always 25%, whatever the container
    expect((left - img.left) / img.width).toBeCloseTo(0.25, 10);
    expect((top - img.top) / img.height).toBeCloseTo(0.25, 10);
  }
});

test("out-of-range coordinates are clamped to the image", () => {
  expect(projectBox([-50, -50, 1200, 1200], { width: 100, height: 100 }, { width: 100, height: 100 })).toEqual([0, 0, 100, 100]);
});
