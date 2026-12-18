import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MightyMouseDialogComponent } from './mighty-mouse-dialog.component';
import { PretrainedCatalog, SessionService } from '../../session.service';
import { ModelListResponseEntry } from '../../modelconf';

const BASE = 'mightymouse-v14-base';
const SMALL = 'mightymouse-v14-small';

function catalog(over: Partial<PretrainedCatalog> = {}): PretrainedCatalog {
  const entry = (name: string, size: number, isDefault: boolean) => ({
    name,
    title: name,
    summary: 'Finds 42 points.',
    note: '',
    size_mb: size,
    license_name: 'CC BY-NC 4.0',
    license_url: 'https://creativecommons.org/licenses/by-nc/4.0/',
    is_default: isDefault,
    downloaded: false,
    downloading: false,
    error: null,
  });
  return {
    available: true,
    license_accepted: false,
    models: [entry(BASE, 345, true), entry(SMALL, 87, false)],
    ...over,
  };
}

describe('MightyMouseDialogComponent', () => {
  let fixture: ComponentFixture<MightyMouseDialogComponent>;
  let session: jasmine.SpyObj<SessionService>;
  let el: HTMLElement;
  let added: string[];
  let closed: number;

  async function render(
    cat: PretrainedCatalog | Promise<PretrainedCatalog>,
    models: Partial<ModelListResponseEntry>[] = [],
  ) {
    session = jasmine.createSpyObj('SessionService', [
      'listPretrainedModels',
      'addPretrainedModel',
      'downloadPretrainedModel',
    ]);
    session.listPretrainedModels.and.returnValue(Promise.resolve(cat));
    session.addPretrainedModel.and.callFake(async (name: string) => name);
    session.downloadPretrainedModel.and.resolveTo();
    await TestBed.configureTestingModule({
      imports: [MightyMouseDialogComponent],
      providers: [{ provide: SessionService, useValue: session }],
    }).compileComponents();
    fixture = TestBed.createComponent(MightyMouseDialogComponent);
    fixture.componentRef.setInput('projectModels', models);
    added = [];
    fixture.componentInstance.added.subscribe((p) => added.push(p));
    closed = 0;
    fixture.componentInstance.done.subscribe(() => closed++);
    await settle();
    el = fixture.nativeElement;
  }

  /**
   * Let the mocked RPCs answer. Not `whenStable()`: while a download runs the dialog
   * asks for progress every 2 s, so the zone is never stable.
   */
  async function settle() {
    fixture.detectChanges();
    await new Promise((r) => setTimeout(r));
    fixture.detectChanges();
  }

  function button(name: RegExp): HTMLButtonElement {
    const b = Array.from(el.querySelectorAll('button')).find((x) =>
      name.test(x.textContent ?? ''),
    );
    if (!b) throw new Error(`no button ${name}`);
    return b;
  }

  /** The licence prompt, open on top of the Mighty Mouse dialog. */
  function licenceDialog(): HTMLDialogElement | null {
    return el.querySelector('app-alert-dialog dialog');
  }

  /** The dialog's own buttons other than closing it. */
  function actionButtons(): HTMLButtonElement[] {
    return Array.from(el.querySelectorAll('button')).filter(
      (b) =>
        b.getAttribute('aria-label') !== 'Close' &&
        !/^\s*Close\s*$/.test(b.textContent ?? ''),
    );
  }

  afterEach(() => fixture?.destroy());

  it('closes from ✕ and from Close', async () => {
    await render(catalog());
    el.querySelector<HTMLButtonElement>('button[aria-label="Close"]')!.click();
    button(/^\s*Close\s*$/).click();
    expect(closed).toBe(2);
  });

  it('shows the download in progress with nothing to click but Close', async () => {
    const cat = catalog({ license_accepted: true });
    cat.models[0].downloading = true;
    await render(cat, [
      {
        model_relative_path: BASE,
        model_kind: 'pretrained',
        pretrained_name: BASE,
      },
    ]);
    expect(el.textContent).toContain('Downloading 345 MB');
    expect(el.textContent).toContain('In this project');
    expect(actionButtons().length).toBe(0);
  });

  it('stops asking for progress once closed, even if an answer arrives after', async () => {
    let answer!: (c: PretrainedCatalog) => void;
    await render(new Promise<PretrainedCatalog>((r) => (answer = r)));
    expect(session.listPretrainedModels).toHaveBeenCalledTimes(1);
    jasmine.clock().install();
    try {
      fixture.destroy();
      const cat = catalog({ license_accepted: true });
      cat.models[0].downloading = true;
      answer(cat);
      for (let i = 0; i < 5; i++) await Promise.resolve();
      jasmine.clock().tick(10_000);
      expect(session.listPretrainedModels).toHaveBeenCalledTimes(1);
    } finally {
      jasmine.clock().uninstall();
    }
  });

  it('says to update the app when LP publishes none of the names it knows', async () => {
    await render(catalog({ available: true, models: [] }));
    expect(el.querySelector('[role="status"]')?.textContent).toContain(
      'Update Lightning Pose App',
    );
    expect(el.querySelectorAll('input[type="radio"]').length).toBe(0);
    expect(actionButtons().length).toBe(0);
  });

  it('says to update Lightning Pose when the installed LP has no ready-made models', async () => {
    await render(catalog({ available: false, models: [] }));
    expect(el.textContent).toContain('2.5.0');
    expect(el.querySelectorAll('input[type="radio"]').length).toBe(0);
    expect(actionButtons().length).toBe(0);
  });

  it('confirms the licence once, then adds and downloads the default (base) model', async () => {
    await render(catalog());
    const base = el.querySelector<HTMLInputElement>(
      `input[type="radio"][value="${BASE}"]`,
    )!;
    expect(base.checked).toBeTrue();

    button(/Download \(345 MB\) and add/).click();
    await settle();
    expect(licenceDialog()!.textContent).toContain('non-commercial');
    expect(session.addPretrainedModel).not.toHaveBeenCalled();

    button(/I agree/).click();
    await settle();
    expect(session.addPretrainedModel).toHaveBeenCalledWith(BASE, true);
    expect(session.downloadPretrainedModel).toHaveBeenCalledWith(BASE);
    expect(added).toEqual([BASE]);
    expect(licenceDialog()).toBeNull();
  });

  it('cancelling the licence adds and downloads nothing', async () => {
    await render(catalog());
    button(/and add/).click();
    await settle();
    button(/Cancel/).click();
    await settle();
    expect(licenceDialog()).toBeNull();
    expect(session.addPretrainedModel).not.toHaveBeenCalled();
    expect(session.downloadPretrainedModel).not.toHaveBeenCalled();
  });

  it('with the licence confirmed, adds an already downloaded small model without asking', async () => {
    const cat = catalog({ license_accepted: true });
    cat.models[1].downloaded = true;
    await render(cat);
    el.querySelector<HTMLInputElement>(
      `input[type="radio"][value="${SMALL}"]`,
    )!.click();
    await settle();
    button(/^\s*Add to project\s*$/).click();
    await settle();
    expect(licenceDialog()).toBeNull();
    expect(session.addPretrainedModel).toHaveBeenCalledWith(SMALL, false);
    expect(session.downloadPretrainedModel).not.toHaveBeenCalled();
    expect(added).toEqual([SMALL]);
  });

  it('a model already in the project cannot be added again', async () => {
    const cat = catalog({ license_accepted: true });
    cat.models[0].downloaded = true;
    await render(cat, [
      {
        model_relative_path: BASE,
        model_kind: 'pretrained',
        pretrained_name: BASE,
      },
    ]);
    expect(el.textContent).toContain('In this project');
    expect(
      Array.from(el.querySelectorAll('button')).some((b) =>
        /add/i.test(b.textContent ?? ''),
      ),
    ).toBeFalse();
  });

  it('says why when Lightning Pose could not be asked, instead of asking to update it', async () => {
    await render(
      catalog({ available: false, models: [], error: 'ImportError: libcudnn' }),
    );
    expect(el.querySelector('[role="alert"]')?.textContent).toContain(
      'libcudnn',
    );
    expect(el.textContent).not.toContain('2.5.0');
  });

  it('a model in a copied project can have its licence confirmed on this computer', async () => {
    // Weights already in this computer's cache, licence never confirmed here.
    const cat = catalog();
    cat.models[0].downloaded = true;
    await render(cat, [
      {
        model_relative_path: BASE,
        model_kind: 'pretrained',
        pretrained_name: BASE,
      },
    ]);
    button(/Confirm licence/).click();
    await settle();
    button(/I agree/).click();
    await settle();
    expect(session.addPretrainedModel).toHaveBeenCalledWith(BASE, true);
    expect(session.downloadPretrainedModel).not.toHaveBeenCalled();
  });

  it('shows why a download failed and offers to try again', async () => {
    const cat = catalog({ license_accepted: true });
    cat.models[0].error = 'Could not reach huggingface.co';
    await render(cat, [
      {
        model_relative_path: BASE,
        model_kind: 'pretrained',
        pretrained_name: BASE,
      },
    ]);
    expect(el.querySelector('[role="alert"]')?.textContent).toContain(
      'huggingface.co',
    );
    button(/Download \(345 MB\)/).click();
    await settle();
    expect(session.downloadPretrainedModel).toHaveBeenCalledWith(BASE);
  });
});
