import { TestBed } from '@angular/core/testing';
import { CUSTOM_ELEMENTS_SCHEMA, signal } from '@angular/core';
import { provideRouter } from '@angular/router';
import { AppComponent } from './app.component';
import { ProjectInfoService } from './project-info.service';
import { ProjectSettingsComponent } from './project-settings/project-settings.component';
import { ActiveTaskIndicatorComponent } from './components/active-task-indicator/active-task-indicator.component';

describe('AppComponent navigation', () => {
  function render(pretrained: string | null) {
    TestBed.configureTestingModule({
      imports: [AppComponent],
      providers: [
        provideRouter([]),
        {
          provide: ProjectInfoService,
          useValue: {
            projectContext: signal({
              key: 'mm',
              projectInfo: {
                data_dir: '/d',
                model_dir: '/d/models',
                pretrained,
              },
            }),
            globalContext: signal(null),
          },
        },
      ],
    });
    TestBed.overrideComponent(AppComponent, {
      remove: {
        imports: [ProjectSettingsComponent, ActiveTaskIndicatorComponent],
      },
      add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
    });
    const fixture = TestBed.createComponent(AppComponent);
    fixture.detectChanges();
    const el: HTMLElement = fixture.nativeElement;
    const links = Array.from(el.querySelectorAll('.navbar-center a')).map((a) =>
      a.textContent!.trim(),
    );
    return { el, links };
  }

  it('has no Labeler in an inference-only project, and says what the project is', () => {
    const { el, links } = render('mightymouse');
    expect(links).not.toContain('Labeler');
    expect(links).toContain('Models');
    expect(links).toContain('Viewer');
    expect(
      el.querySelector('[data-testid="inference-only-badge"]'),
    ).not.toBeNull();
  });

  it('keeps the Labeler in a regular project', () => {
    const { el, links } = render(null);
    expect(links).toContain('Labeler');
    expect(el.querySelector('[data-testid="inference-only-badge"]')).toBeNull();
  });
});
