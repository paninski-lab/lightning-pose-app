/**
 * Frame <-> time conversion for the Viewer. Every frame/time calculation goes
 * through here so the counter, the keypoint overlay, and the picture agree.
 *
 * Frame `n` is on screen from `n / fps` until `(n + 1) / fps`. `fps` is the
 * exact rate from ffprobe (29.97002997... for 30000/1001, not 30).
 */

/**
 * Fraction of a frame by which a time may fall short of a frame start and
 * still count as that frame. Covers float error and container timestamps
 * rounded to the millisecond (up to 0.03 of a frame at 60 fps).
 */
const FRAME_START_TOLERANCE = 0.05;

/** The frame on screen at `time` seconds. */
export function frameAtTime(time: number, fps: number): number {
  if (!(fps > 0) || !(time > 0)) return 0;
  return Math.max(0, Math.floor(time * fps + FRAME_START_TOLERANCE));
}

/**
 * The frame for a time typed or shown with `decimals` places: the frame whose
 * start shows as that text, else the frame on screen at `time`. The time
 * field shows a frame's start rounded (frame 37 at 30 fps is "1.23"), so
 * committing the shown text must land on the same frame.
 */
export function frameAtShownTime(
  time: number,
  fps: number,
  decimals: number,
): number {
  const frame = frameAtTime(time, fps);
  const shown = time.toFixed(decimals);
  if (frameStartTime(frame, fps).toFixed(decimals) === shown) return frame;
  if (frameStartTime(frame + 1, fps).toFixed(decimals) === shown) {
    return frame + 1;
  }
  return frame;
}

/** When `frame` starts. Shown in the time field and slider. */
export function frameStartTime(frame: number, fps: number): number {
  return fps > 0 ? frame / fps : 0;
}

/**
 * Where to seek a video element to show `frame`: its middle, so a decoder
 * that lands a little early or late still shows the right frame.
 */
export function frameSeekTime(frame: number, fps: number): number {
  return fps > 0 ? (frame + 0.5) / fps : 0;
}

/** Index of the last frame of a video `duration` seconds long. */
export function lastFrameIndex(duration: number, fps: number): number {
  if (!(fps > 0) || !(duration > 0)) return 0;
  return Math.max(0, Math.round(duration * fps) - 1);
}

/** A frame rate for display: 29.97002997 → "29.97", 30 → "30". */
export function formatFps(fps: number): string {
  return String(parseFloat(fps.toFixed(3)));
}
