import { TestBed } from '@angular/core/testing';
import { ModelDeleteDialogComponent } from './model-delete-dialog.component';
import { SessionService } from '../../session.service';
import { ToastService } from '../../toast.service';

describe('ModelDeleteDialogComponent', () => {
  it('warns before deleting a detector, naming its crop-and-zoom pose models', async () => {
    const cz = (name: string, detector: string) => ({
      model_relative_path: name,
      cropzoom_config: { detector },
    });
    const listModels = jasmine.createSpy().and.resolveTo({
      models: [cz('pose1', 'det'), cz('pose2', 'det'), cz('other', 'det2')],
    });
    await TestBed.configureTestingModule({
      imports: [ModelDeleteDialogComponent],
      providers: [
        { provide: SessionService, useValue: { listModels } },
        { provide: ToastService, useValue: {} },
      ],
    }).compileComponents();
    const fixture = TestBed.createComponent(ModelDeleteDialogComponent);
    fixture.componentRef.setInput('modelRelativePath', 'det');
    fixture.autoDetectChanges();
    await fixture.whenStable();
    const alert = fixture.nativeElement.querySelector('[role="alert"]');
    expect(alert.textContent).toContain('pose1, pose2');
    expect(alert.textContent).not.toContain('other');
  });
});
