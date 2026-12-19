import { ComponentFixture, TestBed } from '@angular/core/testing';
import { VideoPlayerControlsComponent } from './video-player-controls.component';
import { VideoPlayerState } from '../video-player-state';

describe('VideoPlayerControlsComponent', () => {
  let fixture: ComponentFixture<VideoPlayerControlsComponent>;
  let state: VideoPlayerState;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [VideoPlayerControlsComponent],
      providers: [VideoPlayerState],
    }).compileComponents();

    state = TestBed.inject(VideoPlayerState);
    state.duration.set(10);
    state.fps.set(30);
    fixture = TestBed.createComponent(VideoPlayerControlsComponent);
    fixture.detectChanges();
  });

  it('shows frame 0, time 0.00 and the duration on load', () => {
    expect(frameInput().value).toBe('0');
    expect(timeInput().value).toBe('0.00');
    expect(fixture.nativeElement.textContent).toContain('/ 10.00 s');
    expect(
      fixture.nativeElement.querySelector('[aria-label="Playback help"]'),
    ).toBeTruthy();
  });

  it('handles Space, arrows, and Shift+arrows from the document', () => {
    document.dispatchEvent(
      new KeyboardEvent('keydown', { key: ' ', bubbles: true, cancelable: true }),
    );
    expect(state.isPlaying.value).toBeTrue();

    document.dispatchEvent(
      new KeyboardEvent('keydown', {
        key: 'ArrowRight',
        bubbles: true,
        cancelable: true,
      }),
    );
    expect(state.isPlaying.value).toBeFalse();
    expect(state.currentFrameSignal()).toBe(1);

    document.dispatchEvent(
      new KeyboardEvent('keydown', {
        key: 'ArrowRight',
        shiftKey: true,
        bubbles: true,
        cancelable: true,
      }),
    );
    expect(state.currentFrameSignal()).toBe(11);
  });

  it('toggles play with Space even when a button is focused', () => {
    const button = document.createElement('button');
    document.body.appendChild(button);
    button.focus();
    button.dispatchEvent(
      new KeyboardEvent('keydown', { key: ' ', bubbles: true, cancelable: true }),
    );
    expect(state.isPlaying.value).toBeTrue();
    button.remove();
  });

  it('Shift+clicks the frame buttons in steps of 10', () => {
    const next = fixture.nativeElement.querySelector(
      '[aria-label="Next frame"]',
    ) as HTMLButtonElement;
    next.dispatchEvent(
      new MouseEvent('click', { bubbles: true, shiftKey: true, cancelable: true }),
    );
    expect(state.currentFrameSignal()).toBe(10);

    const prev = fixture.nativeElement.querySelector(
      '[aria-label="Previous frame"]',
    ) as HTMLButtonElement;
    prev.dispatchEvent(
      new MouseEvent('click', { bubbles: true, shiftKey: true, cancelable: true }),
    );
    expect(state.currentFrameSignal()).toBe(0);
  });

  function seekSlider(): HTMLInputElement {
    return fixture.nativeElement.querySelector(
      '[aria-label="Seek"]',
    ) as HTMLInputElement;
  }

  function frameInput(): HTMLInputElement {
    return fixture.nativeElement.querySelector(
      '[aria-label="Frame"]',
    ) as HTMLInputElement;
  }

  function timeInput(): HTMLInputElement {
    return fixture.nativeElement.querySelector(
      '[aria-label="Time"]',
    ) as HTMLInputElement;
  }

  function commitField(input: HTMLInputElement, value: string) {
    input.value = value;
    input.dispatchEvent(new FocusEvent('blur'));
    fixture.detectChanges();
  }

  it('sets slider max to last-frame time, not duration', () => {
    const max = Number(seekSlider().max);
    expect(max).toBeCloseTo(299 / 30, 6);
    expect(max).toBeLessThan(state.duration());
  });

  it('commits the native max on change even if currentTime lagged', () => {
    state.currentTime.next(5);
    fixture.detectChanges();
    const slider = seekSlider();
    slider.value = slider.max;
    slider.dispatchEvent(new Event('change'));
    expect(state.currentFrameSignal()).toBe(299);
    expect(state.isPlaying.value).toBeFalse();
  });

  it('commits the native min on change', () => {
    state.currentTime.next(5);
    const slider = seekSlider();
    slider.value = '0';
    slider.dispatchEvent(new Event('change'));
    expect(state.currentFrameSignal()).toBe(0);
  });

  it('a burst of input then change at max lands on the last frame', () => {
    const controls = fixture.componentInstance;
    controls.onSliderInput('1');
    controls.onSliderInput('5');
    controls.onSliderInput('8');
    controls.onSliderChange(String(299 / 30));
    expect(state.currentFrameSignal()).toBe(299);
  });

  it('blurs the seek slider on change so arrows are not captured', () => {
    const slider = seekSlider();
    slider.focus();
    expect(document.activeElement).toBe(slider);
    slider.value = slider.max;
    slider.dispatchEvent(new Event('change'));
    expect(document.activeElement).not.toBe(slider);
  });

  it('emits extractFrame on a', () => {
    let emitted = 0;
    fixture.componentInstance.extractFrame.subscribe(() => {
      emitted += 1;
    });
    document.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'a', bubbles: true, cancelable: true }),
    );
    expect(emitted).toBe(1);
  });

  it('has no a shortcut or its help line when frames cannot be extracted (inference only)', () => {
    fixture.componentRef.setInput('canExtractFrames', false);
    fixture.detectChanges();
    let emitted = 0;
    fixture.componentInstance.extractFrame.subscribe(() => {
      emitted += 1;
    });
    document.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'a', bubbles: true, cancelable: true }),
    );
    expect(emitted).toBe(0);
    expect(fixture.nativeElement.textContent).not.toContain('Add current frame');
  });

  it('floors a typed frame and clamps to the last frame', () => {
    commitField(frameInput(), '128.9');
    expect(state.currentFrameSignal()).toBe(128);

    commitField(frameInput(), '10000');
    expect(state.currentFrameSignal()).toBe(299);
  });

  it('leaves the frame unchanged when the entry is empty', () => {
    state.currentTime.next(5);
    fixture.detectChanges();
    const before = state.currentFrameSignal();
    commitField(frameInput(), '  ');
    expect(state.currentFrameSignal()).toBe(before);
  });

  it('goes to the frame that shows a typed time, and clamps', () => {
    // Frame 37 starts at 1.2333 s and shows as 1.23; 1.234 rounds to 1.23.
    commitField(timeInput(), '1.234');
    expect(state.currentFrameSignal()).toBe(37);
    expect(timeInput().value).toBe('1.23');

    // No frame shows 1.22: frame 36 is on screen then (1.200 to 1.233 s).
    commitField(timeInput(), '1.22');
    expect(state.currentFrameSignal()).toBe(36);

    commitField(timeInput(), '-1');
    expect(state.currentFrameSignal()).toBe(0);

    commitField(timeInput(), '99');
    expect(state.currentFrameSignal()).toBe(299);
  });

  it('committing the shown time stays on the same frame (30, 29.97, 59.94 fps)', () => {
    for (const fps of [30, 30000 / 1001, 60000 / 1001]) {
      state.duration.set(100);
      state.fps.set(fps);
      for (let frame = 0; frame < 600; frame += 1) {
        state.seekToFrame(frame);
        fixture.detectChanges();
        const input = timeInput();
        const shown = input.value;
        input.dispatchEvent(new FocusEvent('focus'));
        commitField(input, shown);
        if (state.currentFrameSignal() !== frame) {
          fail(`${fps} fps: frame ${frame} shown as ${shown} committed to ${state.currentFrameSignal()}`);
          return;
        }
      }
    }
  });

  it('Escape restores the previous frame readout', () => {
    state.seekToFrame(10);
    fixture.detectChanges();
    const input = frameInput();
    input.focus();
    input.value = '50';
    input.dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }),
    );
    fixture.detectChanges();
    expect(state.currentFrameSignal()).toBe(10);
    expect(input.value).toBe('10');
  });
});
