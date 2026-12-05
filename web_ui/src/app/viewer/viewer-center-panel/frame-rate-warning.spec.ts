import { frameRateMismatchWarning } from './frame-rate-warning';

describe('frameRateMismatchWarning', () => {
  it('names each view and its rate when the rates differ', () => {
    const warning = frameRateMismatchWarning(
      new Map([
        ['top', 30000 / 1001],
        ['side', 30],
      ]),
    );
    expect(warning).toContain('top 29.97 fps');
    expect(warning).toContain('side 30 fps');
  });

  it('is null when every view has the same rate, or there is one view', () => {
    expect(
      frameRateMismatchWarning(
        new Map([
          ['top', 30000 / 1001],
          ['side', 30000 / 1001],
        ]),
      ),
    ).toBeNull();
    expect(frameRateMismatchWarning(new Map([['top', 30]]))).toBeNull();
  });

  it('is null for the same rate muxed with a different time base', () => {
    // ffprobe's avg_frame_rate of a 29.97 fps MP4 with a millisecond time base.
    expect(
      frameRateMismatchWarning(
        new Map([
          ['top', 30000 / 1001],
          ['side', 1798000 / 59993],
        ]),
      ),
    ).toBeNull();
  });
});
