/** What listJobs returns (#250), and how the Jobs screen and dialogs word it. */

export type JobKind =
  | 'inference'
  | 'training'
  | 'transcode'
  | 'extract_frames'
  | 'download'
  | 'recommend';

export type JobState =
  | 'PENDING'
  | 'WAITING'
  | 'RUNNING'
  | 'COMPLETED'
  | 'FAILED'
  | 'STOPPED';

export interface Job {
  id: string;
  kind: JobKind;
  /** Training or inference: needs the GPU. */
  gpu: boolean;
  projectKey: string | null;
  model: string | null;
  inputs: string | null;
  state: JobState;
  /** Epoch seconds: when it was asked for. */
  queuedAt?: number | null;
  /** Epoch seconds: when it started running; null while it waits. */
  startedAt: number | null;
  finishedAt: number | null;
  completed: number | null;
  total: number | null;
  /** What completed/total count: steps, epochs, frames. */
  unit: string | null;
  message: string | null;
  error: string | null;
  /** A pending crop-and-zoom pose model: the detector it waits for. */
  waitsOn?: string | null;
  canStop: boolean;
}

/** The job holding the GPU, from the machine-wide task file. */
export interface GpuHolder {
  taskId: string;
  type: 'inference' | 'training' | null;
  projectKey: string | null;
  /** The process holding it. */
  pid: number | null;
  startedAt: number | null;
  /** False: another LPA server on this machine started it. */
  ours: boolean;
}

export interface JobsSnapshot {
  gpu: GpuHolder | null;
  jobs: Job[];
  finished: Job[];
  /** Projects whose models could not be read (a dropped network share). */
  errors?: string[];
}

export const EMPTY_SNAPSHOT: JobsSnapshot = { gpu: null, jobs: [], finished: [] };

/** Pending crop-and-zoom pose models that wait on this training run as their detector:
 * they fail once it is stopped. */
export function modelsWaitingOn(snapshot: JobsSnapshot, job: Job): string[] {
  if (job.kind !== 'training' || !job.model) return [];
  return snapshot.jobs
    .filter(
      (j) =>
        j.kind === 'training' &&
        j.projectKey === job.projectKey &&
        j.waitsOn === job.model,
    )
    .map((j) => j.model ?? '');
}

const KIND_LABEL: Record<JobKind, string> = {
  inference: 'Inference',
  training: 'Training',
  transcode: 'Transcode',
  extract_frames: 'Frame extraction',
  download: 'Pre-trained model download',
  recommend: 'Recommend settings',
};

export function kindLabel(kind: JobKind): string {
  return KIND_LABEL[kind] ?? kind;
}

/** The listed job that holds the GPU, if it is one of the listed jobs. */
export function holderJob(snapshot: JobsSnapshot): Job | undefined {
  const id = snapshot.gpu?.taskId;
  return id ? snapshot.jobs.find((j) => j.id === id) : undefined;
}

/**
 * What holds the GPU, in words: "training cz-pose-01 for mice is running", or
 * "inference for mighty-mouse-tiny is running in another LPA server". Empty when free.
 */
export function describeGpuHolder(snapshot: JobsSnapshot): string {
  const gpu = snapshot.gpu;
  if (!gpu) return '';
  const job = holderJob(snapshot);
  const kind = gpu.type ?? job?.kind ?? 'a job';
  const model = job?.model ? ` ${job.model}` : '';
  const project = gpu.projectKey ? ` for ${gpu.projectKey}` : '';
  const where = gpu.ours ? '' : ' in another LPA server';
  return `${kind}${model}${project} is running${where}`;
}

/** Running and waiting jobs, the count on the header's Jobs button. */
export function unfinishedCount(snapshot: JobsSnapshot): number {
  return snapshot.jobs.length;
}
