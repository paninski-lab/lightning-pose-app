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

  const cardLabels = (el: HTMLElement) =>
    Array.from(el.querySelectorAll('.card')).map((c) =>
      c.getAttribute('aria-label'),
    );

  it('an inference-only project has Import videos in place of the Labeler', () => {
    const fixture = render('mightymouse');
    const el: HTMLElement = fixture.nativeElement;
    expect(cardLabels(el)).toEqual([
      'Project settings',
      'Import videos',
      'Models',
      'Viewer',
    ]);
    expect(el.querySelector('app-session-import')).toBeNull();

    card(el, 'Import videos')!.click();
    fixture.detectChanges();
    expect(el.querySelector('app-session-import')).not.toBeNull();
  });

  it('a regular project has the Labeler and Import videos, which opens the video import', () => {
    const fixture = render(null);
    const el: HTMLElement = fixture.nativeElement;
    expect(cardLabels(el)).toEqual([
      'Project settings',
      'Labeler',
      'Import videos',
      'Models',
      'Viewer',
    ]);
    expect(el.querySelector('app-session-import')).toBeNull();

    card(el, 'Import videos')!.click();
    fixture.detectChanges();
    expect(el.querySelector('app-session-import')).not.toBeNull();
  });

  for (const [kind, pretrained] of [
    ['an inference-only', 'mightymouse'],
    ['a regular', null],
  ] as const) {
    it(`in ${kind} project, Import videos has its own picture, the same size as the other cards`, () => {
      const el: HTMLElement = render(pretrained).nativeElement;
      const importImg = card(el, 'Import videos')!.querySelector('img')!;
      expect(importImg.getAttribute('src')).toBe(
        '/static/project_home_card_import_videos.svg',
      );
      expect(importImg.alt).not.toBe('');
      for (const img of Array.from(el.querySelectorAll('.card img'))) {
        expect(img.getAttribute('width')).toBe(importImg.getAttribute('width'));
        expect(img.getAttribute('height')).toBe(
          importImg.getAttribute('height'),
        );
        expect(img.className).toBe(importImg.className);
      }
    });
  }
});
