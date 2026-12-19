import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { ModelFilesPanelComponent } from './model-files-panel.component';
import { ProjectInfoService } from '../project-info.service';
import { RpcService } from '../rpc.service';

describe('ModelFilesPanelComponent', () => {
  async function render(pretrained: string | null): Promise<HTMLElement> {
    TestBed.configureTestingModule({
      imports: [ModelFilesPanelComponent],
      providers: [
        {
          provide: ProjectInfoService,
          useValue: {
            projectContext: signal({
              key: 'p',
              projectInfo: { pretrained, model_dir: '/data/p/models' },
            }),
          },
        },
        {
          provide: RpcService,
          useValue: {
            call: (method: string) =>
              Promise.resolve(
                method === 'rglob'
                  ? { entries: [{ path: 'mightymouse-v14-base', type: 'dir' }] }
                  : { items: [] },
              ),
          },
        },
      ],
    });
    const fixture = TestBed.createComponent(ModelFilesPanelComponent);
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    return fixture.nativeElement;
  }

  function buttonNames(el: HTMLElement): string[] {
    return Array.from(el.querySelectorAll('button')).map((b) =>
      (b.textContent ?? '').trim(),
    );
  }

  it('an inference-only project can neither add models nor rename its pre-trained ones', async () => {
    const names = buttonNames(await render('mightymouse'));
    expect(names).not.toContain('Add Model');
    expect(names).not.toContain('Rename Selected');
    expect(names).toContain('Delete Selected');
  });

  it('a regular project can add and rename models', async () => {
    const names = buttonNames(await render(null));
    expect(names).toContain('Add Model');
    expect(names).toContain('Rename Selected');
  });
});
