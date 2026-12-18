import {
  ChangeDetectionStrategy,
  Component,
  input,
  model,
  output,
  signal,
} from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ModelsPageComponent } from './models-page.component';
import { PretrainedCatalog, SessionService } from '../session.service';
import { ModelListResponse, ModelListResponseEntry } from '../modelconf';
import { ModelsListComponent } from '../models-list/models-list.component';
import {
  DropdownComponent,
  DropdownContentComponent,
  DropdownTriggerComponent,
  DropdownTriggerDirective,
} from '../components/dropdown/dropdown.component';
import { SplitAreaComponent, SplitComponent } from 'angular-split';

@Component({
  selector: 'app-models-list',
  template: '',
  changeDetection: ChangeDetectionStrategy.OnPush,
  // The page finds its list with viewChild(ModelsListComponent).
  providers: [
    { provide: ModelsListComponent, useExisting: StubModelsListComponent },
  ],
})
class StubModelsListComponent {
  selectedModel = model<ModelListResponseEntry | null>(null);
  actionSelectedModels = model<ModelListResponseEntry[]>([]);
  models = signal<ModelListResponse>({ models: [] });
  reloadModels() {
    return Promise.resolve();
  }
}

@Component({
  selector: 'app-model-detail',
  template: '',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
class StubModelDetailComponent {
  selectedModel = input<ModelListResponseEntry | null>(null);
}

@Component({
  selector: 'app-mighty-mouse-dialog',
  template: '<div role="dialog" aria-label="Mighty Mouse"></div>',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
class StubMightyMouseDialogComponent {
  projectModels = input<Partial<ModelListResponseEntry>[]>([]);
  added = output<string>();
  done = output<void>();
}

function catalog(over: Partial<PretrainedCatalog> = {}): PretrainedCatalog {
  return {
    available: true,
    license_accepted: false,
    models: [
      {
        name: 'mightymouse-v14-base',
        title: 'Mighty Mouse v14 (base)',
        summary: '',
        note: '',
        size_mb: 345,
        license_name: 'CC BY-NC 4.0',
        license_url: '',
        is_default: true,
        downloaded: false,
        downloading: false,
        error: null,
      },
    ],
    ...over,
  };
}

describe('ModelsPageComponent', () => {
  let fixture: ComponentFixture<ModelsPageComponent>;
  let el: HTMLElement;
  let session: jasmine.SpyObj<SessionService>;

  async function render(
    cat: PretrainedCatalog,
    models: Partial<ModelListResponseEntry>[] = [],
  ) {
    session = jasmine.createSpyObj('SessionService', ['listPretrainedModels']);
    session.listPretrainedModels.and.resolveTo(cat);
    TestBed.overrideComponent(ModelsPageComponent, {
      set: {
        imports: [
          StubModelsListComponent,
          StubModelDetailComponent,
          StubMightyMouseDialogComponent,
          SplitComponent,
          SplitAreaComponent,
          DropdownComponent,
          DropdownTriggerComponent,
          DropdownContentComponent,
          DropdownTriggerDirective,
        ],
      },
    });
    await TestBed.configureTestingModule({
      imports: [ModelsPageComponent],
      providers: [{ provide: SessionService, useValue: session }],
    }).compileComponents();
    fixture = TestBed.createComponent(ModelsPageComponent);
    fixture.detectChanges();
    const list = fixture.debugElement.query(
      (d) => d.componentInstance instanceof StubModelsListComponent,
    ).componentInstance as StubModelsListComponent;
    list.models.set({ models: models as ModelListResponseEntry[] });
    await fixture.whenStable();
    fixture.detectChanges();
    el = fixture.nativeElement;
  }

  /** The New model menu's entries, by their title line. */
  function menuEntry(title: string): HTMLLIElement {
    const li = Array.from(el.querySelectorAll('li')).find(
      (x) => x.querySelector('div > div')?.textContent?.trim() === title,
    );
    if (!li) throw new Error(`no menu entry ${title}`);
    return li;
  }

  function mightyMouseDialog() {
    return el.querySelector('[role="dialog"][aria-label="Mighty Mouse"]');
  }

  afterEach(() => fixture?.destroy());

  it('lists Mighty Mouse after Regular and EKS in New model, and opens its dialog', async () => {
    await render(catalog());
    const titles = Array.from(el.querySelectorAll('li')).map((li) =>
      li.querySelector('div > div')?.textContent?.trim(),
    );
    expect(titles).toEqual([
      'Regular model',
      'EKS ensemble model',
      'Mighty Mouse',
    ]);
    expect(mightyMouseDialog()).toBeNull();

    menuEntry('Mighty Mouse').click();
    fixture.detectChanges();
    expect(mightyMouseDialog()).not.toBeNull();

    const dialog = fixture.debugElement.query(
      (d) => d.componentInstance instanceof StubMightyMouseDialogComponent,
    ).componentInstance as StubMightyMouseDialogComponent;
    dialog.done.emit();
    fixture.detectChanges();
    expect(mightyMouseDialog()).toBeNull();
  });

  it('no longer shows a Ready-made models card on the page', async () => {
    await render(catalog());
    expect(el.querySelector('[aria-label="Ready-made models"]')).toBeNull();
  });

  it('says in the menu when Lightning Pose is too old, and still opens the dialog', async () => {
    await render(catalog({ available: false, models: [] }));
    const entry = menuEntry('Mighty Mouse');
    expect(entry.textContent).toContain('2.5.0');
    entry.click();
    fixture.detectChanges();
    expect(mightyMouseDialog()).not.toBeNull();
  });

  it('says in the menu when Mighty Mouse is already in the project', async () => {
    await render(catalog({ license_accepted: true }), [
      {
        model_relative_path: 'mightymouse-v14-base',
        model_kind: 'pretrained',
        pretrained_name: 'mightymouse-v14-base',
      },
    ]);
    expect(menuEntry('Mighty Mouse').textContent).toContain('In this project');
  });

  it('says in the menu to update the app when LP publishes none of the names it knows', async () => {
    await render(catalog({ available: true, models: [] }));
    expect(menuEntry('Mighty Mouse').textContent).toContain(
      'Update Lightning Pose App',
    );
  });

  it('says in the menu when a download is still running', async () => {
    const cat = catalog({ license_accepted: true });
    cat.models[0].downloading = true;
    await render(cat);
    expect(menuEntry('Mighty Mouse').textContent).toContain('Downloading');
  });
});
