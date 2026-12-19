import { TestBed } from '@angular/core/testing';
import { CUSTOM_ELEMENTS_SCHEMA, signal } from '@angular/core';
import { provideRouter } from '@angular/router';
import { ProjectHomePageComponent } from './project-home-page.component';
import { ProjectInfoService } from '../project-info.service';
import { SessionImportComponent } from '../session-import/session-import.component';

describe('ProjectHomePageComponent', () => {
  function render(pretrained: string | null) {
    TestBed.configureTestingModule({
      imports: [ProjectHomePageComponent],
      providers: [
        provideRouter([]),
        {
          provide: ProjectInfoService,
          useValue: {
            projectContext: signal({ key: 'p', projectInfo: { pretrained } }),
          },
        },
      ],
    });
    TestBed.overrideComponent(ProjectHomePageComponent, {
      remove: { imports: [SessionImportComponent] },
      add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
    });
    const fixture = TestBed.createComponent(ProjectHomePageComponent);
    fixture.detectChanges();
    return fixture;
  }

  const card = (el: HTMLElement, label: string) =>
    el.querySelector(`[aria-label="${label}"]`) as HTMLElement | null;

  it('an inference-only project has Import videos in place of the Labeler', () => {
    const fixture = render('mightymouse');
    const el: HTMLElement = fixture.nativeElement;
    expect(card(el, 'Labeler')).toBeNull();
    expect(card(el, 'Models')).not.toBeNull();
    expect(el.querySelector('app-session-import')).toBeNull();

    card(el, 'Import videos')!.click();
    fixture.detectChanges();
    expect(el.querySelector('app-session-import')).not.toBeNull();
  });

  it('a regular project keeps the Labeler and has no Import videos card', () => {
    const el: HTMLElement = render(null).nativeElement;
    expect(card(el, 'Labeler')).not.toBeNull();
    expect(card(el, 'Import videos')).toBeNull();
  });
});
