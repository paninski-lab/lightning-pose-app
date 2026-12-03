import {
  ChangeDetectionStrategy,
  ChangeDetectorRef,
  Component,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
} from '@angular/core';
import {
  FormGroup,
  FormsModule,
  NonNullableFormBuilder,
  ReactiveFormsModule,
  Validators,
} from '@angular/forms';
import {
  backbones,
  canBeDetector,
  CropSizeSuggestion,
  CropZoomConfig,
  DEFAULT_DETECTOR_CONFIDENCE_THRESH,
  DeepPartial,
  HeatmapLossType,
  isUnsupervised,
  LOW_DETECTOR_CONFIDENCE,
  MIN_CROP_COVERAGE,
  ModelConfig,
  ModelRecommendation,
  ModelListResponseEntry,
  ModelType,
  poseModelsOnDetector,
  TrainingConfig,
  validMvBackbones,
  validMvModelTypes,
} from '../modelconf';
import { JsonPipe, NgTemplateOutlet } from '@angular/common';
import { SessionService } from '../session.service';
import _ from 'lodash';
import { stringify as yamlStringify } from 'yaml';
import { HighlightDirective } from '../highlight.directive';
import { ProjectInfoService } from '../project-info.service';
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
import {
  fileNameValidator,
  mustBeInOptionsList,
  sumToOneValidator,
} from '../utils/validators';
import { ModelTypeLabelPipe } from '../utils/pipes';
import { DaisyFormControlDirective } from '../utils/daisy-form-control.directive';
import { LabelFilePickerComponent } from '../label-file-picker/label-file-picker.component';
import { SelectComponent } from '../components/dropdown/select.component';
import { ToastService } from '../toast.service';
import { PathDisplayComponent } from '../components/path-display/path-display.component';
import { CameraCalibrationService } from '../camera-calibration.service';
import {
  describeEpochSchedule,
  EpochSchedule,
  epochSchedulePatch,
  readEpochSchedule,
  scaleEpochSchedule,
} from './epoch-schedule';
import { lpTrainFrameCount, minFramesForPosePca } from './pose-pca';
import { hflipPairProblem } from './hflip';
import { multipleOf128 } from './image-size';

/** Whether a Lightning Pose version string is at least major.minor.patch. */
function versionAtLeast(
  version: string,
  [major, minor, patch]: [number, number, number],
): boolean {
  const [a = 0, b = 0, c = 0] = version.split('.').map((x) => parseInt(x, 10));
  if (a !== major) return a > major;
  if (b !== minor) return b > minor;
  return c >= patch;
}

@Component({
  selector: 'app-create-model-dialog',
  imports: [
    FormsModule,
    ReactiveFormsModule,
    JsonPipe,
    HighlightDirective,
    DaisyFormControlDirective,
    NgTemplateOutlet,
    LabelFilePickerComponent,
    SelectComponent,
    PathDisplayComponent,
  ],
  templateUrl: './create-model-dialog.component.html',
  styleUrl: './create-model-dialog.component.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
class CreateModelDialogComponent {
  done = output<string | null>();
  // Update mode support (currently effectively always setupMode=true for creation)
  setupMode = input(true);

  selectedTab = signal<string>('general');
  yamlPreviewText = signal<string>('');
  protected projectInfoService = inject(ProjectInfoService);
  private sessionService = inject(SessionService);
  private toastService = inject(ToastService);
  private cameraCalibrationService = inject(CameraCalibrationService);
  private fb = inject(NonNullableFormBuilder);
  private cdr = inject(ChangeDetectorRef);
  private modelTypeLabelPipe = new ModelTypeLabelPipe();
  private previewAbortController: AbortController = new AbortController();
  protected readonly tabs = [
    { id: 'general', text: 'General' },
    { id: 'data', text: 'Data' },
    { id: 'training', text: 'Training' },
  ];

  protected selectedTabIndex = computed(() =>
    this.tabs.findIndex((t) => t.id === this.selectedTab()),
  );

  protected form = this.fb.group({
    general: this.fb.group({
      modelName: ['', [Validators.required, fileNameValidator]],
      // Initialize to true only for multiview projects.
      useTrueMultiviewModel: [this.isMultiviewProject()],
      modelType: [
        ModelType.SUP,
        [Validators.required, mustBeInOptionsList(() => this.modelTypeOptions)],
      ],
      backbone: [
        this.projectInfoService.projectInfo.views.length > 1
          ? 'vits_dino'
          : 'resnet50',
        [Validators.required, mustBeInOptionsList(() => this.backboneOptions)],
      ],
    }),
    data: this.fb.group({
      labelFile: [null, Validators.required],
      trainValSplit: this.fb.group(
        {
          trainProb: [
            0.95, // Initial value (must be non-zero and <= 1)
            [
              Validators.required,
              Validators.min(0.000001), // Ensures value > 0
              Validators.max(1),
            ],
          ],
          valProb: [
            0.05, // Initial value (must be non-zero and <= 1)
            [
              Validators.required,
              Validators.min(0.000001), // Ensures value > 0
              Validators.max(1),
            ],
          ],
        },
        {
          // Apply the custom validator to the entire form group
          validators: sumToOneValidator,
        },
      ),
      randomSeed: [0, [Validators.required, Validators.min(0)]],
      modelSeed: [0, [Validators.required, Validators.min(0)]],
      videosDir: 'videos',
    }),
    training: this.fb.group({
      epochs: [
        300,
        [
          Validators.required,
          Validators.min(5),
          Validators.max(1000000),
          Validators.pattern('^[0-9]+$'),
        ],
      ],
      labeledBatchSize: [
        16,
        [
          Validators.required,
          Validators.min(1),
          Validators.max(1000),
          Validators.pattern('^[0-9]+$'),
        ],
      ],
      unlabeledBatchSize: [
        32,
        [
          Validators.required,
          Validators.min(1),
          Validators.max(1000),
          Validators.pattern('^[0-9]+$'),
        ],
      ],
      augmentation: ['dlc', Validators.required],
      // The rest start from the base config (applyBaseConfigDefaults).
      imageHeight: [256, [Validators.required, multipleOf128]],
      imageWidth: [256, [Validators.required, multipleOf128]],
      learningRate: [1e-3, [Validators.required, Validators.min(1e-12)]],
      optimizer: ['Adam' as 'Adam' | 'AdamW', Validators.required],
      heatmapLossType: ['mse' as HeatmapLossType, Validators.required],
      earlyStopping: [false],
      earlyStopPatience: [
        3,
        [
          Validators.required,
          Validators.min(1),
          Validators.pattern('^[0-9]+$'),
        ],
      ],
      hflip: [false],
      unsupervisedLosses: this.fb.group({
        temporal: this.fb.group({
          enabled: [true],
          logWeight: [5.0, Validators.required],
        }),
        pca_singleview: this.fb.group({
          enabled: [true],
          logWeight: [5.0, Validators.required],
        }),
      }),
      multiviewLosses: this.fb.group({
        supervised_reprojection_heatmap_mse: this.fb.group({
          enabled: [true],
          logWeight: [3.0, Validators.required],
        }),
      }),
    }),
  });

  /** Crop and zoom (single-view): a pose model on crops from a detector model. */
  protected cropZoomForm = this.fb.group({
    // Relative path of the detector model; '' for an ordinary (full-frame) model.
    detector: [''],
    // A fixed size, suggested from the labels, by default; a ratio is the advanced choice.
    boxMode: ['size' as 'ratio' | 'size'],
    cropRatio: [2.0, [Validators.required, Validators.min(1.01)]],
    cropSize: [
      256,
      [Validators.required, Validators.min(1), Validators.pattern('^[0-9]+$')],
    ],
    // Anchors below this detector confidence are left out of the box (training and inference).
    confidenceThresh: [
      DEFAULT_DETECTOR_CONFIDENCE_THRESH,
      [Validators.required, Validators.min(0), Validators.max(0.99)],
    ],
  });
  /** The chosen detector's mean confidence per keypoint on the labeled frames, once trained. */
  protected detectorConfidence = signal<Record<string, number> | null>(null);
  /** Anchor keypoints the detector is rarely sure of: usually left out of every box. */
  protected lowConfidenceAnchors = computed(() => {
    const conf = this.detectorConfidence();
    if (!conf) return [];
    return (this.anchorKeypoints() ?? this.detectorKeypointNames())
      .filter((kp) => conf[kp] != null && conf[kp] < LOW_DETECTOR_CONFIDENCE)
      .map((kp) => ({ keypoint: kp, confidence: conf[kp] }));
  });
  /** The project's models, for the detector picker. */
  protected models = signal<ModelListResponseEntry[]>([]);
  /** Anchor keypoints for the box; null means all of the detector's keypoints. */
  protected anchorKeypoints = signal<string[] | null>(null);
  /** Train this model as a detector on some of the project keypoints. */
  protected detectorSubsetOn = signal(false);
  protected detectorSubset = signal<string[]>([
    ...this.projectInfoService.projectInfo.keypoint_names,
  ]);
  /** Why horizontal flip can't be used for the keypoints this model trains on, or null. */
  protected hflipUnavailableReason = computed(() =>
    hflipPairProblem(
      this.detectorSubsetOn()
        ? this.detectorSubset()
        : this.projectInfoService.projectInfo.keypoint_names,
    ),
  );
  private detectorAsSignal = toSignal(
    this.cropZoomForm.controls.detector.valueChanges.pipe(takeUntilDestroyed()),
    { initialValue: '' },
  );
  private boxModeAsSignal = toSignal(
    this.cropZoomForm.controls.boxMode.valueChanges.pipe(takeUntilDestroyed()),
    { initialValue: 'size' as 'ratio' | 'size' },
  );
  /** Every crop-and-zoom form value, disabled (locked) ones included. */
  private cropZoomValues = toSignal(
    this.cropZoomForm.valueChanges.pipe(
      startWith(null),
      map(() => this.cropZoomForm.getRawValue()),
      takeUntilDestroyed(),
    ),
    { initialValue: this.cropZoomForm.getRawValue() },
  );
  /** The user typed a crop size: stop filling in the suggestion. */
  protected cropSizeEdited = signal(false);
  /** The suggested fixed size and the expected coverage of the chosen setting. */
  protected cropSizeSuggestion = signal<CropSizeSuggestion | null>(null);
  /** Keypoints with less than MIN_CROP_COVERAGE of their labels inside the expected crops. */
  protected lowCoverage = computed(() =>
    Object.entries(this.cropSizeSuggestion()?.coverage ?? {})
      .filter(([, share]) => share < MIN_CROP_COVERAGE)
      .map(([keypoint, share]) => ({ keypoint, share })),
  );
  protected isBoxRatio = computed(() => this.boxModeAsSignal() === 'ratio');
  protected detectorOptions = computed(() =>
    this.models().filter(canBeDetector),
  );
  protected chosenDetector = computed(
    () =>
      this.models().find(
        (m) => m.model_relative_path === this.detectorAsSignal(),
      ) ?? null,
  );
  /** The chosen detector's keypoints, the choices for anchor keypoints. */
  protected detectorKeypointNames = computed(
    (): string[] =>
      this.chosenDetector()?.config?.data?.keypoint_names ??
      this.projectInfoService.projectInfo.keypoint_names,
  );
  /** A pose model already on the chosen detector: its box setting is the detector's. */
  protected boxLockedBy = computed(() => {
    const det = this.detectorAsSignal();
    return det ? (poseModelsOnDetector(this.models(), det)[0] ?? null) : null;
  });
  /** --detector is in Lightning Pose 2.4.4 and later; unknown versions are let through. */
  protected cropZoomSupported = computed(() => {
    const version =
      this.projectInfoService.globalContext()?.versions['lightning-pose'];
    return !version || versionAtLeast(version, [2, 4, 4]);
  });
  protected lpVersion = computed(
    () => this.projectInfoService.globalContext()?.versions['lightning-pose'],
  );

  // Protected instance fields for nested form groups
  protected generalForm: FormGroup = this.form.get('general') as FormGroup;
  protected dataForm: FormGroup = this.form.get('data') as FormGroup;
  protected trainingForm: FormGroup = this.form.get('training') as FormGroup;
  protected baseConfigPath = signal<string | null>(null);
  protected projectHasCalibrations = signal(false);
  protected useCameraCalibrations = signal(false);
  /** Epoch-counted settings of the base config; null if it counts in steps, undefined while loading. */
  protected baseEpochSchedule = signal<EpochSchedule | null | undefined>(
    undefined,
  );
  private posePcaChoice = true;
  /** Labeled frames in the chosen label file; null while unknown. */
  protected labeledFrameCount = signal<number | null>(null);
  /** Whether the project has configs/default.yaml; null while checking. */
  protected projectHasDefaultConfig = signal<boolean | null>(null);
  protected isCreatingDefaultConfig = signal(false);
  /** Base config learning rate; ViT backbones on single-view projects default to 5e-5 instead. */
  private baseLearningRate = 1e-3;
  /** Set once the user types a learning rate (or takes LP's); then backbone changes leave it. */
  private learningRateEdited = false;
  protected isRecommending = signal(false);
  protected recommendation = signal<ModelRecommendation | null>(null);
  protected topDownFreelyMoving = signal(false);
  /** LP's reasons, in the order the dialog's fields appear. */
  protected recommendationReasons = computed(() => {
    const reasons = this.recommendation()?.recommendation.rationale ?? {};
    return Object.entries(reasons).map(([field, reason]) => ({
      field,
      reason,
    }));
  });

  private epochsAsSignal = toSignal(
    this.trainingForm.controls['epochs'].valueChanges.pipe(
      takeUntilDestroyed(),
    ),
    { initialValue: this.trainingForm.controls['epochs'].value as number },
  );
  private labelFileAsSignal = toSignal(
    this.dataForm.controls['labelFile'].valueChanges.pipe(takeUntilDestroyed()),
    {
      initialValue: this.dataForm.controls['labelFile'].value as string | null,
    },
  );
  private trainValSplitAsSignal = toSignal(
    this.dataForm.controls['trainValSplit'].valueChanges.pipe(
      takeUntilDestroyed(),
    ),
    {
      initialValue: this.dataForm.controls['trainValSplit'].value as {
        trainProb: number;
        valProb: number;
      },
    },
  );

  /** The schedule the chosen number of epochs gives, for the hint under Epochs. */
  protected epochScheduleHint = computed(() => {
    const base = this.baseEpochSchedule();
    const epochs = Number(this.epochsAsSignal());
    if (!base || !Number.isInteger(epochs) || epochs < 1) return '';
    return describeEpochSchedule(scaleEpochSchedule(base, epochs));
  });

  /**
   * Why Pose PCA can't be used with the chosen label file and split, or null.
   * Unknown counts (still loading, or the count failed) leave it enabled.
   */
  protected posePcaUnavailableReason = computed((): string | null => {
    const labeled = this.labeledFrameCount();
    const split = this.trainValSplitAsSignal();
    // The form emits values while they are invalid (for example a negative
    // Train prob being typed); only check a split LP could use.
    if (
      labeled === null ||
      !((split?.trainProb ?? 0) > 0) ||
      !((split?.valProb ?? 0) > 0)
    ) {
      return null;
    }
    const numKeypoints =
      this.projectInfoService.projectInfo.keypoint_names.length;
    const { trainProb, valProb } = split;
    if (lpTrainFrameCount(labeled, trainProb, valProb) >= 2 * numKeypoints) {
      return null;
    }
    const needed = minFramesForPosePca(numKeypoints, trainProb, valProb);
    return `Pose PCA needs at least ${needed} labeled frames for ${numKeypoints} keypoints (you have ${labeled}).`;
  });

  private useTrueMultiviewModelAsSignal = toSignal(
    this.generalForm.controls['useTrueMultiviewModel'].valueChanges.pipe(
      takeUntilDestroyed(),
    ),
    { initialValue: this.generalForm.controls['useTrueMultiviewModel'].value },
  );

  // expose to the template
  protected modelTypeOptions = computed((): ModelType[] => {
    if (this.useTrueMultiviewModelAsSignal()) return validMvModelTypes;
    // LP's --detector inference has no context models; v1 trains supervised pose models only.
    if (this.detectorAsSignal()) return [ModelType.SUP];
    return Object.values(ModelType);
  });
  protected backboneOptions = computed((): string[] => {
    return this.useTrueMultiviewModelAsSignal() ? validMvBackbones : backbones;
  });
  protected modelTypeSelectOptions = computed(() =>
    this.modelTypeOptions().map((type) => ({
      label: this.modelTypeLabelPipe.transform(type),
      value: type,
    })),
  );
  protected backboneSelectOptions = computed(() =>
    this.backboneOptions().map((backbone) => ({
      label: backbone,
      value: backbone,
    })),
  );
  protected videosDirOptions = [
    { label: 'videos', value: 'videos' },
    { label: 'videos_labeled', value: 'videos_labeled' },
  ];

  protected augmentationOptions = computed(() =>
    this.useCameraCalibrations()
      ? [{ label: 'DLC', value: 'dlc' }]
      : [
          { label: 'DLC', value: 'dlc' },
          { label: 'DLC-LR (adds 180° rotations)', value: 'dlc-lr' },
          { label: 'DLC-TopDown', value: 'dlc-top-down' },
        ],
  );

  constructor() {
    const setBaseConfigToDefault = () => {
      if (this.isMultiviewProject()) {
        this.baseConfigPath.set(
          'https://github.com/paninski-lab/lightning-pose-app/blob/main/app_server/src/litpose_app/config_default_multiview.yaml',
        );
      } else {
        this.baseConfigPath.set(
          'https://github.com/paninski-lab/lightning-pose-app/blob/main/app_server/src/litpose_app/config_default.yaml',
        );
      }
    };
    this.setBaseConfigToDefault = setBaseConfigToDefault;
    void this.readBaseConfig();
    // Imperative form-control state: follows the keypoints the model trains on.
    effect(() => {
      const hflip = this.trainingForm.controls['hflip'];
      if (this.hflipUnavailableReason() || this.isMultiviewProject()) {
        hflip.setValue(false);
        hflip.disable();
      } else {
        hflip.enable();
      }
    });
    this.generalForm.controls['backbone'].valueChanges
      .pipe(takeUntilDestroyed())
      .subscribe((backbone: string) => {
        if (!this.learningRateEdited) {
          this.trainingForm.controls['learningRate'].setValue(
            this.defaultLearningRate(backbone),
          );
        }
      });

    this.cameraCalibrationService.projectHasCalibrations().then((has) => {
      this.projectHasCalibrations.set(has);
      this.useCameraCalibrations.set(has && this.supports3dFeatures());
    });

    if (!this.isMultiviewProject()) {
      this.sessionService
        .listModels()
        .then((r) => this.models.set(r.models))
        .catch(() => {
          // No detector choices; the rest of the dialog works.
        });
    }
    this.cropZoomForm.controls.detector.valueChanges
      .pipe(takeUntilDestroyed())
      .subscribe((detector) => this.onDetectorChange(detector));
    toObservable(this.cropSizeRequest)
      .pipe(
        debounceTime(300),
        switchMap((request) =>
          request
            ? from(this.sessionService.suggestCropSize(request)).pipe(
                catchError(() => of(null)),
              )
            : of(null),
        ),
        takeUntilDestroyed(),
      )
      .subscribe((suggestion) => this.onCropSizeSuggestion(suggestion));
    effect(() => {
      const detector = this.cropZoomForm.controls.detector;
      if (this.cropZoomSupported()) detector.enable({ emitEvent: false });
      else detector.disable({ emitEvent: false });
    });

    effect(() => {
      // Read the signal to track the dependency.
      this.useTrueMultiviewModelAsSignal();
      this.detectorAsSignal();
      // On change, update the form controls validity.
      this.generalForm.controls['backbone'].updateValueAndValidity();
      this.generalForm.controls['modelType'].updateValueAndValidity();
    });
    effect(() => {
      if (this.useCameraCalibrations()) {
        this.trainingForm.controls['augmentation'].setValue('dlc');
      }
    });
    effect((onCleanup) => {
      const csvPath = this.singleviewCsvPath(this.labelFileAsSignal());
      this.labeledFrameCount.set(null);
      if (!csvPath) return;
      let stale = false;
      onCleanup(() => (stale = true));
      this.sessionService
        .countLabeledFrames(csvPath)
        .then((n) => {
          if (!stale) this.labeledFrameCount.set(n);
        })
        .catch(() => {
          // Leave Pose PCA enabled; LP reports the problem if training fails.
        });
    });
    effect(() => {
      // Pose PCA needs enough training frames; a disabled group is left out of the config.
      const pca = (this.trainingForm.get('unsupervisedLosses') as FormGroup)
        .controls['pca_singleview'];
      const enabled = pca.get('enabled')!;
      if (this.posePcaUnavailableReason()) {
        if (pca.enabled) {
          // Show it unchecked, and restore the user's choice if it becomes available.
          this.posePcaChoice = enabled.value;
          enabled.setValue(false);
          pca.disable();
        }
      } else if (pca.disabled) {
        pca.enable();
        enabled.setValue(this.posePcaChoice);
      }
    });
  }

  /** What suggestCropSize gets for the chosen detector and box, or null without a detector. */
  private cropSizeRequest = computed(() => {
    const detector = this.detectorAsSignal();
    if (!detector) return null;
    const v = this.cropZoomValues();
    const fixedByUser = this.cropSizeEdited() || !!this.boxLockedBy();
    const isSize = v.boxMode === 'size';
    return {
      detector,
      labelFile: this.singleviewCsvPath(this.labelFileAsSignal()),
      anchorKeypoints: this.anchorKeypoints() ?? [],
      confidenceThresh: Number(v.confidenceThresh),
      // Until the user types a size, ask for the coverage of the suggested one.
      cropSize: isSize && fixedByUser ? Number(v.cropSize) : null,
      cropRatio: isSize ? null : Number(v.cropRatio),
    };
  });

  private onCropSizeSuggestion(suggestion: CropSizeSuggestion | null) {
    this.cropSizeSuggestion.set(suggestion);
    const size = suggestion?.suggested_crop_size;
    const control = this.cropZoomForm.controls.cropSize;
    if (size && !this.cropSizeEdited() && !this.boxLockedBy()) {
      if (control.value !== size) control.setValue(size);
    }
  }

  /** Fill in (and lock) the box setting a detector already has, or free it. */
  private onDetectorChange(detector: string) {
    const c = this.cropZoomForm.controls;
    const locked = detector
      ? poseModelsOnDetector(this.models(), detector)[0]?.cropzoom_config
      : null;
    this.loadDetectorConfidence(detector);
    this.cropSizeEdited.set(false);
    this.cropSizeSuggestion.set(null);
    if (locked) {
      const isRatio = locked.crop_ratio != null;
      c.confidenceThresh.setValue(locked.detector_confidence_thresh ?? 0);
      c.confidenceThresh.disable();
      c.boxMode.setValue(isRatio ? 'ratio' : 'size');
      if (isRatio) c.cropRatio.setValue(locked.crop_ratio!);
      else c.cropSize.setValue(locked.crop_size!);
      this.anchorKeypoints.set(
        locked.anchor_keypoints.length ? [...locked.anchor_keypoints] : null,
      );
      c.boxMode.disable();
      c.cropRatio.disable();
      c.cropSize.disable();
    } else {
      this.anchorKeypoints.set(null);
      c.boxMode.setValue('size');
      c.confidenceThresh.setValue(DEFAULT_DETECTOR_CONFIDENCE_THRESH);
      c.confidenceThresh.enable();
      c.boxMode.enable();
      c.cropRatio.enable();
      c.cropSize.enable();
    }
    if (detector) {
      this.detectorSubsetOn.set(false);
      this.generalForm.controls['modelType'].setValue(ModelType.SUP);
    }
  }

  private loadDetectorConfidence(detector: string) {
    this.detectorConfidence.set(null);
    if (!detector) return;
    this.sessionService
      .getDetectorConfidence(detector)
      .then((conf) => {
        if (this.detectorAsSignal() === detector)
          this.detectorConfidence.set(conf);
      })
      .catch(() => {
        // No warning; the training log still names a low-confidence anchor.
      });
  }

  protected percent(share: number): string {
    return `${Math.floor(share * 100)}%`;
  }

  protected isAnchor(keypoint: string): boolean {
    const chosen = this.anchorKeypoints();
    return chosen === null || chosen.includes(keypoint);
  }

  protected toggleAnchor(keypoint: string, checked: boolean) {
    const all = this.detectorKeypointNames();
    const current = this.anchorKeypoints() ?? all;
    const next = all.filter((k) =>
      k === keypoint ? checked : current.includes(k),
    );
    this.anchorKeypoints.set(next.length === all.length ? null : next);
  }

  protected toggleDetectorSubsetKeypoint(keypoint: string, checked: boolean) {
    const current = this.detectorSubset();
    this.detectorSubset.set(
      this.projectInfoService.projectInfo.keypoint_names.filter((k) =>
        k === keypoint ? checked : current.includes(k),
      ),
    );
  }

  /** Why the crop-and-zoom choices can't be used, or ''. */
  protected cropZoomInvalidReason(): string {
    if (this.isMultiviewProject()) return '';
    if (this.detectorAsSignal()) {
      const c = this.cropZoomForm.controls;
      if (this.isBoxRatio() ? c.cropRatio.invalid : c.cropSize.invalid) {
        return this.isBoxRatio()
          ? 'The crop ratio must be more than 1.'
          : 'The crop size must be a whole number of pixels.';
      }
      if (c.confidenceThresh.invalid) {
        return 'The detector confidence threshold must be from 0 to 0.99.';
      }
      const anchors = this.anchorKeypoints();
      if (anchors !== null && anchors.length < 2) {
        return 'The box needs at least two anchor keypoints.';
      }
    } else if (this.detectorSubsetOn() && this.detectorSubset().length < 2) {
      return 'A detector needs at least two keypoints.';
    }
    return '';
  }

  /** What createTrainTask gets besides the config: the crop-and-zoom setting or detector keypoints. */
  private cropZoomRequest(): {
    cropzoom?: CropZoomConfig;
    detectorKeypoints?: string[];
  } {
    if (this.isMultiviewProject()) return {};
    const detector = this.detectorAsSignal();
    if (detector) {
      const c = this.cropZoomForm.getRawValue();
      const ratio = c.boxMode === 'ratio';
      return {
        cropzoom: {
          detector,
          crop_ratio: ratio ? Number(c.cropRatio) : null,
          crop_size: ratio ? null : Number(c.cropSize),
          anchor_keypoints: this.anchorKeypoints() ?? [],
          detector_confidence_thresh: Number(c.confidenceThresh),
        },
      };
    }
    if (this.detectorSubsetOn()) {
      return { detectorKeypoints: this.detectorSubset() };
    }
    return {};
  }

  /** CSV path of a single-view label file key; null for multiview projects. */
  private singleviewCsvPath(labelFileKey: string | null): string | null {
    if (!labelFileKey || this.isMultiviewProject()) return null;
    const file = this.sessionService
      .allLabelFiles()
      .find((f) => f.key === labelFileKey);
    return file?.views[0]?.csvPath ?? null;
  }

  private setBaseConfigToDefault = () => {};

  /** Which base config is used, its epoch schedule, and the fields that start from it. */
  private async readBaseConfig() {
    const projectConfig = await this.sessionService
      .getYamlFile('configs/default.yaml')
      .catch(() => null);
    this.projectHasDefaultConfig.set(!!projectConfig);
    if (projectConfig) {
      this.baseConfigPath.set(
        this.projectInfoService.projectInfo.data_dir + '/configs/default.yaml',
      );
    } else {
      this.setBaseConfigToDefault();
    }
    try {
      const baseConfig = await this.loadBaseConfig();
      const schedule = readEpochSchedule(baseConfig);
      this.baseEpochSchedule.set(schedule);
      if (schedule === null) {
        // A step-based base config: the Epochs field would not be written.
        this.trainingForm.controls['epochs'].disable();
      } else {
        this.trainingForm.controls['epochs'].enable();
      }
      this.applyBaseConfigDefaults(baseConfig);
    } catch {
      this.baseEpochSchedule.set(undefined);
    }
  }

  /** Start the fields that have a value in the base config from that value. */
  private applyBaseConfigDefaults(base: Record<string, any>) {
    const t = this.trainingForm.controls;
    const dims = base?.['data']?.['image_resize_dims'];
    if (typeof dims?.['height'] === 'number')
      t['imageHeight'].setValue(dims['height']);
    if (typeof dims?.['width'] === 'number')
      t['imageWidth'].setValue(dims['width']);
    const training = base?.['training'] ?? {};
    const lr = training['optimizer_params']?.['learning_rate'];
    if (typeof lr === 'number') this.baseLearningRate = lr;
    if (!this.learningRateEdited) {
      t['learningRate'].setValue(
        this.defaultLearningRate(this.generalForm.controls['backbone'].value),
      );
    }
    if (training['optimizer'] === 'Adam' || training['optimizer'] === 'AdamW') {
      t['optimizer'].setValue(training['optimizer']);
    }
    const loss = base?.['model']?.['heatmap_loss_type'];
    if (loss === 'mse' || loss === 'kl' || loss === 'js')
      t['heatmapLossType'].setValue(loss);
    if (typeof training['early_stopping'] === 'boolean') {
      t['earlyStopping'].setValue(training['early_stopping']);
    }
    if (typeof training['early_stop_patience'] === 'number') {
      t['earlyStopPatience'].setValue(training['early_stop_patience']);
    }
    if (typeof training['imgaug_hflip'] === 'boolean' && t['hflip'].enabled) {
      t['hflip'].setValue(training['imgaug_hflip']);
    }
    if (typeof training['rng_seed_model_pt'] === 'number') {
      this.dataForm.controls['modelSeed'].setValue(
        training['rng_seed_model_pt'],
      );
    }
  }

  /** 5e-5 for ViT backbones on single-view projects (as before); the base config's rate otherwise. */
  private defaultLearningRate(backbone: string | null | undefined): number {
    return !this.isMultiviewProject() && backbone?.startsWith('vit')
      ? 5e-5
      : this.baseLearningRate;
  }

  protected markLearningRateEdited() {
    this.learningRateEdited = true;
  }

  /** Write LPA's default as configs/default.yaml, then use it as the base config. */
  protected async handleCreateDefaultConfigClick() {
    this.isCreatingDefaultConfig.set(true);
    try {
      await this.sessionService.writeDefaultModelConfig();
      this.toastService.showToast({
        content: 'Created configs/default.yaml',
        variant: 'success',
      });
    } finally {
      this.isCreatingDefaultConfig.set(false);
      await this.readBaseConfig();
    }
  }

  /** The chosen label file's CSVs, in project view order, or null if none is chosen. */
  private chosenLabelFileCsvs(): string[] | null {
    const key = this.dataForm.controls['labelFile'].value;
    const file = this.sessionService.allLabelFiles().find((f) => f.key === key);
    if (!file) return null;
    const views = this.projectInfoService.projectInfo.views;
    if (views.length > 1) {
      const csvs = views.map(
        (v) => file.views.find((fv) => fv.viewName === v)?.csvPath,
      );
      return csvs.every((c) => !!c) ? (csvs as string[]) : null;
    }
    return file.views[0] ? [file.views[0].csvPath] : null;
  }

  protected hasChosenLabelFile = computed(() => !!this.labelFileAsSignal());

  /** Ask LP for recommended settings for the chosen label file and fill the form with them. */
  protected async handleUseRecommendedClick() {
    const csvPaths = this.chosenLabelFileCsvs();
    if (!csvPaths) return;
    this.isRecommending.set(true);
    try {
      const result = await this.sessionService.recommendModelConfig({
        csvPaths,
        viewNames:
          this.projectInfoService.projectInfo.views.length > 1
            ? this.projectInfoService.projectInfo.views
            : [],
        videosDir: this.dataForm.controls['videosDir'].value,
        topDownFreelyMoving: this.topDownFreelyMoving(),
      });
      this.applyRecommendation(result);
      this.recommendation.set(result);
    } finally {
      this.isRecommending.set(false);
    }
  }

  /** Fill the form fields LP recommends a value for. */
  private applyRecommendation({ recommendation: rec }: ModelRecommendation) {
    const g = this.generalForm.controls;
    const t = this.trainingForm.controls;
    if (this.isMultiviewProject()) {
      g['useTrueMultiviewModel'].setValue(
        rec.model_type === 'heatmap_multiview_transformer',
      );
    }
    const semi = rec.losses_to_use.length > 0;
    const context =
      g['modelType'].value === ModelType.SUP_CTX ||
      g['modelType'].value === ModelType.S_SUP_CTX;
    const modelType = context
      ? semi
        ? ModelType.S_SUP_CTX
        : ModelType.SUP_CTX
      : semi
        ? ModelType.S_SUP
        : ModelType.SUP;
    if (this.modelTypeOptions().includes(modelType)) {
      g['modelType'].setValue(modelType);
    }
    if (this.backboneOptions().includes(rec.backbone)) {
      g['backbone'].setValue(rec.backbone);
    }
    t['imageHeight'].setValue(rec.image_resize_height);
    t['imageWidth'].setValue(rec.image_resize_width);
    t['labeledBatchSize'].setValue(rec.train_batch_size);
    if (rec.dali_train_sequence_length !== null) {
      t['unlabeledBatchSize'].setValue(rec.dali_train_sequence_length);
    }
    if (t['epochs'].enabled) t['epochs'].setValue(rec.max_epochs);
    t['optimizer'].setValue(rec.optimizer);
    t['learningRate'].setValue(rec.learning_rate);
    this.learningRateEdited = true;
    if (this.augmentationOptions().some((o) => o.value === rec.imgaug)) {
      t['augmentation'].setValue(rec.imgaug);
    }
    if (!this.isMultiviewProject()) {
      const losses = this.trainingForm.get('unsupervisedLosses') as FormGroup;
      losses
        .get('temporal.enabled')!
        .setValue(rec.losses_to_use.includes('temporal'));
      const pca = rec.losses_to_use.includes('pca_singleview');
      this.posePcaChoice = pca;
      if (losses.get('pca_singleview')!.enabled) {
        losses.get('pca_singleview.enabled')!.setValue(pca);
      }
    }
  }

  /** The project's configs/default.yaml, or LPA's bundled default when there is none. */
  private async loadBaseConfig(): Promise<Record<string, any>> {
    const baseConfig = await this.sessionService.getYamlFile(
      'configs/default.yaml',
    );
    if (baseConfig) return baseConfig;
    return this.isMultiviewProject()
      ? await this.sessionService.getDefaultMultiviewYamlFile()
      : await this.sessionService.getDefaultYamlFile();
  }

  handleCloseClick() {
    this.done.emit(null);
  }

  handleTabClick(tabId: string) {
    this.selectedTab.set(tabId);
  }

  protected handleBackClick() {
    const currentIndex = this.selectedTabIndex();
    if (currentIndex > 0) {
      this.selectedTab.set(this.tabs[currentIndex - 1].id);
    }
  }

  protected handleNextClick() {
    const currentTabId = this.selectedTab();
    let currentFormGroup: FormGroup | undefined;

    switch (currentTabId) {
      case 'general':
        currentFormGroup = this.generalForm;
        break;
      case 'data':
        currentFormGroup = this.dataForm;
        break;
      case 'training':
        currentFormGroup = this.trainingForm;
        break;
      default:
        // Unknown tab (e.g. yaml)
        return;
    }

    if (currentFormGroup && currentFormGroup.valid) {
      const currentIndex = this.selectedTabIndex();
      if (currentIndex >= 0 && currentIndex < this.tabs.length - 1) {
        this.selectedTab.set(this.tabs[currentIndex + 1].id);
      }
    } else {
      currentFormGroup?.markAllAsTouched();
      this.cdr.detectChanges();
    }
  }

  protected isGeneralFormValid(): boolean {
    return this.generalForm.valid;
  }

  protected isDataFormValid(): boolean {
    return this.dataForm.valid;
  }

  protected isTrainingFormValid(): boolean {
    return this.trainingForm.valid;
  }

  async onCreateClick() {
    const yamlText = await this.generateYamlText();
    if (!yamlText) {
      return;
    }
    const modelName: string = this.generalForm.controls['modelName'].value!;
    await this.sessionService.createTrainingTask(
      modelName,
      yamlText,
      this.cropZoomRequest(),
    );

    this.toastService.showToast({
      content: 'Successfully created model training task',
      variant: 'success',
    });

    this.done.emit(modelName);
  }

  private async generateYamlText(
    abortSignal?: AbortSignal,
  ): Promise<string | null> {
    try {
      const baseConfig = await this.loadBaseConfig();
      if (abortSignal?.aborted) return null;
      // Combine values from all nested forms
      const formObject = {
        ...this.generalForm.value,
        ...this.dataForm.value,
        ...this.trainingForm.value,
      };
      const patch = this.computeConfigPatch(
        formObject,
        readEpochSchedule(baseConfig),
      );
      if (abortSignal?.aborted) return null;

      const merged = _.merge({}, baseConfig, patch);
      (merged as any).creation_datetime = new Date().toISOString();
      const yamlText = yamlStringify(merged);
      if (abortSignal?.aborted) return null;

      return yamlText;
    } catch (error) {
      if (abortSignal?.aborted) return null;

      // Let other errors bubble to global handler or console for now
      throw error;
    }
  }

  private computeConfigPatch(
    formObject: Partial<{
      modelName: string;
      useTrueMultiviewModel: boolean;
      modelType: ModelType;
      backbone: string;
      unsupervisedLosses: Partial<{
        temporal: Partial<{ enabled: boolean; logWeight: number }>;
        pca_singleview: Partial<{ enabled: boolean; logWeight: number }>;
      }>;
      labelFile: string;
      trainValSplit: Partial<{ trainProb: number; valProb: number }>;
      randomSeed: number;
      modelSeed: number;
      videosDir: string;
      epochs: number;
      labeledBatchSize: number;
      unlabeledBatchSize: number;
      augmentation: string;
      imageHeight: number;
      imageWidth: number;
      learningRate: number;
      optimizer: 'Adam' | 'AdamW';
      heatmapLossType: HeatmapLossType;
      earlyStopping: boolean;
      earlyStopPatience: number;
      hflip: boolean;
      multiviewLosses: Partial<{
        supervised_reprojection_heatmap_mse: Partial<{
          enabled: boolean;
          logWeight: number;
        }>;
      }>;
    }>,
    baseEpochSchedule: EpochSchedule | null = null,
  ): DeepPartial<ModelConfig> {
    const configPatchObject = {} as DeepPartial<ModelConfig>;
    const patches = [] as DeepPartial<ModelConfig>[];
    patches.push({
      data: {
        data_dir: this.projectInfoService.projectInfo.data_dir,
        keypoint_names: this.projectInfoService.projectInfo.keypoint_names,
        num_keypoints:
          this.projectInfoService.projectInfo.keypoint_names.length,
      },
    });
    if (this.projectInfoService.projectInfo.views.length > 1) {
      patches.push({
        data: {
          view_names: this.projectInfoService.projectInfo.views,
        },
      });
    }
    if (formObject.modelName) {
      patches.push({ model: { model_name: formObject.modelName } });
    }
    if (formObject.modelType) {
      patches.push({
        model: {
          model_type: formObject.useTrueMultiviewModel
            ? 'heatmap_multiview_transformer'
            : formObject.modelType === ModelType.SUP_CTX ||
                formObject.modelType === ModelType.S_SUP_CTX
              ? 'heatmap_mhcrnn'
              : 'heatmap',
        },
      });
      if (isUnsupervised(formObject.modelType)) {
        const ul = formObject.unsupervisedLosses;
        patches.push({
          model: {
            losses_to_use: [
              ul?.temporal?.enabled ? 'temporal' : null,
              ul?.pca_singleview?.enabled ? 'pca_singleview' : null,
            ].filter(Boolean) as string[],
          },
        });

        if (ul?.pca_singleview?.enabled) {
          // TODO allow user to choose which columns to use for Pose PCA
          patches.push({
            data: {
              columns_for_singleview_pca: Array.from(
                {
                  length:
                    this.projectInfoService.projectInfo.keypoint_names.length,
                },
                (_, i) => i,
              ),
            },
          });
        }
      } else {
        patches.push({
          model: {
            losses_to_use: [],
          },
        });
      }
    }

    if (formObject.backbone) {
      patches.push({ model: { backbone: formObject.backbone } });
    }
    if (formObject.imageHeight != null && formObject.imageWidth != null) {
      patches.push({
        data: {
          image_resize_dims: {
            height: Number(formObject.imageHeight),
            width: Number(formObject.imageWidth),
          },
        },
      });
    }
    if (formObject.learningRate != null) {
      patches.push({
        training: {
          optimizer_params: { learning_rate: Number(formObject.learningRate) },
        },
      });
    }
    if (formObject.optimizer) {
      patches.push({ training: { optimizer: formObject.optimizer } });
    }
    if (formObject.heatmapLossType) {
      patches.push({
        model: { heatmap_loss_type: formObject.heatmapLossType },
      });
    }
    if (formObject.earlyStopping != null) {
      patches.push({ training: { early_stopping: formObject.earlyStopping } });
      if (formObject.earlyStopping && formObject.earlyStopPatience != null) {
        patches.push({
          training: {
            early_stop_patience: Number(formObject.earlyStopPatience),
          },
        });
      }
    }
    // A disabled control (multiview, or unpaired _left/_right keypoints) is left out.
    if (!this.isMultiviewProject() && formObject.hflip != null) {
      patches.push({ training: { imgaug_hflip: formObject.hflip } });
    }
    if (formObject.labelFile) {
      if (this.projectInfoService.projectInfo.views.length > 1) {
        const csvFiles = [] as string[];
        for (const view of this.projectInfoService.projectInfo.views) {
          csvFiles.push(formObject.labelFile.replace('*', view));
        }
        patches.push({ data: { csv_file: csvFiles } });
      } else {
        patches.push({ data: { csv_file: formObject.labelFile } });
      }
    }
    if (formObject.trainValSplit) {
      patches.push({
        training: {
          train_prob: formObject.trainValSplit.trainProb,
          val_prob: formObject.trainValSplit.valProb,
        },
      });
    }
    if (formObject.randomSeed) {
      patches.push({
        training: {
          rng_seed_data_pt: formObject.randomSeed,
        },
      });
    }
    if (formObject.modelSeed != null) {
      patches.push({
        training: { rng_seed_model_pt: Number(formObject.modelSeed) },
      });
    }
    if (formObject.videosDir) {
      const absVideosDir =
        this.projectInfoService.projectInfo.data_dir +
        '/' +
        formObject.videosDir;
      patches.push({
        data: {
          video_dir: absVideosDir,
        },
      });
      patches.push({
        eval: {
          test_videos_directory: absVideosDir,
        },
      });
    }
    if (formObject.epochs) {
      // Writes min/max epochs and scales the epoch-counted settings to match.
      patches.push(
        epochSchedulePatch(
          baseEpochSchedule,
          Number(formObject.epochs),
        ) as DeepPartial<ModelConfig>,
      );
    }
    if (formObject.labeledBatchSize) {
      patches.push({
        training: {
          train_batch_size: formObject.labeledBatchSize,
        },
      });
    }
    if (formObject.unlabeledBatchSize) {
      patches.push({
        dali: {
          base: {
            train: { sequence_length: formObject.unlabeledBatchSize },
          },
          context: {
            train: { batch_size: formObject.unlabeledBatchSize },
          },
        },
      });
    }

    if (formObject.augmentation) {
      patches.push({
        training: {
          imgaug: formObject.augmentation as TrainingConfig['imgaug'],
        },
      });
    }
    // imgaug_3d is a 3D augmentation that requires calibration — patch independently of imgaug
    if (this.isMultiviewProject()) {
      patches.push({ training: { imgaug_3d: this.useCameraCalibrations() } });
    }

    if (!this.isMultiviewProject()) {
      const temporal = formObject.unsupervisedLosses?.temporal;
      if (temporal?.enabled && temporal.logWeight != null) {
        patches.push({
          losses: { temporal: { log_weight: temporal.logWeight } },
        });
      }
      const pcaSingleview = formObject.unsupervisedLosses?.pca_singleview;
      if (pcaSingleview?.enabled && pcaSingleview.logWeight != null) {
        patches.push({
          losses: { pca_singleview: { log_weight: pcaSingleview.logWeight } },
        });
      }
    }
    if (this.isMultiviewProject() && this.useCameraCalibrations()) {
      const srphmse =
        formObject.multiviewLosses?.supervised_reprojection_heatmap_mse;
      if (srphmse?.enabled && srphmse.logWeight != null) {
        patches.push({
          losses: {
            supervised_reprojection_heatmap_mse: {
              log_weight: srphmse.logWeight,
            },
          },
        });
      }
    }

    _.merge(configPatchObject, ...patches);
    return configPatchObject;
  }

  async onPreviewYamlClick() {
    // Follow AbortController + promise chaining pattern
    this.previewAbortController.abort();
    this.previewAbortController = new AbortController();
    const abortSignal = this.previewAbortController.signal;

    const yamlText = await this.generateYamlText(abortSignal);
    if (abortSignal.aborted || !yamlText) {
      return;
    }
    this.yamlPreviewText.set(yamlText);
    this.handleTabClick('yaml');
  }

  formInvalidReason(): string {
    // Iterate over nested groups first
    const groups = [
      { name: 'general', group: this.generalForm },
      { name: 'data', group: this.dataForm },
      { name: 'training', group: this.trainingForm },
    ];

    for (const { name: groupName, group } of groups) {
      if (group.invalid) {
        // Check controls inside the group
        for (const [ctrlName, control] of Object.entries(group.controls)) {
          if (control.invalid) {
            return `${groupName}.${ctrlName} invalid`;
          }
        }
        return `${groupName} group invalid`;
      }
    }
    return this.cropZoomInvalidReason();
  }

  protected isMultiviewProject(): boolean {
    return this.projectInfoService.projectInfo.views.length > 1;
  }

  protected supports3dFeatures = computed(() => {
    const version =
      this.projectInfoService.globalContext()?.versions['lightning-pose'];
    if (!version) return false;
    const parts = version.split('.').map(Number);
    const [major = 0, minor = 0, patch = 0] = parts;
    return (
      major > 2 ||
      (major === 2 && minor > 1) ||
      (major === 2 && minor === 1 && patch >= 1)
    );
  });

  protected isUnsupervised = isUnsupervised;
}

export default CreateModelDialogComponent;
