import { TestBed } from '@angular/core/testing';
import { ModelDeleteDialogComponent } from './model-delete-dialog.component';
import { SessionService } from '../../session.service';
import { ToastService } from '../../toast.service';

describe('ModelDeleteDialogComponent', () => {
  async function open(dependents: string[]) {
    await TestBed.configureTestingModule({
      imports: [ModelDeleteDialogComponent],
      providers: [
        {
          provide: SessionService,
          useValue: jasmine.createSpyObj('SessionService', ['deleteModel']),
        },
        {
          provide: ToastService,
          useValue: jasmine.createSpyObj('ToastService', ['showToast']),
        },
      ],
    }).compileComponents();
    const fixture = TestBed.createComponent(ModelDeleteDialogComponent);
    fixture.componentRef.setInput('modelRelativePath', 'det');
    fixture.componentRef.setInput('poseModelsOnIt', dependents);
    fixture.detectChanges();
    return fixture;
  }

  it('warns before deleting a detector that crop-and-zoom pose models use, naming them', async () => {
    const fixture = await open(['pose_a', 'nested/pose_b']);
    const warning = (fixture.nativeElement as HTMLElement).querySelector(
      '[role="alert"]',
    );
    expect(warning).toBeTruthy();
    expect(warning!.textContent).toContain('pose_a');
    expect(warning!.textContent).toContain('nested/pose_b');
  });

  it('shows no warning for a model nothing depends on', async () => {
    const fixture = await open([]);
    expect(
      (fixture.nativeElement as HTMLElement).querySelector('[role="alert"]'),
    ).toBeNull();
  });
});
