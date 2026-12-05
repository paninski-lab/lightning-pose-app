import { ComponentFixture, TestBed } from '@angular/core/testing';

import { LabelFilesPanelComponent } from './label-files-panel.component';
import { ProjectInfoService } from '../project-info.service';
import { RpcService } from '../rpc.service';
import { ToastService } from '../toast.service';

describe('LabelFilesPanelComponent — Sort Selected', () => {
  let fixture: ComponentFixture<LabelFilesPanelComponent>;
  let rpcCall: jasmine.Spy;
  let showToast: jasmine.Spy;

  beforeEach(async () => {
    rpcCall = jasmine.createSpy('call').and.callFake(async (method: string) => {
      if (method === 'rglob') {
        return { entries: [{ path: 'CollectedData.csv' }] };
      }
      if (method === 'sortLabelFile') {
        return { changed: true, paths: [], message: 'Sorted.' };
      }
      return { items: [] };
    });
    showToast = jasmine.createSpy('showToast');

    await TestBed.configureTestingModule({
      imports: [LabelFilesPanelComponent],
      providers: [
        {
          provide: ProjectInfoService,
          useValue: {
            projectContext: () => ({
              key: 'proj',
              projectInfo: { data_dir: '/data', model_dir: '/data/models' },
            }),
          },
        },
        { provide: RpcService, useValue: { call: rpcCall } },
        { provide: ToastService, useValue: { showToast } },
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(LabelFilesPanelComponent);
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
  });

  function sortButton(): HTMLButtonElement {
    return Array.from(
      fixture.nativeElement.querySelectorAll(
        'button',
      ) as NodeListOf<HTMLButtonElement>,
    ).find((b) => b.textContent!.trim() === 'Sort Selected')!;
  }

  it('sorts the selected label file on disk and says so', async () => {
    expect(sortButton().disabled).toBeTrue();

    (fixture.nativeElement.querySelector('tbody tr') as HTMLElement).click();
    fixture.detectChanges();
    sortButton().click();
    await fixture.whenStable();

    expect(rpcCall).toHaveBeenCalledWith('sortLabelFile', {
      projectKey: 'proj',
      path: '/data/CollectedData.csv',
    });
    expect(showToast).toHaveBeenCalledWith(
      jasmine.objectContaining({ content: 'Sorted.', variant: 'success' }),
    );
  });
});
