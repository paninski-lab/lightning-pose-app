import { TestBed } from '@angular/core/testing';
import { ModelDeleteDialogComponent } from './model-delete-dialog.component';
import { SessionService } from '../../session.service';
import { ToastService } from '../../toast.service';

describe('ModelDeleteDialogComponent', () => {
  it('warns before deleting a detector, naming its crop-and-zoom pose models', async () => {
    await TestBed.configureTestingModule({
      imports: [ModelDeleteDialogComponent],
      providers: [
        { provide: SessionService, useValue: {} },
        { provide: ToastService, useValue: {} },
      ],
    }).compileComponents();
    const fixture = TestBed.createComponent(ModelDeleteDialogComponent);
    fixture.componentRef.setInput('modelRelativePath', 'det');
    fixture.detectChanges();
    const alert = () => fixture.nativeElement.querySelector('[role="alert"]');
    expect(alert()).toBeNull();

    fixture.componentRef.setInput('poseModels', ['pose1', 'pose2']);
    fixture.detectChanges();
    expect(alert().textContent).toContain('pose1, pose2');
  });
});
