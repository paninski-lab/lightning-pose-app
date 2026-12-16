import { TestBed } from '@angular/core/testing';
import { RunModelInferenceDialogComponent } from './run-model-inference-dialog.component';
import { SessionService } from '../session.service';
import { ProjectInfoService } from '../project-info.service';
import { NEVER } from 'rxjs';

describe('RunModelInferenceDialogComponent', () => {
  async function setup(framesAtATime: number | null) {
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
        .and.returnValue(NEVER),
    };
    await TestBed.configureTestingModule({
      imports: [RunModelInferenceDialogComponent],
      providers: [
        { provide: SessionService, useValue: sessionService },
        {
          provide: ProjectInfoService,
          useValue: { globalContext: () => null },
        },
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
});
