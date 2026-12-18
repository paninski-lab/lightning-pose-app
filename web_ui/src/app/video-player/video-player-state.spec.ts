import { TestBed } from '@angular/core/testing';
import { VideoPlayerState } from './video-player-state';

describe('VideoPlayerState', () => {
  let state: VideoPlayerState;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [VideoPlayerState],
    });
    state = TestBed.inject(VideoPlayerState);
    state.duration.set(10);
    state.fps.set(30);
  });

  function loadClip(duration = 10, fps = 30) {
    state.duration.set(duration);
    state.fps.set(fps);
  }

  it('steps forward and back by one frame', () => {
    state.stepFrame(1);
    expect(state.currentFrameSignal()).toBe(1);
    expect(state.currentTime.value).toBeCloseTo(1 / 30, 6);

    state.stepFrame(-1);
    expect(state.currentFrameSignal()).toBe(0);
    expect(state.currentTime.value).toBe(0);
  });

  it('clamps single-frame steps at 0 and last frame', () => {
    state.stepFrame(-1);
    expect(state.currentFrameSignal()).toBe(0);

    state.seekToEnd();
    expect(state.currentFrameSignal()).toBe(299);
    state.stepFrame(1);
    expect(state.currentFrameSignal()).toBe(299);
  });

  it('steps 10 frames and clamps at the ends', () => {
    state.stepFrame(10);
    expect(state.currentFrameSignal()).toBe(10);

    state.stepFrame(-10);
    expect(state.currentFrameSignal()).toBe(0);

    state.stepFrame(-10);
    expect(state.currentFrameSignal()).toBe(0);

    state.currentTime.next(295 / 30);
    state.stepFrame(10);
    expect(state.currentFrameSignal()).toBe(299);
  });

  it('seeks to start and end', () => {
    state.stepFrame(10);
    state.seekToStart();
    expect(state.currentTime.value).toBe(0);
    expect(state.isPlaying.value).toBeFalse();

    state.seekToEnd();
    expect(state.currentFrameSignal()).toBe(299);
    expect(state.currentTime.value).toBeCloseTo(299 / 30, 6);
    expect(state.isPlaying.value).toBeFalse();
  });

  it('seekToFrame clamps below 0 and above the last frame', () => {
    state.seekToFrame(10000);
    expect(state.currentFrameSignal()).toBe(299);
    state.seekToFrame(-3);
    expect(state.currentFrameSignal()).toBe(0);
  });

  it('pauses when stepping while playing', () => {
    state.isPlaying.next(true);
    state.stepFrame(1);
    expect(state.isPlaying.value).toBeFalse();
    expect(state.currentFrameSignal()).toBe(1);
  });

  it('nudges playback rate and clamps at 1/16 and 1', () => {
    expect(state.playbackRate()).toBe(1);
    state.nudgePlaybackRate(1);
    expect(state.playbackRate()).toBe(1);

    state.nudgePlaybackRate(-1);
    expect(state.playbackRate()).toBe(0.5);
    state.nudgePlaybackRate(-1);
    expect(state.playbackRate()).toBe(0.25);
    state.nudgePlaybackRate(-1);
    expect(state.playbackRate()).toBe(0.125);
    state.nudgePlaybackRate(-1);
    expect(state.playbackRate()).toBe(0.0625);
    state.nudgePlaybackRate(-1);
    expect(state.playbackRate()).toBe(0.0625);

    state.nudgePlaybackRate(1);
    expect(state.playbackRate()).toBe(0.125);
    state.nudgePlaybackRate(1);
    expect(state.playbackRate()).toBe(0.25);
  });

  it('ignores unknown playback rates', () => {
    state.setPlaybackRate(2);
    expect(state.playbackRate()).toBe(1);
    state.setPlaybackRate(0.5);
    expect(state.playbackRate()).toBe(0.5);
  });

  it('reset restores time, duration, pause, and 1x rate', () => {
    state.stepFrame(10);
    state.setPlaybackRate(0.25);
    state.isPlaying.next(true);
    state.reset();

    expect(state.currentTime.value).toBe(0);
    expect(state.duration()).toBe(0);
    expect(state.isPlaying.value).toBeFalse();
    expect(state.playbackRate()).toBe(1);
  });

  it('does not seek or play without a loaded video', () => {
    state.reset();
    state.stepFrame(1);
    state.seekToEnd();
    state.toggleIsPlaying();
    expect(state.currentTime.value).toBe(0);
    expect(state.isPlaying.value).toBeFalse();
  });

  it('toggleIsPlaying flips play state when a video is loaded', () => {
    loadClip();
    state.toggleIsPlaying();
    expect(state.isPlaying.value).toBeTrue();
    state.toggleIsPlaying();
    expect(state.isPlaying.value).toBeFalse();
  });

  it('does not update displayed frame until the primary video seeked', () => {
    const { el, player } = mockVideoPlayer();
    state.registerVideoPlayer(player);

    state.stepFrame(1);
    expect(state.currentFrameSignal()).toBe(0);
    expect(el.currentTime).toBeCloseTo(1.5 / 30, 6);

    el.fireSeeked();
    expect(state.currentFrameSignal()).toBe(1);
  });

  it('coalesces rapid steps but still publishes each completed seek', () => {
    const { el, player } = mockVideoPlayer();
    state.registerVideoPlayer(player);

    state.stepFrame(1);
    state.stepFrame(1);
    state.stepFrame(1);
    expect(state.currentFrameSignal()).toBe(0);

    el.fireSeeked();
    expect(state.currentFrameSignal()).toBe(1);
    expect(el.currentTime).toBeCloseTo(3.5 / 30, 6);

    el.fireSeeked();
    expect(state.currentFrameSignal()).toBe(3);
  });
  describe('frame accuracy (#222, #225)', () => {
    const NTSC = 30000 / 1001;

    it('seeks a 29.97 fps video to the middle of the requested frame', () => {
      loadClip(120, NTSC);
      const { el, player } = mockVideoPlayer();
      state.registerVideoPlayer(player);

      for (const frame of [1, 100, 1000, 1500, 2900]) {
        state.seekToFrame(frame);
        expect(el.currentTime * NTSC).toBeCloseTo(frame + 0.5, 6);
        el.fireSeeked();
        expect(state.currentFrameSignal()).toBe(frame);
      }
    });

    it('keeps the video mid-frame after the seek is published', () => {
      loadClip(120, NTSC);
      const { el, player } = mockVideoPlayer();
      state.registerVideoPlayer(player);

      state.seekToFrame(1500);
      el.fireSeeked();
      TestBed.tick();
      expect(el.currentTime * NTSC).toBeCloseTo(1500.5, 6);
      expect(state.currentFrameSignal()).toBe(1500);
    });

    it('counts the frame on screen, not the nearest frame, while playing', () => {
      // Frame n is on screen from n / fps until (n + 1) / fps.
      state.currentTime.next(63.6 / 30);
      expect(state.currentFrameSignal()).toBe(63);
      state.currentTime.next(64 / 30);
      expect(state.currentFrameSignal()).toBe(64);
      // A time a hair below a frame start (float error) is that frame.
      state.currentTime.next((1500 * 1001) / 30000 - 1e-9);
      loadClip(120, NTSC);
      expect(state.currentFrameSignal()).toBe(1500);
    });

    it('pausing in the second half of a frame keeps counter and picture together', () => {
      const { el, player } = mockVideoPlayer();
      state.registerVideoPlayer(player);
      state.isPlaying.next(true);
      TestBed.tick();

      // Playback reaches 2.1171 s: frame 63 of a 30 fps video is on screen.
      el.currentTime = 2.1171;
      state.currentTime.next(2.1171);
      state.isPlaying.next(false);
      TestBed.tick();

      expect(state.currentFrameSignal()).toBe(63);
      el.fireSeeked();
      TestBed.tick();
      expect(state.currentFrameSignal()).toBe(63);
      expect(el.currentTime * 30).toBeCloseTo(63.5, 6);
    });

    it('pausing before the first animation frame keeps the frame playback reached', () => {
      // A hidden tab can play without ever running requestAnimationFrame.
      const { el, player } = mockVideoPlayer();
      state.registerVideoPlayer(player);
      state.isPlaying.next(true);
      TestBed.tick();
      el.currentTime = 2.1171;
      state.isPlaying.next(false);
      TestBed.tick();
      el.fireSeeked();
      TestBed.tick();

      expect(state.currentFrameSignal()).toBe(63);
      expect(el.currentTime * 30).toBeCloseTo(63.5, 6);
    });

    it('play starts every video from the same mid-frame time', () => {
      const primary = mockVideoPlayer();
      const secondary = mockVideoPlayer();
      state.registerVideoPlayer(primary.player);
      state.registerVideoPlayer(secondary.player);
      state.currentTime.next(10 / 30);
      primary.el.currentTime = 10.5 / 30;
      // Inside frame 10, but not where the primary video is.
      secondary.el.currentTime = 10 / 30 + 0.001;

      state.isPlaying.next(true);
      TestBed.tick();

      expect(primary.el.currentTime * 30).toBeCloseTo(10.5, 6);
      expect(secondary.el.currentTime * 30).toBeCloseTo(10.5, 6);
    });

    it('a slider move that pauses playback goes to the slider frame', () => {
      const { el, player } = mockVideoPlayer();
      state.registerVideoPlayer(player);
      state.isPlaying.next(true);
      TestBed.tick();
      el.currentTime = 2.1171;

      // The slider pauses, then sets the time (VideoPlayerControlsComponent).
      state.isPlaying.next(false);
      state.currentTime.next(150 / 30);
      TestBed.tick();
      el.fireSeeked();
      TestBed.tick();

      expect(state.currentFrameSignal()).toBe(150);
      expect(el.currentTime * 30).toBeCloseTo(150.5, 6);
    });
  });

  describe('playback follows the presented frame (#235)', () => {
    it('publishes the frame requestVideoFrameCallback presents, not currentTime', () => {
      const { el, player } = mockVideoPlayer({ videoFrames: true });
      state.registerVideoPlayer(player);
      state.isPlaying.next(true);
      TestBed.tick();

      // The media clock reads frame 60; the browser presents frame 62.
      el.currentTime = 60.2 / 30;
      el.presentFrame(62 / 30);
      expect(state.currentFrameSignal()).toBe(62);

      el.presentFrame(63 / 30);
      expect(state.currentFrameSignal()).toBe(63);
    });

    it('stops following presented frames once paused', () => {
      const { el, player } = mockVideoPlayer({ videoFrames: true });
      state.registerVideoPlayer(player);
      state.isPlaying.next(true);
      TestBed.tick();
      el.currentTime = 40.5 / 30;
      el.presentFrame(40 / 30);

      state.isPlaying.next(false);
      TestBed.tick();
      el.fireSeeked();
      TestBed.tick();
      expect(el.pendingVideoFrameCallbacks()).toBe(0);

      el.presentFrame(90 / 30);
      expect(state.currentFrameSignal()).toBe(40);
    });

    it('pausing still settles counter, overlay and picture on one frame (#225)', () => {
      const { el, player } = mockVideoPlayer({ videoFrames: true });
      state.registerVideoPlayer(player);
      state.isPlaying.next(true);
      TestBed.tick();

      el.presentFrame(63 / 30);
      el.currentTime = 2.1171;
      state.isPlaying.next(false);
      TestBed.tick();
      el.fireSeeked();
      TestBed.tick();

      expect(state.currentFrameSignal()).toBe(63);
      expect(el.currentTime * 30).toBeCloseTo(63.5, 6);
    });

    it('pausing stays on the presented frame when currentTime is behind it', () => {
      const { el, player } = mockVideoPlayer({ videoFrames: true });
      state.registerVideoPlayer(player);
      state.isPlaying.next(true);
      TestBed.tick();

      // Counter, overlay and picture show frame 63; the media clock reads 61.6.
      el.presentFrame(63 / 30);
      el.currentTime = 61.6 / 30;
      state.isPlaying.next(false);
      TestBed.tick();
      el.fireSeeked();
      TestBed.tick();

      expect(state.currentFrameSignal()).toBe(63);
      expect(el.currentTime * 30).toBeCloseTo(63.5, 6);
    });

    it('the pause button stops the videos at once, on the frame shown', () => {
      const { el, player } = mockVideoPlayer({ videoFrames: true });
      const pause = spyOn(el, 'pause');
      state.registerVideoPlayer(player);
      state.toggleIsPlaying();
      TestBed.tick();
      el.presentFrame(63 / 30);
      el.currentTime = 63.4 / 30;

      state.toggleIsPlaying();
      // Before the isPlaying effect runs: paused, and no later frame counts.
      expect(pause).toHaveBeenCalled();
      el.presentFrame(64 / 30);
      expect(state.currentFrameSignal()).toBe(63);

      TestBed.tick();
      el.fireSeeked();
      TestBed.tick();
      expect(state.currentFrameSignal()).toBe(63);
    });

    it('pausing before any frame is presented settles on currentTime', () => {
      // A hidden tab can play without presenting frames.
      const { el, player } = mockVideoPlayer({ videoFrames: true });
      state.registerVideoPlayer(player);
      state.isPlaying.next(true);
      TestBed.tick();
      el.currentTime = 2.1171;
      state.isPlaying.next(false);
      TestBed.tick();
      el.fireSeeked();
      TestBed.tick();

      expect(state.currentFrameSignal()).toBe(63);
      expect(el.currentTime * 30).toBeCloseTo(63.5, 6);
    });

    it('polls currentTime each animation frame when requestVideoFrameCallback is missing', async () => {
      const { el, player } = mockVideoPlayer();
      state.registerVideoPlayer(player);
      state.isPlaying.next(true);
      TestBed.tick();

      el.currentTime = 75.2 / 30;
      await new Promise((resolve) => requestAnimationFrame(resolve));
      await new Promise((resolve) => requestAnimationFrame(resolve));
      expect(state.currentFrameSignal()).toBe(75);

      state.isPlaying.next(false);
      TestBed.tick();
    });
  });
});

function mockVideoPlayer({ videoFrames = false } = {}) {
  const listeners = new Map<string, Set<() => void>>();
  const el = {
    currentTime: 0,
    playbackRate: 1,
    pause() {},
    play: () => Promise.resolve(),
    addEventListener(type: string, fn: () => void) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type)!.add(fn);
    },
    removeEventListener(type: string, fn: () => void) {
      listeners.get(type)?.delete(fn);
    },
    fireSeeked() {
      [...(listeners.get('seeked') ?? [])].forEach((fn) => fn());
    },
  };
  // requestVideoFrameCallback, when asked for: presentFrame() runs the
  // callbacks waiting for the next frame, as the browser does.
  const frameCallbacks = new Map<number, VideoFrameRequestCallback>();
  let nextHandle = 1;
  const videoFrameApi = {
    requestVideoFrameCallback(fn: VideoFrameRequestCallback) {
      frameCallbacks.set(nextHandle, fn);
      return nextHandle++;
    },
    cancelVideoFrameCallback(handle: number) {
      frameCallbacks.delete(handle);
    },
  };
  const mock = Object.assign(el, videoFrames ? videoFrameApi : {}, {
    presentFrame(mediaTime: number) {
      const waiting = [...frameCallbacks.values()];
      frameCallbacks.clear();
      waiting.forEach((fn) =>
        fn(performance.now(), { mediaTime } as VideoFrameCallbackMetadata),
      );
    },
    pendingVideoFrameCallbacks: () => frameCallbacks.size,
  });
  return {
    el: mock,
    player: { videoElement: { nativeElement: mock } } as any,
  };
}
