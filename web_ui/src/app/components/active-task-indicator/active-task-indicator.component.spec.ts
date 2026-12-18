import { computed, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { ActiveTaskIndicatorComponent } from './active-task-indicator.component';
import { ActiveTaskService } from '../../active-task.service';
import { ProjectInfoService } from '../../project-info.service';
import { JobsSnapshot } from '../../jobs';
import { makeJob } from '../../jobs.testing';

describe('ActiveTaskIndicatorComponent', () => {
  async function setup(snapshot: JobsSnapshot) {
    const snap = signal(snapshot);
    await TestBed.configureTestingModule({
      imports: [ActiveTaskIndicatorComponent],
      providers: [
        provideRouter([]),
        {
          provide: ActiveTaskService,
          useValue: {
            snapshot: snap,
            activeTask: computed(() => (snap().gpu ? { taskId: snap().gpu!.taskId } : null)),
          },
        },
        { provide: ProjectInfoService, useValue: { projectContext: () => null } },
      ],
    }).compileComponents();
    const fixture = TestBed.createComponent(ActiveTaskIndicatorComponent);
    fixture.autoDetectChanges();
    await fixture.whenStable();
    return fixture.nativeElement as HTMLElement;
  }

  it('is a Jobs link to the Jobs screen, even when nothing runs', async () => {
    const el = await setup({ gpu: null, jobs: [], finished: [] });
    const link = el.querySelector('a[aria-label="Jobs"]') as HTMLAnchorElement;
    expect(link.getAttribute('href')).toBe('/jobs');
    expect(el.querySelector('[data-testid="jobs-count"]')).toBeNull();
  });

  it('counts running and waiting jobs', async () => {
    const el = await setup({
      gpu: { taskId: 'j1', type: 'inference', projectKey: 'mice', pid: 1, startedAt: 0, ours: true },
      jobs: [makeJob({ id: 'j1' }), makeJob({ id: 'j2', state: 'WAITING' })],
      finished: [],
    });
    expect(el.querySelector('[data-testid="jobs-count"]')?.textContent?.trim()).toBe('2');
  });
});
