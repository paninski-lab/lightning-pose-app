/**
 * Represents the dimensions for image resizing.
 */
export interface ImageResizeDims {
  height: number;
  width: number;
}

/**
 * Configuration for data loading and processing.
 */
export interface DataConfig {
  image_resize_dims: ImageResizeDims;
  data_dir: string;
  video_dir: string;
  csv_file: string | string[];
  view_names?: string[];
  num_keypoints: number;
  keypoint_names: string[];
  mirrored_column_matches: number[][];
  columns_for_singleview_pca: number[];
  camera_params_file?: string;
}

/**
 * Parameters for the optimizer.
 */
export interface OptimizerParams {
  learning_rate: number;
}

/**
 * Parameters for the MultiStepLR learning rate scheduler.
 */
export interface MultiStepLRParams {
  milestones: number[];
  gamma: number;
}

/**
 * Container for learning rate scheduler parameters.
 */
export interface LRSchedulerParams {
  multisteplr: MultiStepLRParams;
}

/**
 * Configuration for the model training process.
 */
export interface TrainingConfig {
  imgaug: 'default' | 'dlc' | 'dlc-lr' | 'dlc-top-down';
  imgaug_3d: boolean;
  /** Random horizontal flip that swaps _left/_right keypoints; single-view only. */
  imgaug_hflip: boolean;
  train_batch_size: number;
  val_batch_size: number;
  test_batch_size: number;
  train_prob: number;
  val_prob: number;
  train_frames: number;
  num_gpus: number;
  early_stopping: boolean;
  early_stop_patience: number;
  unfreezing_epoch: number;
  min_epochs: number;
  max_epochs: number;
  log_every_n_steps: number;
  check_val_every_n_epoch: number;
  rng_seed_data_pt: number;
  rng_seed_model_pt: number;
  optimizer: 'Adam' | 'AdamW';
  optimizer_params: OptimizerParams;
  lr_scheduler: 'multisteplr';
  lr_scheduler_params: LRSchedulerParams;
}

/**
 * Configuration for the model architecture and losses.
 */
export interface ModelConfig {
  losses_to_use: string[];
  backbone: string;
  model_type:
    | 'regression'
    | 'heatmap'
    | 'heatmap_mhcrnn'
    | 'heatmap_multiview_transformer';
  heatmap_loss_type: HeatmapLossType;
  model_name: string;
}

export type HeatmapLossType = 'mse' | 'kl' | 'js';

/** LP's recommended settings for a label file (`litpose recommend`). */
export interface ModelRecommendation {
  recommendation: {
    model_type: string;
    backbone: string;
    image_resize_height: number;
    image_resize_width: number;
    train_batch_size: number;
    max_epochs: number;
    optimizer: 'Adam' | 'AdamW';
    learning_rate: number;
    imgaug: string;
    losses_to_use: string[];
    dali_train_sequence_length: number | null;
    /** Field name → one-line reason. */
    rationale: Record<string, string>;
  };
  gpu: { name: string; vram_gb: number } | null;
  labeledFrames: number;
  imageHeight: number;
  imageWidth: number;
}

export const backbones = [
  'resnet18',
  'resnet34',
  'resnet50',
  'resnet50_animal_ap10k',
  'resnet50_human_hand',
  'resnet101',
  'resnet152',
  'efficientnet_b0',
  'efficientnet_b1',
  'efficientnet_b2',
  'vits_dino',
  'vits_dinov2',
  'vitb_dino',
  'vitb_dinov2',
  'vitb_imagenet',
  'vitb_sam',
];
// Only vit backbones are supported for true multiview models.
export const validMvBackbones = backbones.filter((b) => b.startsWith('vit'));

/**
 * Configuration for DALI data loader pipelines.
 */
export interface DaliConfig {
  base: {
    train: {
      sequence_length: number;
    };
    predict: {
      sequence_length: number;
    };
  };
  context: {
    train: {
      batch_size: number;
    };
    predict: {
      sequence_length: number;
    };
  };
}

/**
 * Configuration for PCA-based losses.
 */
export interface PcaLossConfig {
  log_weight: number;
  components_to_keep: number;
  epsilon: number | null;
}

/**
 * Configuration for the temporal loss function.
 */
export interface TemporalLossConfig {
  log_weight: number;
  epsilon: number;
  prob_threshold: number;
}

export interface SupervisedReprojectionHeatmapMseLossConfig {
  log_weight: number;
}

/**
 * Container for all loss function configurations.
 */
export interface LossesConfig {
  pca_multiview: PcaLossConfig;
  pca_singleview: PcaLossConfig;
  temporal: TemporalLossConfig;
  supervised_reprojection_heatmap_mse: SupervisedReprojectionHeatmapMseLossConfig;
}

/**
 * Configuration for FiftyOne visualization tool.
 */
export interface FiftyOneConfig {
  dataset_name: string;
  model_display_names: string[];
  launch_app_from_script: boolean;
  remote: boolean;
  address: string;
  port: number;
}

/**
 * Configuration for model evaluation and prediction.
 */
export interface EvalConfig {
  hydra_paths: string[];
  predict_vids_after_training: boolean;
  save_vids_after_training: boolean;
  fiftyone: FiftyOneConfig;
  test_videos_directory: string;
  confidence_thresh_for_vid: number;
}

/**
 * Configuration for the weight annealing callback.
 */
export interface AnnealWeightCallback {
  attr_name: string;
  init_val: number;
  increase_factor: number;
  final_val: number;
  freeze_until_epoch: number;
}

/**
 * Container for all callback configurations.
 */
export interface CallbacksConfig {
  anneal_weight: AnnealWeightCallback;
}

/**
 * The root interface for the entire configuration file.
 */
export interface ModelConfig {
  data: DataConfig;
  training: TrainingConfig;
  model: ModelConfig;
  dali: DaliConfig;
  losses: LossesConfig;
  eval: EvalConfig;
  callbacks: CallbacksConfig;
}

export enum ModelType {
  SUP = 'SUP',
  S_SUP = 'S_SUP',
  SUP_CTX = 'SUP_CTX',
  S_SUP_CTX = 'S_SUP_CTX',
}
export const modelTypeLabels: Record<ModelType, string> = {
  [ModelType.SUP]: 'Supervised',
  [ModelType.S_SUP]: 'Semi-supervised',
  [ModelType.SUP_CTX]: 'Supervised Context',
  [ModelType.S_SUP_CTX]: 'Semi-supervised Context',
};
export function isUnsupervised(value: ModelType) {
  return value === ModelType.S_SUP || value === ModelType.S_SUP_CTX;
}

export const validMvModelTypes = [ModelType.SUP];

export type DeepPartial<T> = T extends object
  ? {
      [P in keyof T]?: DeepPartial<T[P]>;
    }
  : T;

export interface TrainStatus {
  status:
    | 'PENDING'
    | 'STARTING'
    | 'STARTED'
    | 'TRAINING'
    | 'EVALUATING'
    | 'PREPARING_CROPS'
    | 'COMPLETED'
    | 'FAILED'
    | 'CANCELED'
    | 'PAUSED';
  pid?: number | null;
  /** Why LPA failed the task (for example its detector was deleted). */
  error?: string | null;
}

/** Default detector confidence below which an anchor keypoint is left out of the box. */
export const DEFAULT_DETECTOR_CONFIDENCE_THRESH = 0.5;
/** An anchor whose mean detector confidence on the labeled frames is below this gets a warning. */
export const LOW_DETECTOR_CONFIDENCE = 0.1;

/** cropzoom.yaml: a pose model trained on crops made by a detector model (single-view). */
export interface CropZoomConfig {
  detector: string;
  crop_ratio: number | null;
  crop_size: number | null;
  /** Empty means every detector keypoint. */
  anchor_keypoints: string[];
  /** Anchors below this detector confidence are left out of the box; null (older files) means 0. */
  detector_confidence_thresh: number | null;
}

/** cropzoom_coverage.json: each keypoint's share of its labels inside the training crops. */
export interface CropZoomCoverage {
  coverage: Record<string, number>;
  /** Keypoints under `min`. */
  low: string[];
  min: number;
}

/** suggestCropSize: a fixed crop size from the labeled frames, and the expected coverage. */
export interface CropSizeSuggestion {
  suggested_crop_size: number | null;
  /** Box centres from the detector's predictions, or the labels while it trains. */
  source: 'detector' | 'labels';
  frames: number;
  frame_size: number[] | null;
  /** Each keypoint's share of its labels inside the crop with the chosen setting. */
  coverage: Record<string, number>;
}

/** Below this share of a keypoint's labels inside the crops, the dialog and Models page warn. */
export const MIN_CROP_COVERAGE = 0.95;

/** detector.yaml: a detector trained on some of the project's keypoints. */
export interface DetectorConfig {
  keypoints: string[];
  label_file: string;
}

export interface EnsembleMember {
  id: string;
}

/** EKS smoother; nonlinear needs a multiview project and camera calibration. */
export type EksSmoother = 'linear' | 'nonlinear';

export interface EnsembleConfig {
  members: EnsembleMember[];
  view_names: string[];
  smooth_param: number;
  quantile_keep_pca: number;
  /** Missing in ensemble.yaml files written before #150 (linear). */
  smoother?: EksSmoother;
}

export interface ModelListResponseEntry {
  model_name: string;
  model_relative_path: string;
  model_kind: 'normal' | 'eks';
  config?: ModelConfig;
  ensemble_config?: EnsembleConfig;
  cropzoom_config?: CropZoomConfig | null;
  detector_config?: DetectorConfig | null;
  /** Set for a model without train_status.json that has a checkpoint (trained outside the app). */
  has_checkpoint?: boolean;
  /** A crop-and-zoom pose model's share of labels inside its training crops. */
  cropzoom_coverage?: CropZoomCoverage | null;
  status?: TrainStatus;
}

/**
 * Whether a model can be a crop-and-zoom detector: a single-view, non-context model
 * that is not itself on crops, and has not failed (it may still be training).
 */
export function canBeDetector(m: ModelListResponseEntry): boolean {
  if (m.model_kind !== 'normal' || !m.config || m.cropzoom_config) return false;
  if (typeof m.config.data?.csv_file !== 'string') return false;
  if ((m.config.model?.model_type ?? '').endsWith('_mhcrnn')) return false;
  const status = m.status?.status;
  // No train_status.json: trained outside the app (copied in) if LP saved a checkpoint.
  if (status == null) return m.has_checkpoint === true;
  return status !== 'FAILED' && status !== 'CANCELED';
}

/** Crop-and-zoom pose models that use the given model as their detector. */
export function poseModelsOnDetector(
  models: ModelListResponseEntry[],
  detectorRelativePath: string,
): ModelListResponseEntry[] {
  return models.filter(
    (m) => m.cropzoom_config?.detector === detectorRelativePath,
  );
}

export interface ModelListResponse {
  models: ModelListResponseEntry[];
}

export class mc_util {
  constructor(private m: ModelListResponseEntry) {}
  get c() {
    return this.m.config;
  }
  get isEks(): boolean {
    return this.m.model_kind === 'eks';
  }
  get type(): ModelType | 'EKS' {
    if (this.isEks) return 'EKS';
    if ((this.c!.model.losses_to_use?.length ?? 0) > 0) {
      return this.c!.model.model_type.endsWith('mhcrnn')
        ? ModelType.S_SUP_CTX
        : ModelType.S_SUP;
    } else {
      return this.c!.model.model_type.endsWith('mhcrnn')
        ? ModelType.SUP_CTX
        : ModelType.SUP;
    }
  }
  get createdAt(): string | undefined {
    if (this.isEks) {
      return (this.m.ensemble_config as any)?.creation_datetime;
    }
    return (this.c as any)?.creation_datetime;
  }
  get status(): string {
    if (this.isEks) return 'COMPLETED';
    return this.m.status?.status ?? '';
  }
}
