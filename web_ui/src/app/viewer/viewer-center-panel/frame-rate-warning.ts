import { formatFps } from '../../video-player/frame-time';

/**
 * Rates closer than this (relative) count as the same. ffprobe's average rate of
 * one 29.97 fps recording differs in the 5th decimal with the file's time base
 * (30000/1001 vs 1798000/59993, 4e-6 apart); 29.97 vs 30 is 1e-3 apart.
 */
const SAME_RATE_TOLERANCE = 1e-4;

function sameRate(a: number, b: number): boolean {
  return Math.abs(a - b) <= SAME_RATE_TOLERANCE * Math.max(a, b);
}

/**
 * Warning for a session whose views have different frame rates, naming each
 * view's rate so a real mismatch (29.97 vs 30) is easy to tell apart. Null
 * when all views match.
 */
export function frameRateMismatchWarning(
  fpsByView: ReadonlyMap<string, number>,
): string | null {
  const rates = [...fpsByView.values()];
  if (rates.every((fps) => sameRate(fps, rates[0]))) return null;
  const listed = [...fpsByView]
    .map(([view, fps]) => `${view} ${formatFps(fps)} fps`)
    .join(', ');
  return `Warning: views have different frame rates (${listed}). Frames may not line up across views.`;
}
