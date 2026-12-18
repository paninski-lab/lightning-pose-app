import { TestBed } from '@angular/core/testing';
import { CUSTOM_ELEMENTS_SCHEMA, signal } from '@angular/core';
import { ModelsPageComponent } from './models-page.component';
import { ProjectInfoService } from '../project-info.service';
import { ModelsListComponent } from '../models-list/models-list.component';
import { ModelDetailComponent } from './model-detail/model-detail.component';
import { PretrainedModelsPanelComponent } from './pretrained-models-panel/pretrained-models-panel.component';

describe('ModelsPageComponent', () => {
  function render(pretrained: string | null): HTMLElement {
    TestBed.configureTestingModule({
      imports: [ModelsPageComponent],
      providers: [
        {
          provide: ProjectInfoService,
          useValue: {
            projectContext: signal({ key: 'mm', projectInfo: { pretrained } }),
          },
        },
      ],
    });
    TestBed.overrideComponent(ModelsPageComponent, {
      remove: {
        imports: [
          ModelsListComponent,
          ModelDetailComponent,
          PretrainedModelsPanelComponent,
        ],
      },
      add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
    });
    const fixture = TestBed.createComponent(ModelsPageComponent);
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  const buttons = (el: HTMLElement) =>
    Array.from(el.querySelectorAll('button')).map((b) => b.textContent!.trim());

  it('an inference-only project offers its pre-trained models and no New model', () => {
    const el = render('mightymouse');
    expect(el.querySelector('app-pretrained-models-panel')).not.toBeNull();
    expect(buttons(el)).not.toContain('New model');
    expect(buttons(el)).toContain('Run inference on all sessions');
  });

  it('a regular project keeps New model and has no pre-trained panel', () => {
    const el = render(null);
    expect(el.querySelector('app-pretrained-models-panel')).toBeNull();
    expect(buttons(el)).toContain('New model');
  });
});
