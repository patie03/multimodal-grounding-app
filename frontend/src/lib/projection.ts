/**
 * Map normalized [ymin, xmin, ymax, xmax] (0-1000) boxes onto the pixels the user actually sees.
 *
 * The image is drawn with `object-fit: contain`, so inside a container of any shape it is scaled by
 * min(containerW / naturalW, containerH / naturalH) and centered, leaving empty "letterbox" bands.
 * Using container percentages directly (the naive approach) puts boxes inside those bands.
 */

export type Box2D = [number, number, number, number]; // [ymin, xmin, ymax, xmax], 0-1000
export type Size = { width: number; height: number };
export type Rect = { left: number; top: number; width: number; height: number };

export const COORD_SCALE = 1000;

/** Where the image content sits inside its container (object-fit: contain, centered). */
export function renderedImageRect(natural: Size, container: Size): Rect {
  if (natural.width <= 0 || natural.height <= 0 || container.width <= 0 || container.height <= 0) {
    return { left: 0, top: 0, width: 0, height: 0 };
  }
  const scale = Math.min(container.width / natural.width, container.height / natural.height);
  const width = natural.width * scale;
  const height = natural.height * scale;
  return { left: (container.width - width) / 2, top: (container.height - height) / 2, width, height };
}

/** Normalized box -> pixel box [top, left, bottom, right] in container coordinates. */
export function projectBox(box: Box2D, natural: Size, container: Size): Box2D {
  const img = renderedImageRect(natural, container);
  const clamp = (v: number) => Math.min(Math.max(v, 0), COORD_SCALE) / COORD_SCALE;
  const [ymin, xmin, ymax, xmax] = box.map(clamp);
  return [
    img.top + ymin * img.height,
    img.left + xmin * img.width,
    img.top + ymax * img.height,
    img.left + xmax * img.width,
  ];
}
