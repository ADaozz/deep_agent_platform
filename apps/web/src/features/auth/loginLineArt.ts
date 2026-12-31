export const LINE_ART_PERIOD_MS = 26_000;

const CONTOURS = 58;
const SAMPLES = 72;
const TAU = Math.PI * 2;

export interface LinePointer {
  x: number;
  y: number;
  strength: number;
}

export function drawLoginLines(
  ctx: CanvasRenderingContext2D,
  width: number,
  height: number,
  phase: number,
  pointer: LinePointer,
) {
  const scale = Math.min(width, height) * 0.38;
  const centerX = width / 2 + scale * 0.034;
  const centerY = height / 2 - scale * 0.09;
  const radiusSquared = Math.min(230, scale * 0.8) ** 2;
  const drift = Math.sin(phase);
  const lift = Math.cos(phase);
  ctx.lineWidth = 0.88;
  ctx.strokeStyle = "rgba(25, 25, 25, 0.54)";

  for (let i = 0; i < CONTOURS; i++) {
    const layer = (2 * i) / (CONTOURS - 1) - 1;
    const tilt = layer * (0.9 + 0.105 * drift) - 0.38 + 0.15 * drift;
    const cosTilt = Math.cos(tilt);
    const sinTilt = Math.sin(tilt);
    let previousX = 0;
    let previousY = 0;
    ctx.beginPath();

    // Revisit the first two samples so the midpoint spline closes with a continuous tangent.
    for (let j = 0; j <= SAMPLES + 1; j++) {
      const t = ((j % SAMPLES) * TAU) / SAMPLES;
      const radius =
        0.79 +
        0.083 * Math.cos(3 * t + 0.4 + 0.38 * drift) +
        0.055 * Math.sin(2 * t + phase) +
        0.07 * Math.cos(2 * t + 2 * layer);
      const u = radius * Math.cos(t) + (0.125 + 0.042 * drift) * layer;
      const v =
        (0.54 + 0.105 * Math.sin(3 * t - layer + 0.44 * drift)) * Math.sin(t) +
        0.33 * layer +
        0.053 * lift * Math.cos(2 * t - layer);
      let x = centerX + scale * (u * cosTilt - v * sinTilt);
      let y = centerY + scale * (u * sinTilt + v * cosTilt);

      if (pointer.strength > 0.001) {
        const dx = x - pointer.x;
        const dy = y - pointer.y;
        const falloff = Math.max(0, 1 - (dx * dx + dy * dy) / radiusSquared);
        const weight = pointer.strength * falloff ** 3;
        x += (0.13 * dx - 0.06 * dy) * weight;
        y += (0.13 * dy + 0.06 * dx) * weight;
      }

      const midX = (previousX + x) / 2;
      const midY = (previousY + y) / 2;
      if (j === 1) ctx.moveTo(midX, midY);
      if (j > 1) ctx.quadraticCurveTo(previousX, previousY, midX, midY);
      previousX = x;
      previousY = y;
    }
    ctx.closePath();
    ctx.stroke();
  }
}
