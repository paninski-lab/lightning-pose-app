import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ActiveTaskService } from '../../active-task.service';
import { ProjectInfoService } from '../../project-info.service';
import { unfinishedCount } from '../../jobs';

/** The header's Jobs button: opens the Jobs screen; bars while the GPU is held. */
@Component({
  selector: 'app-active-task-indicator',
  imports: [RouterLink],
  templateUrl: './active-task-indicator.component.html',
  styleUrl: './active-task-indicator.component.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ActiveTaskIndicatorComponent {
  taskService = inject(ActiveTaskService);
  projectInfoService = inject(ProjectInfoService);

  protected count = computed(() => unfinishedCount(this.taskService.snapshot()));

  protected tooltipText = computed(() => {
    const task = this.taskService.activeTask();
    if (!task) {
      const n = this.count();
      return n ? `${n} job${n === 1 ? '' : 's'} running or waiting` : 'No jobs running';
    }

    let baseText = 'Active task';
    if (task.type === 'training') baseText = 'Training a model';
    if (task.type === 'inference') baseText = 'Running inference';
    if (this.taskService.snapshot().gpu?.ours === false) {
      baseText += ' in another LPA server';
    }

    const currentProjectKey = this.projectInfoService.projectContext()?.key;
    if (task.projectKey && task.projectKey !== currentProjectKey) {
      return `${baseText} (Project: ${task.projectKey})`;
    }
    return baseText;
  });
}
