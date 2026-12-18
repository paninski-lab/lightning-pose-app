import {
  computed,
  effect,
  Injectable,
  Signal,
  signal,
  untracked,
} from '@angular/core';
import { VideoTileComponent } from './video-tile/video-tile.component';
import {
  animationFrameScheduler,
  BehaviorSubject,
  map,
  Subscription,
  timer,
} from 'rxjs';
import { toSignal } from '@angular/core/rxjs-interop';
import {
  frameAtTime,
  frameSeekTime,
  frameStartTime,
  lastFrameIndex,
} from './frame-time';

/** Slowest → fastest. Nothing faster than real time. */
export const PLAYBACK_RATES = [0.0625, 0.125, 0.25, 0.5, 1] as const;
export type PlaybackRate = (typeof PLAYBACK_RATES)[number];

export const PLAYBACK_RATE_OPTIONS: { rate: PlaybackRate; label: string }[] = [
  { rate: 1, label: '1x' },
  { rate: 0.5, label: '1/2x' },
  { rate: 0.25, label: '1/4x' },
  { rate: 0.125, label: '1/8x' },
  { rate: 0.0625, label: '1/16x' },
];

/**
 * Monolith for controlling multiple video players and the time slider component.
 *
 * Seeking: Current time changes flow to subcomponents.
 * Regular playback: One video player controls the current time, syncs to the rest which are paused.
 */
@Injectable()
export class VideoPlayerState {
  currentTime = new BehaviorSubject<number>(0);
  isPlaying = new BehaviorSubject<boolean>(false);

  currentTimeSignal: Signal<number>;
  currentFrameSignal: Signal<number>;
  isPlayingSignal: Signal<boolean>;
  lastFrameSignal: Signal<number>;

  duration = signal<number>(0);
  fps = signal<number>(30);
  playbackRate = signal<PlaybackRate>(1);

  private videoPlayers: VideoTileComponent[] = [];

  // during playback, the video frame (or animation frame) sync of currentTime.
  private syncSubscription: Subscription | null = null;
  /** Time playback last published; a different `currentTime` on pause means something else set it. */
  private lastPlaybackTime: number | null = null;
  /** Time of the last frame `requestVideoFrameCallback` presented in this playback. */
  private presentedPlaybackTime: number | null = null;

  /** Latest frame requested by step/jump while a video seek is in flight. */
  private pendingFrame: number | null = null;
  private seeking = false;
  private seekedListener: (() => void) | null = null;
  private seekTimeout: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    this.isPlayingSignal = toSignal(this.isPlaying, { requireSync: true });
    this.currentTimeSignal = toSignal(this.currentTime, { requireSync: true });
    this.currentFrameSignal = computed(() =>
      frameAtTime(this.currentTimeSignal(), this.fps()),
    );
    this.lastFrameSignal = computed(() =>
      lastFrameIndex(this.duration(), this.fps()),
    );

    // Setup play, pause, seek handling.

    effect(() => {
      // When isPlaying changes...
      const isPlaying = this.isPlayingSignal();
      untracked(() => {
        if (isPlaying) {
          this.onPlay();
        } else {
          this.onPause();
        }
      });
    });

    effect(() => {
      // When current time changes, while isPlaying is false...
      this.currentTimeSignal();

      untracked(() => {
        if (!this.isPlayingSignal()) {
          this.onSeek();
        }
      });
    });

    effect(() => {
      const rate = this.playbackRate();
      untracked(() => this.applyPlaybackRateToPlayers(rate));
    });
  }

  reset() {
    this.clearSeekWait();
    this.isPlaying.next(false);
    this.currentTime.next(0);
    this.duration.set(0);
    this.playbackRate.set(1);
  }

  registerVideoPlayer(videoPlayer: VideoTileComponent) {
    this.videoPlayers.push(videoPlayer);
    this.applyPlaybackRateToPlayers(this.playbackRate());
  }

  unregisterVideoPlayer(videoPlayer: VideoTileComponent) {
    const i = this.videoPlayers.indexOf(videoPlayer);
    if (i === 0) this.clearSeekWait();
    this.videoPlayers.splice(i, 1);
  }

  toggleIsPlaying() {
    if (this.duration() <= 0) return;
    if (this.isPlaying.value) {
      // Stop the videos and the sync on the click or key press itself. The
      // isPlaying effect runs a refresh or more later, and the videos played
      // on until then, so the counter moved past the frame you paused on.
      this.stopSyncObservable();
      this.videoPlayers.forEach((videoPlayer) => {
        videoPlayer.videoElement?.nativeElement.pause();
      });
    }
    this.isPlaying.next(!this.isPlaying.value);
  }

  stepFrame(delta: number) {
    if (!this.canSeek()) return;
    const base =
      this.pendingFrame != null
        ? this.pendingFrame
        : this.currentFrameSignal();
    const nextFrame = Math.min(
      Math.max(base + delta, 0),
      this.lastFrameSignal(),
    );
    this.seekToFrame(nextFrame);
  }

  seekToStart() {
    if (!this.canSeek()) return;
    this.seekToFrame(0);
  }

  seekToEnd() {
    if (!this.canSeek()) return;
    this.seekToFrame(this.lastFrameSignal());
  }

  setPlaybackRate(rate: number) {
    if (!isPlaybackRate(rate)) return;
    this.playbackRate.set(rate);
  }

  nudgePlaybackRate(direction: -1 | 1) {
    const index = PLAYBACK_RATES.indexOf(this.playbackRate());
    const nextIndex = Math.min(
      Math.max((index === -1 ? PLAYBACK_RATES.length - 1 : index) + direction, 0),
      PLAYBACK_RATES.length - 1,
    );
    this.playbackRate.set(PLAYBACK_RATES[nextIndex]);
  }

  applyPlaybackRateToElement(el: HTMLVideoElement | null | undefined) {
    if (!el) return;
    el.playbackRate = this.playbackRate();
  }

  private canSeek() {
    return this.duration() > 0 && this.fps() > 0;
  }

  private primaryVideo(): HTMLVideoElement | null {
    const el = this.videoPlayers[0]?.videoElement?.nativeElement as
      | HTMLVideoElement
      | undefined;
    return el ?? null;
  }

  /**
   * Pause and seek to a frame index, clamped to `[0, lastFrame]`.
   * Videos seek to the middle of the frame first; `currentTime` (keypoints,
   * frame readout) publishes the frame's start on `seeked` so the overlay
   * does not race ahead of the picture.
   * Key-hold steps coalesce the next seek target; each completed seek still
   * publishes so keypoints do not lag on an old frame.
   */
  seekToFrame(frame: number) {
    if (!this.canSeek()) return;
    const clamped = Math.min(Math.max(frame, 0), this.lastFrameSignal());
    this.pendingFrame = clamped;
    this.videoPlayers.forEach((videoPlayer) => {
      videoPlayer.videoElement?.nativeElement.pause();
    });
    this.isPlaying.next(false);
    const el = this.primaryVideo();
    if (!el) {
      this.commitDisplayedFrame(clamped);
      return;
    }
    if (this.seeking) return;
    this.beginSeek(el, clamped);
  }

  private beginSeek(el: HTMLVideoElement, frame: number) {
    this.clearSeekWait();
    this.seeking = true;
    const time = frameSeekTime(frame, this.fps());

    const finish = () => {
      this.clearSeekWait();
      const pending = this.pendingFrame;
      this.commitDisplayedFrame(frame);
      if (pending != null && pending !== frame) {
        this.pendingFrame = pending;
        this.beginSeek(el, pending);
      }
    };

    if (Math.abs(el.currentTime - time) < 1e-4) {
      finish();
      return;
    }

    this.seekedListener = finish;
    el.addEventListener('seeked', finish);
    this.seekTimeout = setTimeout(finish, 500);
    this.videoPlayers.forEach((videoPlayer) => {
      const video = videoPlayer.videoElement?.nativeElement as
        | HTMLVideoElement
        | undefined;
      if (video) video.currentTime = time;
    });
  }

  private commitDisplayedFrame(frame: number) {
    this.pendingFrame = null;
    const time = frameStartTime(frame, this.fps());
    this.currentTime.next(Math.min(Math.max(time, 0), this.duration()));
  }

  private clearSeekWait() {
    const el = this.primaryVideo();
    if (el && this.seekedListener) {
      el.removeEventListener('seeked', this.seekedListener);
    }
    if (this.seekTimeout != null) {
      clearTimeout(this.seekTimeout);
      this.seekTimeout = null;
    }
    this.seekedListener = null;
    this.seeking = false;
  }

  private applyPlaybackRateToPlayers(rate: PlaybackRate) {
    this.videoPlayers.forEach((videoPlayer) => {
      const el = videoPlayer.videoElement?.nativeElement as
        | HTMLVideoElement
        | undefined;
      if (el) {
        el.playbackRate = rate;
      }
    });
  }

  private onPlay() {
    // Start every video from the same time, the middle of the current frame,
    // so views play in step. Skip a seek where a video is already there.
    const start = frameSeekTime(this.currentFrameSignal(), this.fps());
    this.videoPlayers.forEach((videoPlayer) => {
      const el = videoPlayer.videoElement?.nativeElement;
      if (el) {
        if (Math.abs(el.currentTime - start) > 1e-4) el.currentTime = start;
        el.playbackRate = this.playbackRate();
      }
    });
    // Until the sync publishes, the time playback started from counts as
    // its own (a hidden tab may never run requestAnimationFrame).
    this.lastPlaybackTime = this.currentTime.value;
    this.presentedPlaybackTime = null;
    // Call play on all video elements.
    // Hope they stay in sync.
    this.videoPlayers.forEach((videoPlayer) => {
      videoPlayer.videoElement?.nativeElement.play();
    });
    this.startSyncObservable();
  }

  private onPause() {
    // Pause, then sync their currentTimestamp just
    // in case there was any drift.
    this.stopSyncObservable();
    this.videoPlayers.forEach((videoPlayer) => {
      videoPlayer.videoElement?.nativeElement.pause();
    });
    // A frame-step may already be seeking to a new time; don't yank
    // the videos back to the last displayed timestamp.
    if (this.pendingFrame != null) return;
    // Playback can stop anywhere inside a frame. Settle on the frame the
    // primary video shows and seek every video to its middle, so the
    // counter, overlay and picture agree (#225). If something else set the
    // time when it paused (the slider), go there instead.
    // With requestVideoFrameCallback, stay on the frame that was presented:
    // the counter and overlay showed it, and `currentTime` can be 1-2 frames
    // behind it (#235). Without it, or before any frame was presented, use
    // the video's time.
    const stoppedByPlayback = this.currentTime.value === this.lastPlaybackTime;
    const presentedTime = this.presentedPlaybackTime;
    this.lastPlaybackTime = null;
    this.presentedPlaybackTime = null;
    const time = !stoppedByPlayback
      ? this.currentTime.value
      : (presentedTime ??
        this.primaryVideo()?.currentTime ??
        this.currentTime.value);
    this.seekToFrame(frameAtTime(time, this.fps()));
  }

  /** Seek `el` to the middle of `frame` unless it already shows that frame. */
  private showFrame(el: HTMLVideoElement, frame: number) {
    const fps = this.fps();
    if (frameAtTime(el.currentTime, fps) === frame) return;
    el.currentTime = frameSeekTime(frame, fps);
  }

  private onSeek() {
    // only called while players are paused.
    if (this.seeking || this.pendingFrame != null) return;

    // show the current frame in all paused elements
    const frame = this.currentFrameSignal();
    this.videoPlayers.forEach((videoPlayer) => {
      const el = videoPlayer.videoElement?.nativeElement;
      if (!el) return;
      this.showFrame(el, frame);
    });
  }

  /**
   * During playback, publish the time of the frame the primary video shows.
   *
   * `requestVideoFrameCallback` runs as each video frame goes to the screen,
   * and its `mediaTime` is that frame's time, so the overlay draws the frame
   * the picture shows, in the same screen refresh. Polling `currentTime` on
   * `requestAnimationFrame` (the fallback, for a browser without it) read a
   * time 1-2 frames behind the picture, and the overlay was then drawn a
   * refresh later still (#235).
   */
  private startSyncObservable() {
    if (this.videoPlayers.length === 0) return;
    const primaryPlayer = this.videoPlayers[0];
    const el = this.primaryVideo();
    if (el && typeof el.requestVideoFrameCallback === 'function') {
      this.startVideoFrameSync(el);
      return;
    }

    // Sync `currentTime` with `requestAnimationFrame`
    this.syncSubscription = timer(0, 0, animationFrameScheduler)
      .pipe(
        map(() => {
          const el = primaryPlayer.videoElement?.nativeElement;
          return el ? el.currentTime : null;
        }),
      )
      .subscribe((time) => {
        if (time !== null) this.publishPlaybackTime(time);
      });
  }

  private startVideoFrameSync(el: HTMLVideoElement) {
    let handle = 0;
    const onFrame: VideoFrameRequestCallback = (_now, metadata) => {
      handle = el.requestVideoFrameCallback(onFrame);
      this.presentedPlaybackTime = metadata.mediaTime;
      this.publishPlaybackTime(metadata.mediaTime);
    };
    handle = el.requestVideoFrameCallback(onFrame);
    this.syncSubscription = new Subscription(() =>
      el.cancelVideoFrameCallback(handle),
    );
  }

  private publishPlaybackTime(time: number) {
    this.lastPlaybackTime = time;
    this.currentTime.next(time);
  }

  private stopSyncObservable() {
    // Unsubscribe from the current sync subscription if it exists
    if (this.syncSubscription) {
      this.syncSubscription.unsubscribe();
      this.syncSubscription = null;
    }
  }
}

function isPlaybackRate(rate: number): rate is PlaybackRate {
  return (PLAYBACK_RATES as readonly number[]).includes(rate);
}
