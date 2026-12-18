import { computed, inject, Injectable, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import {
  BehaviorSubject,
  catchError,
  EMPTY,
  from,
  merge,
  Subject,
  switchMap,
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
  private period$ = new BehaviorSubject(SLOW_POLL_MS);
  private refresh$ = new Subject<void>();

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
    // A change of pace asks at once, and so does a Stop.
    merge(this.period$.pipe(switchMap((ms) => timer(0, ms))), this.refresh$)
      .pipe(
        switchMap(() =>
          from(this.rpc.call('listJobs', {}) as Promise<JobsSnapshot>).pipe(
            catchError(() => EMPTY),
          ),
        ),
        takeUntilDestroyed(),
      )
      .subscribe((snapshot) => this.snapshot.set(snapshot));
  }

  /** Ask every 2 s (the Jobs screen is open) or every 5 s. */
  setFastPolling(fast: boolean): void {
    const ms = fast ? FAST_POLL_MS : SLOW_POLL_MS;
    if (this.period$.value !== ms) this.period$.next(ms);
  }

  /** Stop a job listed by listJobs, then list again. */
  async stop(jobId: string): Promise<void> {
    try {
      await this.rpc.call('stopJob', { id: jobId });
    } finally {
      this.refresh$.next();
    }
  }
}
