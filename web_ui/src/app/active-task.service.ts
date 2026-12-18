import { computed, inject, Injectable, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import {
  catchError,
  defer,
  filter,
  of,
  race,
  repeat,
  Subject,
  timer,
} from 'rxjs';
import { RpcService } from './rpc.service';
import { describeGpuHolder, EMPTY_SNAPSHOT, JobsSnapshot } from './jobs';

export type TaskType = 'inference' | 'training';

export interface ActiveTaskResponse {
  taskId: string | null;
  type?: TaskType;
  projectKey?: string;
}

/** How often listJobs is asked: in the background, and while the Jobs screen is open. */
export const SLOW_POLL_MS = 5000;
export const FAST_POLL_MS = 2000;

@Injectable({
  providedIn: 'root',
})
/**
 * Polls listJobs (every 5 s, every 2 s while the Jobs screen is open) and exposes the
 * jobs on this machine, the job holding the GPU (activeTask), and Stop.
 */
export class ActiveTaskService {
  private rpc = inject(RpcService);
  private period = SLOW_POLL_MS;
  private refresh$ = new Subject<void>();
  /** A Stop finished while a list was in flight: list again as soon as it returns. */
  private refreshWanted = false;

  readonly snapshot = signal<JobsSnapshot>(EMPTY_SNAPSHOT);

  /** The job holding the GPU, or null when it is free. */
  readonly activeTask = computed<ActiveTaskResponse | null>(() => {
    const gpu = this.snapshot().gpu;
    if (!gpu) return null;
    return {
      taskId: gpu.taskId,
      type: gpu.type ?? undefined,
      projectKey: gpu.projectKey ?? undefined,
    };
  });

  /** "training m1 for mice is running": what a job waiting for the GPU waits on. */
  readonly gpuHolderText = computed(() => describeGpuHolder(this.snapshot()));

  constructor() {
    // Ask, wait for the answer, then wait the period (cut short by a Stop or a change of
    // pace) before asking again: a slow answer is used rather than dropped, and requests
    // never pile up.
    defer(() => {
      this.refreshWanted = false;
      return this.rpc.call('listJobs', {}) as Promise<JobsSnapshot>;
    })
      .pipe(
        catchError(() => of(null)),
        repeat({
          delay: () =>
            this.refreshWanted ? of(0) : race(timer(this.period), this.refresh$),
        }),
        filter((snapshot): snapshot is JobsSnapshot => snapshot !== null),
        takeUntilDestroyed(),
      )
      .subscribe((snapshot) => this.snapshot.set(snapshot));
  }

  /** Ask every 2 s (the Jobs screen is open) or every 5 s. */
  setFastPolling(fast: boolean): void {
    const ms = fast ? FAST_POLL_MS : SLOW_POLL_MS;
    if (this.period === ms) return;
    this.period = ms;
    // Going fast asks now (or right after the answer in flight).
    if (fast) this.refresh$.next();
  }

  /** Stop a job listed by listJobs, then list again. */
  async stop(jobId: string): Promise<void> {
    try {
      await this.rpc.call('stopJob', { id: jobId });
    } finally {
      this.refreshWanted = true;
      this.refresh$.next();
    }
  }
}
