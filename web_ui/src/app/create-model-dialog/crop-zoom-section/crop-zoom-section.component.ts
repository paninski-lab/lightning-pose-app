import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  output,
  signal,
} from '@angular/core';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import {
  takeUntilDestroyed,
  toObservable,
  toSignal,
} from '@angular/core/rxjs-interop';
import {
  catchError,
  debounceTime,
  from,
  map,
  of,
  startWith,
  switchMap,
} from 'rxjs';
import _ from 'lodash';
import {
  canBeDetector,
  CropZoomConfig,
  ModelListResponseEntry,
} from '../../modelconf';
import { CropSizeSuggestion, SessionService } from '../../session.service';

/** Below this share of a keypoint's labels inside the crop, the section warns. */
const MIN_COVERAGE = 0.95;
const BOX_CONTROLS = ['boxMode', 'cropSize', 'cropRatio', 'thresh'] as const;
/** A failed or canceled pose model doesn't hold its detector's box (the server agrees). */
const RELEASES_BOX = new Set(['FAILED', 'CANCELED']);

/** The pose model whose box the detector's crops are made with, if any. */
function boxHolder(
  models: ModelListResponseEntry[],
  detector: string,
): ModelListResponseEntry | undefined {
  return models.find(
    (m) =>
      m.cropzoom_config?.detector === detector &&
      !RELEASES_BOX.has(m.status?.status ?? ''),
  );
}

/** Create Model: train on crops around the animal, found by a detector model (single-view). */
@Component({
  selector: 'app-crop-zoom-section',
  imports: [ReactiveFormsModule],
  templateUrl: './crop-zoom-section.component.html',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class CropZoomSectionComponent {
  /** The label file the model trains on (absolute path). */
  csvFile = input<string | null>(null);
  keypoints = input.required<string[]>();
  detectorChange = output<string>();

  private sessionService = inject(SessionService);
  protected models = signal<ModelListResponseEntry[]>([]);
  protected form = inject(FormBuilder).nonNullable.group({
    detector: '',
    boxMode: 'size' as 'size' | 'ratio',
    cropSize: [256, [Validators.required, Validators.min(1)]],
    cropRatio: [2, [Validators.required, Validators.min(1.01)]],
    thresh: [
      0.5,
      [Validators.required, Validators.min(0), Validators.max(0.99)],
    ],
  });
  /** Anchor keypoints; empty means all. */
  protected anchors = signal<string[]>([]);
  protected values = toSignal(
    this.form.valueChanges.pipe(
      startWith(null),
      map(() => this.form.getRawValue()),
    ),
    { initialValue: this.form.getRawValue() },
  );
  protected detectorOptions = computed(() =>
    this.models().filter(canBeDetector),
  );
  /** A pose model already on the chosen detector fixes the box (LP keeps one set of crops). */
  protected lockedBy = computed(
    () => boxHolder(this.models(), this.values().detector) ?? null,
  );
  protected sizeEdited = signal(false);
  protected suggestion = signal<CropSizeSuggestion | null>(null);
  protected lowCoverage = computed(() =>
    Object.entries(this.suggestion()?.coverage ?? {})
      .filter(([, share]) => share < MIN_COVERAGE)
      .map(([kp]) => kp),
  );

  /** The setting to save as cropzoom.yaml, or null for an ordinary model. */
  readonly config = computed((): CropZoomConfig | null => {
    const v = this.values();
    if (!v.detector) return null;
    const ratio = v.boxMode === 'ratio';
    return {
      detector: v.detector,
      crop_size: ratio ? null : Number(v.cropSize),
      crop_ratio: ratio ? Number(v.cropRatio) : null,
      anchor_keypoints: this.anchors(),
      detector_confidence_thresh: Number(v.thresh),
    };
  });

  /** Why the setting can't be used, or ''. */
  readonly invalidReason = computed(() => {
    this.values();
    if (!this.config()) return '';
    if (this.form.invalid) return 'Check the crop and zoom settings.';
    // LP sizes a ratio box from the anchors' spread, which one point doesn't have.
    if (this.values().boxMode === 'ratio' && this.anchors().length === 1)
      return 'A ratio box needs at least two anchor keypoints.';
    return '';
  });

  private suggestRequest = computed(
    () => {
      const v = this.values();
      const csvFile = this.csvFile();
      if (!v.detector || v.boxMode !== 'size' || !csvFile) return null;
      const typed = this.sizeEdited() || !!this.lockedBy();
      return {
        csvFile,
        anchorKeypoints: this.anchors(),
        cropSize: typed ? Number(v.cropSize) : null,
      };
    },
    { equal: _.isEqual },
  );

  constructor() {
    void this.sessionService
      .listModels()
      .then((r) => this.models.set(r.models));
    this.form.controls.detector.valueChanges
      .pipe(takeUntilDestroyed())
      .subscribe((detector) => this.onDetector(detector));
    toObservable(this.suggestRequest)
      .pipe(
        debounceTime(300),
        switchMap((req) =>
          req
            ? from(this.sessionService.suggestCropSize(req)).pipe(
                catchError(() => of(null)),
              )
            : of(null),
        ),
        takeUntilDestroyed(),
      )
      .subscribe((s) => {
        this.suggestion.set(s);
        const size = s?.suggested_crop_size;
        if (size && !this.sizeEdited() && !this.lockedBy()) {
          this.form.controls.cropSize.setValue(size);
        }
      });
  }

  /** Fill in and lock the box a detector already has, or free it. */
  private onDetector(detector: string) {
    const locked = boxHolder(this.models(), detector)?.cropzoom_config;
    this.sizeEdited.set(false);
    this.suggestion.set(null);
    this.anchors.set(locked?.anchor_keypoints ?? []);
    this.form.patchValue({
      boxMode: locked?.crop_ratio != null ? 'ratio' : 'size',
      cropSize: locked?.crop_size ?? 256,
      cropRatio: locked?.crop_ratio ?? 2,
      thresh: locked?.detector_confidence_thresh ?? 0.5,
    });
    for (const name of BOX_CONTROLS) {
      if (locked) this.form.controls[name].disable();
      else this.form.controls[name].enable();
    }
    this.detectorChange.emit(detector);
  }

  protected isAnchor(kp: string): boolean {
    return this.anchors().length === 0 || this.anchors().includes(kp);
  }

  protected toggleAnchor(kp: string, checked: boolean) {
    const current = this.anchors().length ? this.anchors() : this.keypoints();
    const next = this.keypoints().filter((k) =>
      k === kp ? checked : current.includes(k),
    );
    this.anchors.set(next.length === this.keypoints().length ? [] : next);
  }
}
