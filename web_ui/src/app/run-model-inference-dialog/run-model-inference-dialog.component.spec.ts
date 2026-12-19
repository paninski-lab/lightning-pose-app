import { TestBed } from '@angular/core/testing';
import { RunModelInferenceDialogComponent } from './run-model-inference-dialog.component';
import { SessionService } from '../session.service';
import { ProjectInfoService } from '../project-info.service';
import { NEVER, Observable, of } from 'rxjs';
import { signal } from '@angular/core';
import { provideRouter } from '@angular/router';
import { ActiveTaskService } from '../active-task.service';

describe('RunModelInferenceDialogComponent', () => {
  async function setup(
    framesAtATime: number | null,
    stream: Observable<unknown> = NEVER,
    gpuHolderText = '',
  ) {
    const sessionService = {
      listModels: jasmine.createSpy('listModels').and.resolveTo({
        models: [
          {
            model_relative_path: 'm1',
            model_name: 'm1',
            model_kind: 'normal',
            status: { status: 'COMPLETED' },
          },
        ],
      }),
      resolveInference: jasmine.createSpy('resolveInference').and.resolveTo({
        runs: [{ model: 'm1', session: 's1', kind: 'normal' }],
        skipped_count: 0,
        blocked: [],
        framesAtATime,
      }),
      getActiveInferenceTask: jasmine
        .createSpy('getActiveInferenceTask')
        .and.resolveTo({ taskId: null }),
      inferTask: jasmine.createSpy('inferTask').and.resolveTo({ taskId: 't1' }),
      streamTaskProgress: jasmine
        .createSpy('streamTaskProgress')
        .and.returnValue(stream),
    };
    await TestBed.configureTestingModule({
      imports: [RunModelInferenceDialogComponent],
      providers: [
        { provide: SessionService, useValue: sessionService },
        {
          provide: ProjectInfoService,
          useValue: { globalContext: () => null },
        },
        {
          provide: ActiveTaskService,
          useValue: { gpuHolderText: signal(gpuHolderText) },
        },
        provideRouter([]),
      ],
    }).compileComponents();
    const fixture = TestBed.createComponent(RunModelInferenceDialogComponent);
    fixture.autoDetectChanges();
    await fixture.whenStable();
    const el: HTMLElement = fixture.nativeElement;
    const field = el.querySelector(
      'input[aria-label="Frames at a time"]',
    ) as HTMLInputElement;
    const run = Array.from(el.querySelectorAll('button')).find(
      (b) => b.textContent?.trim() === 'Run',
    ) as HTMLButtonElement;
    return { fixture, sessionService, field, run };
  }

  it('prefills Frames at a time with the automatic value; left as is, each model uses its own', async () => {
    const { fixture, sessionService, field, run } = await setup(8);
    expect(field.value).toBe('8');

    run.click();
    await fixture.whenStable();
    expect(sessionService.inferTask).toHaveBeenCalledWith(
      ['m1'],
      ['all'],
      [],
      null,
    );
  });

  it('says which steps failed when the task finished with errors', async () => {
    const { fixture, run } = await setup(
      8,
      of({
        type: 'status',
        taskId: 't1',
        status: 'COMPLETED',
        completed: 1,
        total: 1,
        error: '1 steps failed: litpose predict failed for m1 on s1',
      }),
    );
    run.click();
    await fixture.whenStable();
    const el: HTMLElement = fixture.nativeElement;
    const alert = el.querySelector('[role="alert"]');
    expect(alert?.textContent).toContain('litpose predict failed for m1 on s1');
    expect(el.textContent).not.toContain('Inference completed');
  });

  it('runs with a changed Frames at a time', async () => {
    const { fixture, sessionService, field, run } = await setup(96);
    field.value = '24';
    field.dispatchEvent(new Event('input'));
    await fixture.whenStable();

    run.click();
    await fixture.whenStable();
    expect(sessionService.inferTask).toHaveBeenCalledWith(
      ['m1'],
      ['all'],
      [],
      24,
    );
  });

  it('will not run with fewer than 1 frame at a time', async () => {
    const { fixture, sessionService, field, run } = await setup(8);
    field.value = '0';
    field.dispatchEvent(new Event('input'));
    await fixture.whenStable();

    expect(run.disabled).toBeTrue();
    expect(sessionService.inferTask).not.toHaveBeenCalled();
  });

  it('while waiting for the GPU, names what holds it and links to the Jobs screen', async () => {
    const waiting = new Observable((sub) => {
      sub.next({ type: 'status', status: 'WAITING', completed: 0, total: 1 });
    });
    const { fixture, run } = await setup(
      8,
      waiting,
      'inference for mighty-mouse-tiny is running in another LPA server',
    );
    run.click();
    await fixture.whenStable();

    const el: HTMLElement = fixture.nativeElement;
    const message = el.querySelector('[data-testid="waiting-for-gpu"]');
    expect(message?.textContent).toContain('inference for mighty-mouse-tiny');
    const link = message?.querySelector('a') as HTMLAnchorElement;
    expect(link.getAttribute('href')).toBe('/jobs');
  });
});
