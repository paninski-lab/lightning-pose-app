import { TestBed } from '@angular/core/testing';
import { CUSTOM_ELEMENTS_SCHEMA, signal } from '@angular/core';
import { FileManagerPageComponent } from './file-manager-page.component';
import { ProjectInfoService } from '../project-info.service';
import { CalibrationFilesPanelComponent } from './calibration-files-panel.component';
import { LabelFilesPanelComponent } from './label-files-panel.component';
import { LabeledDataPanelComponent } from './labeled-data-panel.component';
import { ModelFilesPanelComponent } from './model-files-panel.component';
import { ProjectVideosComponent } from './project-videos/project-videos.component';

describe('FileManagerPageComponent', () => {
  function render(pretrained: string | null): HTMLElement {
    TestBed.configureTestingModule({
      imports: [FileManagerPageComponent],
      providers: [
        {
          provide: ProjectInfoService,
          useValue: {
            projectContext: signal({ key: 'p', projectInfo: { pretrained } }),
          },
        },
      ],
    });
    TestBed.overrideComponent(FileManagerPageComponent, {
      remove: {
        imports: [
          LabelFilesPanelComponent,
          ProjectVideosComponent,
          LabeledDataPanelComponent,
          ModelFilesPanelComponent,
          CalibrationFilesPanelComponent,
        ],
      },
      add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
    });
    const fixture = TestBed.createComponent(FileManagerPageComponent);
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  it('an inference-only project has no label panels', () => {
    const el = render('mightymouse');
    expect(el.querySelector('app-label-files-panel')).toBeNull();
    expect(el.querySelector('app-labeled-data-panel')).toBeNull();
    expect(el.querySelector('app-project-videos')).not.toBeNull();
    expect(el.querySelector('app-model-files-panel')).not.toBeNull();
  });

  it('a regular project shows them', () => {
    const el = render(null);
    expect(el.querySelector('app-label-files-panel')).not.toBeNull();
    expect(el.querySelector('app-labeled-data-panel')).not.toBeNull();
  });
});
