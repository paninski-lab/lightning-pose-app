import { describeGpuHolder, JobsSnapshot } from './jobs';
import { makeJob } from './jobs.testing';

describe('describeGpuHolder', () => {
  it('is empty when the GPU is free', () => {
    expect(describeGpuHolder({ gpu: null, jobs: [], finished: [] })).toBe('');
  });

  it('names the kind, model and project of a listed holder', () => {
    const snapshot: JobsSnapshot = {
      gpu: { taskId: 'train:mice:cz1', type: 'training', projectKey: 'mice', pid: 1, startedAt: 0, ours: true },
      jobs: [makeJob({ id: 'train:mice:cz1', kind: 'training', model: 'cz1' })],
      finished: [],
    };
    expect(describeGpuHolder(snapshot)).toBe('training cz1 for mice is running');
  });

  it("says when another server's job holds it", () => {
    const snapshot: JobsSnapshot = {
      gpu: { taskId: 'abc', type: 'inference', projectKey: 'mighty-mouse-tiny', pid: 1, startedAt: 0, ours: false },
      jobs: [],
      finished: [],
    };
    expect(describeGpuHolder(snapshot)).toBe(
      'inference for mighty-mouse-tiny is running in another LPA server',
    );
  });
});
