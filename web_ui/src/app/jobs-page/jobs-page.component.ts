import {
  ChangeDetectionStrategy,
  Component,
  computed,
  DestroyRef,
  ElementRef,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { DatePipe, NgTemplateOutlet } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { ActiveTaskService } from '../active-task.service';
import { Job, kindLabel, modelsWaitingOn } from '../jobs';

const STATE_LABEL: Record<Job['state'], string> = {
  PENDING: 'Pending',
  WAITING: 'Waiting for GPU',
  RUNNING: 'Running',
  COMPLETED: 'Completed',
  FAILED: 'Failed',
  STOPPED: 'Stopped',
};

const STATE_BADGE: Record<Job['state'], string> = {
  PENDING: 'badge-ghost',
  WAITING: 'badge-warning',
  RUNNING: 'badge-success',
  COMPLETED: 'badge-ghost',
  FAILED: 'badge-error',
  STOPPED: 'badge-ghost',
};

/**
 * The Jobs screen (#250): what runs and waits on this machine, and Stop.
 * Lists this server's jobs and every training run; another server's job shows only
 * when it holds the GPU.
 */
@Component({
  selector: 'app-jobs-page',
  imports: [DatePipe, NgTemplateOutlet],
  templateUrl: './jobs-page.component.html',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class JobsPageComponent {
  private taskService = inject(ActiveTaskService);
  private confirmDialog =
    viewChild.required<ElementRef<HTMLDialogElement>>('confirmDialog');

  protected kindLabel = kindLabel;
  protected stateLabel = (state: Job['state']) => STATE_LABEL[state] ?? state;
  protected stateBadge = (state: Job['state']) => STATE_BADGE[state] ?? '';

  protected snapshot = this.taskService.snapshot;
  protected gpuJobs = computed(() => this.snapshot().jobs.filter((j) => j.gpu));
  protected otherJobs = computed(() => this.snapshot().jobs.filter((j) => !j.gpu));
  protected finished = computed(() => this.snapshot().finished);
  /** The GPU holder when another LPA server started it. */
  protected foreignHolder = computed(() => {
    const gpu = this.snapshot().gpu;
    return gpu && !gpu.ours ? gpu : null;
  });
  protected holderText = this.taskService.gpuHolderText;
  protected readErrors = computed(() => this.snapshot().errors ?? []);
  /** Pose models that fail if the run in the Stop question (their detector) stops. */
  protected dependents = computed(() => {
    const job = this.pendingStop();
    return job ? modelsWaitingOn(this.snapshot(), job) : [];
  });
  protected nothing = computed(
    () => this.snapshot().jobs.length === 0 && !this.foreignHolder(),
  );

  protected pendingStop = signal<Job | null>(null);
  protected stopping = signal(false);
  protected stopError = signal<string | null>(null);

  constructor() {
    this.taskService.setFastPolling(true);
    inject(DestroyRef).onDestroy(() => this.taskService.setFastPolling(false));
  }

  protected holdsGpu(job: Job): boolean {
    return this.snapshot().gpu?.taskId === job.id;
  }

  /** "training m1", "transcode videos/a.mp4": names the job in the Stop question. */
  protected jobName(job: Job): string {
    const what = job.model ?? job.inputs;
    return what ? `${kindLabel(job.kind)} ${what}` : kindLabel(job.kind);
  }

  protected askStop(job: Job): void {
    this.stopError.set(null);
    this.pendingStop.set(job);
    this.confirmDialog().nativeElement.showModal();
  }

  protected cancelStop(): void {
    this.confirmDialog().nativeElement.close();
    this.pendingStop.set(null);
  }

  protected async confirmStop(): Promise<void> {
    const job = this.pendingStop();
    if (!job) return;
    this.stopping.set(true);
    try {
      await this.taskService.stop(job.id);
    } catch (e) {
      const detail = e instanceof HttpErrorResponse ? e.error?.detail : null;
      this.stopError.set(
        `Could not stop ${this.jobName(job)}: ${detail ?? 'the server did not answer'}`,
      );
    } finally {
      this.stopping.set(false);
      this.cancelStop();
    }
  }
}
