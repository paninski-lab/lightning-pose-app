import { formatFps } from '../../video-player/frame-time';

/**
 * Warning for a session whose views have different frame rates, naming each
 * view's rate so a real mismatch (29.97 vs 30) is easy to tell apart. Null
 * when all views match.
 */
export function frameRateMismatchWarning(
  fpsByView: ReadonlyMap<string, number>,
): string | null {
  const rates = [...fpsByView.values()];
  if (rates.every((fps) => fps === rates[0])) return null;
  const listed = [...fpsByView]
    .map(([view, fps]) => `${view} ${formatFps(fps)} fps`)
    .join(', ');
  return `Warning: views have different frame rates (${listed}). Frames may not line up across views.`;
}
