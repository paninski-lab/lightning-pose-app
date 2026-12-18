import { computed, signal } from '@angular/core';
import { provideRouter } from '@angular/router';
import type { Meta, StoryObj } from '@storybook/angular';
import { applicationConfig, moduleMetadata } from '@storybook/angular';
import { ActiveTaskIndicatorComponent } from './active-task-indicator.component';
import { ActiveTaskService } from '../../active-task.service';
import { ProjectInfoService } from '../../project-info.service';
import { EMPTY_SNAPSHOT, Job, JobsSnapshot } from '../../jobs';

const job = (id: string, kind: Job['kind'], state: Job['state']): Job => ({
  id,
  kind,
  gpu: kind === 'training' || kind === 'inference',
  projectKey: 'mice',
  model: 'm1',
  inputs: null,
  state,
  startedAt: null,
  finishedAt: null,
  completed: null,
  total: null,
  unit: null,
  message: null,
  error: null,
  canStop: true,
});

function withSnapshot(snapshot: JobsSnapshot) {
  const s = signal(snapshot);
  return moduleMetadata({
    providers: [
      {
        provide: ActiveTaskService,
        useValue: {
          snapshot: s,
          activeTask: computed(() =>
            s().gpu ? { taskId: s().gpu!.taskId, type: s().gpu!.type, projectKey: s().gpu!.projectKey } : null,
          ),
        },
      },
      { provide: ProjectInfoService, useValue: { projectContext: signal(null) } },
    ],
  });
}

const meta: Meta<ActiveTaskIndicatorComponent> = {
  title: 'Components/ActiveTaskIndicator',
  component: ActiveTaskIndicatorComponent,
  tags: ['autodocs'],
  decorators: [applicationConfig({ providers: [provideRouter([])] })],
};

export default meta;
type Story = StoryObj<ActiveTaskIndicatorComponent>;

export const None: Story = { decorators: [withSnapshot(EMPTY_SNAPSHOT)] };

export const Training: Story = {
  decorators: [
    withSnapshot({
      gpu: { taskId: 'train:mice:m1', type: 'training', projectKey: 'mice', pid: 1, startedAt: 0, ours: true },
      jobs: [job('train:mice:m1', 'training', 'RUNNING'), job('i1', 'inference', 'WAITING')],
      finished: [],
    }),
  ],
};

export const HeldByAnotherServer: Story = {
  decorators: [
    withSnapshot({
      gpu: { taskId: 'abc', type: 'inference', projectKey: 'mighty-mouse-tiny', pid: 1, startedAt: 0, ours: false },
      jobs: [],
      finished: [],
    }),
  ],
};
