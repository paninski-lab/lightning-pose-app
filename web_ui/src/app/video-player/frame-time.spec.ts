import { frameAtTime, frameSeekTime, lastFrameIndex } from './frame-time';

describe('frame-time', () => {
  it('names the frame on screen at a time, not the nearest frame', () => {
    expect(frameAtTime(2.1171, 30)).toBe(63);
    expect(frameAtTime(64 / 30, 30)).toBe(64);
  });

  it('counts a millisecond-rounded frame start as that frame at 59.94 fps', () => {
    const fps = 60000 / 1001;
    // Frame 7 starts at 116.783 ms; a container in ms stores 116 or 117 ms.
    expect(frameAtTime(0.116, fps)).toBe(7);
    expect(frameAtTime(0.117, fps)).toBe(7);
    // 115 ms is still inside frame 6.
    expect(frameAtTime(0.115, fps)).toBe(6);
  });

  it('seeks 29.97 fps frames to their middle', () => {
    const fps = 30000 / 1001;
    expect(frameAtTime(frameSeekTime(1500, fps), fps)).toBe(1500);
    expect(frameSeekTime(1500, fps)).toBeCloseTo((1500.5 * 1001) / 30000, 9);
  });

  it('finds the last frame of a 29.97 fps video', () => {
    expect(lastFrameIndex((3000 * 1001) / 30000, 30000 / 1001)).toBe(2999);
    expect(lastFrameIndex(0, 30)).toBe(0);
  });
});
