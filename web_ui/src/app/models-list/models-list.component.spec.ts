import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import {
  ActivatedRoute,
  convertToParamMap,
  provideRouter,
} from '@angular/router';
import { of } from 'rxjs';
import { ModelsListComponent } from './models-list.component';
import { SessionService } from '../session.service';
import { ProjectInfoService } from '../project-info.service';
import { ModelListResponseEntry } from '../modelconf';

function entry(
  path: string,
  kind: ModelListResponseEntry['model_kind'],
): ModelListResponseEntry {
  const config =
    kind === 'normal'
      ? ({
          model: { model_type: 'heatmap' },
        } as ModelListResponseEntry['config'])
      : undefined;
  return {
    model_name: path,
    model_relative_path: path,
    model_kind: kind,
    config,
  };
}

describe('ModelsListComponent', () => {
  it('offers no Rename for a pre-trained model, whose folder is named for it', async () => {
    TestBed.configureTestingModule({
      imports: [ModelsListComponent],
      providers: [
        provideRouter([]),
        {
          provide: ActivatedRoute,
          useValue: { queryParamMap: of(convertToParamMap({})) },
        },
        {
          provide: SessionService,
          useValue: {
            listModels: () =>
              Promise.resolve({
                models: [
                  entry('mightymouse-v14-base', 'pretrained'),
                  entry('trained', 'normal'),
                ],
              }),
          },
        },
        {
          provide: ProjectInfoService,
          useValue: { projectContext: signal(null) },
        },
      ],
    });
    const fixture = TestBed.createComponent(ModelsListComponent);
    fixture.detectChanges();
    await fixture.componentInstance.reloadModels();
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('[aria-label="Rename trained"]')).not.toBeNull();
    expect(
      el.querySelector('[aria-label="Rename mightymouse-v14-base"]'),
    ).toBeNull();
    fixture.destroy();
  });
});
