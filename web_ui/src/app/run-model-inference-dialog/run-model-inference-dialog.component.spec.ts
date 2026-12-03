import { TestBed } from '@angular/core/testing';
import { RunModelInferenceDialogComponent } from './run-model-inference-dialog.component';
import { SessionService } from '../session.service';
import { ProjectInfoService } from '../project-info.service';

describe('RunModelInferenceDialogComponent', () => {
  it('says which crop-and-zoom models will not run, and why', async () => {
    const session = jasmine.createSpyObj('SessionService', [
      'listModels',
      'resolveInference',
      'getActiveInferenceTask',
    ]);
    session.listModels.and.returnValue(
      Promise.resolve({
        models: [
          {
            model_name: 'pose',
            model_relative_path: 'pose',
            model_kind: 'normal',
            config: { model: { model_type: 'heatmap', losses_to_use: [] } },
            status: { status: 'COMPLETED' },
          },
        ],
      }),
    );
    session.resolveInference.and.returnValue(
      Promise.resolve({
        runs: [],
        skipped_count: 0,
        blocked: [
          "pose skipped: Detector model 'det' was not found (deleted or renamed?).",
        ],
      }),
    );
    session.getActiveInferenceTask.and.returnValue(
      Promise.resolve({ taskId: null }),
    );
    await TestBed.configureTestingModule({
      imports: [RunModelInferenceDialogComponent],
      providers: [
        { provide: SessionService, useValue: session },
        {
          provide: ProjectInfoService,
          useValue: { globalContext: () => null },
        },
      ],
    }).compileComponents();
    const fixture = TestBed.createComponent(RunModelInferenceDialogComponent);
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    const el = fixture.nativeElement as HTMLElement;
    const alert = el.querySelector('[data-testid="blocked-models"]');
    expect(alert?.textContent).toContain("Detector model 'det' was not found");
    expect(el.textContent).not.toContain('All up to date');
  });
});
