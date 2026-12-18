import { Job } from './jobs';

/** A listed job for specs and stories; override what the case needs. */
export function makeJob(over: Partial<Job> = {}): Job {
  return {
    id: 'j1',
    kind: 'inference',
    gpu: true,
    projectKey: 'mice',
    model: null,
    inputs: null,
    state: 'RUNNING',
    startedAt: null,
    finishedAt: null,
    completed: null,
    total: null,
    unit: null,
    message: null,
    error: null,
    canStop: true,
    ...over,
  };
}
