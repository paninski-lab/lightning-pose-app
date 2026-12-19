import { ComponentFixture, TestBed } from '@angular/core/testing';
import { Component, input, output, signal } from '@angular/core';
import { By } from '@angular/platform-browser';
import { provideRouter, Router } from '@angular/router';

import { LabelerPageComponent } from './labeler-page.component';
import { ExtractFramesDialogComponent } from './extract-frames-dialog/extract-frames-dialog.component';
import { LabelerCenterPanelComponent } from './labeler-center-panel/labeler-center-panel.component';
import { LabelFilePickerComponent } from '../label-file-picker/label-file-picker.component';
import { LoadingBarComponent } from '../loading-bar/loading-bar.component';
import { ProjectInfoService } from '../project-info.service';
import { SessionService } from '../session.service';
import { ToastService } from '../toast.service';
import { RpcService } from '../rpc.service';
import LabelFileFetcherService from './label-file-fetcher.service';
import { MVLabelFile } from '../label-file.model';
import { MVFrame } from './frame.model';

// Minimal stub that exposes the same inputs as the real component so we can
// inspect what the parent template binds to them.
@Component({
  selector: 'app-extract-frames-dialog',
  template: '',
  standalone: true,
})
class StubExtractFramesDialogComponent {
  initialStep = input<string>('labelFile');
  initialLabelFileSelectionType = input<'createNew' | 'useExisting'>(
    'createNew',
  );
  initialSelectedLabelFileKey = input<string | null>(null);
  exit = output<void>();
  done = output<string>();
}

@Component({
  selector: 'app-labeler-center-panel',
  template: '',
  standalone: true,
})
class StubLabelerCenterPanelComponent {
  labelFile = input<MVLabelFile | null>(null);
  frame = input<unknown>(null);
  hasNextFrame = input(false);
  hasPreviousFrame = input(false);
  numLabeledFramesGetter = input<unknown>(null);
  imageReload = input(0);
  saved = output<unknown>();
  savingChange = output<boolean>();
  nextFrame = output<void>();
  previousFrame = output<void>();
  closeFrame = output<void>();
  newLabelFile = output<void>();
}

@Component({
  selector: 'app-label-file-picker',
  template: '',
  standalone: true,
})
class StubLabelFilePickerComponent {
  fullWidth = input<boolean>(false);
  labelFileKey = input<string | null>(null);
  size = input<string>('md');
  labelFileKeyChange = output<string | null>();
}

@Component({ selector: 'app-loading-bar', template: '', standalone: true })
class StubLoadingBarComponent {}

describe('LabelerPageComponent — extract-frames dialog initial step', () => {
  let component: LabelerPageComponent;
  let fixture: ComponentFixture<LabelerPageComponent>;
  let allLabelFilesSignal: ReturnType<typeof signal<MVLabelFile[]>>;

  beforeEach(async () => {
    allLabelFilesSignal = signal<MVLabelFile[]>([]);

    const mockSessionService = {
      loadLabelFiles: () => Promise.resolve(),
      allLabelFiles: allLabelFilesSignal,
      getDefaultLabelFile: () => null,
    };
    const mockProjectInfoService = {
      projectContext: () => null,
      allViews: signal<string[]>([]),
      projectInfo: {
        views: [],
        data_dir: '',
        model_dir: '',
        keypoint_names: [],
      },
    };

    TestBed.overrideComponent(LabelerPageComponent, {
      remove: {
        imports: [
          ExtractFramesDialogComponent,
          LabelerCenterPanelComponent,
          LabelFilePickerComponent,
          LoadingBarComponent,
        ],
      },
      add: {
        imports: [
          StubExtractFramesDialogComponent,
          StubLabelerCenterPanelComponent,
          StubLabelFilePickerComponent,
          StubLoadingBarComponent,
        ],
      },
    });

    await TestBed.configureTestingModule({
      imports: [LabelerPageComponent],
      providers: [
        provideRouter([]),
        { provide: ProjectInfoService, useValue: mockProjectInfoService },
        { provide: SessionService, useValue: mockSessionService },
        { provide: ToastService, useValue: { showToast: () => {} } },
        {
          provide: LabelFileFetcherService,
          useValue: { loadLabelFileData: () => Promise.resolve([]) },
        },
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(LabelerPageComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
  });

  function queryDialogStub(): StubExtractFramesDialogComponent {
    const el = fixture.debugElement.query(
      By.directive(StubExtractFramesDialogComponent),
    );
    expect(el)
      .withContext('app-extract-frames-dialog stub should be present')
      .not.toBeNull();
    return el.componentInstance as StubExtractFramesDialogComponent;
  }

  it('passes initialStep="labelFile" and initialLabelFileSelectionType="createNew" when labelFileKey is null', () => {
    fixture.componentRef.setInput('labelFileKey', null);
    component.extractFramesDialogOpen.set(true);
    fixture.detectChanges();

    const stub = queryDialogStub();
    expect(stub.initialStep()).toBe('labelFile');
    expect(stub.initialLabelFileSelectionType()).toBe('createNew');
  });

  // Regression: == null was changed to === null, which caused undefined to fall
  // through to 'session'/'useExisting'. Angular router supplies undefined (not
  // null) when the query param is absent.
  it('passes initialStep="labelFile" and initialLabelFileSelectionType="createNew" when labelFileKey is undefined', () => {
    fixture.componentRef.setInput('labelFileKey', undefined);
    component.extractFramesDialogOpen.set(true);
    fixture.detectChanges();

    const stub = queryDialogStub();
    expect(stub.initialStep()).toBe('labelFile');
    expect(stub.initialLabelFileSelectionType()).toBe('createNew');
  });

  it('passes initialStep="session" and initialLabelFileSelectionType="useExisting" when labelFileKey is a string', () => {
    const labelFileKey = 'CollectedData_camA';
    allLabelFilesSignal.set([{ key: labelFileKey, views: [] }]);
    fixture.componentRef.setInput('labelFileKey', labelFileKey);
    component.extractFramesDialogOpen.set(true);
    fixture.detectChanges();

    const stub = queryDialogStub();
    expect(stub.initialStep()).toBe('session');
    expect(stub.initialLabelFileSelectionType()).toBe('useExisting');
  });
});

describe('LabelerPageComponent — handleSaved frame advance', () => {
  let component: LabelerPageComponent;
  let fixture: ComponentFixture<LabelerPageComponent>;
  let navigateSpy: jasmine.Spy;

  const labelFile: MVLabelFile = {
    key: 'CollectedData_camA',
    views: [{ viewName: 'camA', csvPath: 'CollectedData_camA.csv' }],
  };

  function makeFrame(key: string): MVFrame {
    const kp = { keypointName: 'nose', x: 1, y: 2 };
    return {
      key,
      views: [
        {
          viewName: 'camA',
          imgPath: `${key}.png`,
          keypoints: [{ ...kp }],
          originalKeypoints: [{ ...kp }],
        },
      ],
    };
  }

  beforeEach(async () => {
    TestBed.overrideComponent(LabelerPageComponent, {
      remove: {
        imports: [
          ExtractFramesDialogComponent,
          LabelerCenterPanelComponent,
          LabelFilePickerComponent,
          LoadingBarComponent,
        ],
      },
      add: {
        imports: [
          StubExtractFramesDialogComponent,
          StubLabelerCenterPanelComponent,
          StubLabelFilePickerComponent,
          StubLoadingBarComponent,
        ],
      },
    });

    await TestBed.configureTestingModule({
      imports: [LabelerPageComponent],
      providers: [
        provideRouter([]),
        {
          provide: ProjectInfoService,
          useValue: {
            projectContext: () => ({ key: 'proj' }),
            allViews: signal<string[]>([]),
            projectInfo: {
              views: [],
              data_dir: '',
              model_dir: '',
              keypoint_names: [],
            },
          },
        },
        {
          provide: SessionService,
          useValue: {
            loadLabelFiles: () => Promise.resolve(),
            allLabelFiles: signal([labelFile]),
            getDefaultLabelFile: () => null,
          },
        },
        { provide: ToastService, useValue: { showToast: () => {} } },
        {
          provide: LabelFileFetcherService,
          useValue: { loadLabelFileData: () => Promise.resolve([]) },
        },
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(LabelerPageComponent);
    component = fixture.componentInstance;
    const router = TestBed.inject(Router);
    navigateSpy = spyOn(router, 'navigate').and.resolveTo(true);

    fixture.componentRef.setInput('labelFileKey', labelFile.key);
    fixture.detectChanges();
    await fixture.whenStable();

    (
      component as unknown as { isIniting: { set: (v: boolean) => void } }
    ).isIniting.set(false);
    (
      component as unknown as {
        loadedLabelFile: { set: (v: MVLabelFile) => void };
      }
    ).loadedLabelFile.set(labelFile);
  });

  function setFrames(frames: MVFrame[]) {
    (
      component as unknown as {
        labelFileData: { set: (v: MVFrame[]) => void };
      }
    ).labelFileData.set(frames);
  }

  function handleSaved(
    data: Parameters<LabelerPageComponent['handleSaved']>[0],
  ) {
    (
      component as unknown as {
        handleSaved: (d: typeof data) => void;
      }
    ).handleSaved(data);
  }

  it('advances from second-to-last frame to the last frame', () => {
    const frames = [makeFrame('f0'), makeFrame('f1'), makeFrame('f2')];
    setFrames(frames);
    fixture.componentRef.setInput('frameKey', 'f1');

    handleSaved({
      labelFile,
      frame: frames[1],
      shouldAdvanceFrame: true,
    });

    expect(navigateSpy).toHaveBeenCalledWith(
      [],
      jasmine.objectContaining({
        queryParams: { labelFileKey: labelFile.key, frameKey: 'f2' },
      }),
    );
  });

  it('does not navigate when already on the last frame', () => {
    const frames = [makeFrame('f0'), makeFrame('f1'), makeFrame('f2')];
    setFrames(frames);
    fixture.componentRef.setInput('frameKey', 'f2');

    handleSaved({
      labelFile,
      frame: frames[2],
      shouldAdvanceFrame: true,
    });

    expect(navigateSpy).not.toHaveBeenCalled();
  });

  it('navigates to the previous remaining frame when deleting the last frame', () => {
    const frames = [makeFrame('f0'), makeFrame('f1'), makeFrame('f2')];
    setFrames(frames);
    fixture.componentRef.setInput('frameKey', 'f2');

    handleSaved({
      labelFile,
      frame: frames[2],
      shouldAdvanceFrame: false,
      deletion: true,
    });

    expect(navigateSpy).toHaveBeenCalledWith(
      [],
      jasmine.objectContaining({
        queryParams: { labelFileKey: labelFile.key, frameKey: 'f1' },
      }),
    );
  });

  it('close returns to the frame list for the same label file', () => {
    fixture.componentRef.setInput('frameKey', 'f1');

    (
      component as unknown as { handleCloseFrame: () => void }
    ).handleCloseFrame();

    expect(navigateSpy).toHaveBeenCalledWith(
      [],
      jasmine.objectContaining({
        queryParams: { labelFileKey: labelFile.key },
      }),
    );
  });

  it('next frame follows the combined list without saving', () => {
    const labeled = makeFrame('labeled');
    const remaining = makeFrame('remaining');
    remaining.views[0].originalKeypoints = null;
    labeled.views[0].keypoints = [{ keypointName: 'nose', x: 9, y: 9 }];
    setFrames([labeled, remaining]);
    fixture.componentRef.setInput('frameKey', 'labeled');

    (component as unknown as { handleNextFrame: () => void }).handleNextFrame();

    expect(labeled.views[0].keypoints).toEqual([
      { keypointName: 'nose', x: 9, y: 9 },
    ]);
    expect(navigateSpy).toHaveBeenCalledWith(
      [],
      jasmine.objectContaining({
        queryParams: { labelFileKey: labelFile.key, frameKey: 'remaining' },
      }),
    );
  });

  it('Back from the first remaining frame opens the last labeled frame without saving, and is unavailable on the first frame', () => {
    const first = makeFrame('first');
    const labeled = makeFrame('labeled');
    const remaining = makeFrame('remaining');
    remaining.views[0].originalKeypoints = null;
    remaining.views[0].keypoints = [{ keypointName: 'nose', x: 7, y: 7 }];
    setFrames([first, labeled, remaining]);
    const page = component as unknown as {
      handlePreviousFrame: () => void;
      hasPreviousFrame: () => boolean;
    };

    fixture.componentRef.setInput('frameKey', 'remaining');
    expect(page.hasPreviousFrame()).toBeTrue();
    page.handlePreviousFrame();
    expect(remaining.views[0].keypoints).toEqual([
      { keypointName: 'nose', x: 7, y: 7 },
    ]);
    expect(navigateSpy).toHaveBeenCalledWith(
      [],
      jasmine.objectContaining({
        queryParams: { labelFileKey: labelFile.key, frameKey: 'labeled' },
      }),
    );

    navigateSpy.calls.reset();
    fixture.componentRef.setInput('frameKey', 'first');
    expect(page.hasPreviousFrame()).toBeFalse();
    page.handlePreviousFrame();
    expect(navigateSpy).not.toHaveBeenCalled();
  });
});

describe('LabelerPageComponent — Refresh', () => {
  let fixture: ComponentFixture<LabelerPageComponent>;
  let navigateSpy: jasmine.Spy;
  let loadLabelFiles: jasmine.Spy;
  let loadLabelFileData: jasmine.Spy;
  let showToast: jasmine.Spy;
  let rpcCall: jasmine.Spy;

  const labelFile: MVLabelFile = {
    key: 'CollectedData',
    views: [{ viewName: 'camA', csvPath: 'CollectedData_camA.csv' }],
  };

  function makeFrame(key: string): MVFrame {
    const kp = { keypointName: 'nose', x: 1, y: 2 };
    return {
      key,
      views: [
        {
          viewName: 'camA',
          imgPath: `labeled-data/s_camA/${key}.png`,
          keypoints: [{ ...kp }],
          originalKeypoints: [{ ...kp }],
        },
      ],
    };
  }

  beforeEach(async () => {
    loadLabelFiles = jasmine.createSpy('loadLabelFiles').and.resolveTo();
    loadLabelFileData = jasmine
      .createSpy('loadLabelFileData')
      .and.callFake(() => Promise.resolve([makeFrame('img001')]));
    showToast = jasmine.createSpy('showToast');
    rpcCall = jasmine
      .createSpy('call')
      .and.resolveTo({ changed: true, paths: [], message: 'Sorted.' });

    TestBed.overrideComponent(LabelerPageComponent, {
      remove: {
        imports: [
          ExtractFramesDialogComponent,
          LabelerCenterPanelComponent,
          LabelFilePickerComponent,
          LoadingBarComponent,
        ],
      },
      add: {
        imports: [
          StubExtractFramesDialogComponent,
          StubLabelerCenterPanelComponent,
          StubLabelFilePickerComponent,
          StubLoadingBarComponent,
        ],
      },
    });

    await TestBed.configureTestingModule({
      imports: [LabelerPageComponent],
      providers: [
        provideRouter([]),
        {
          provide: ProjectInfoService,
          useValue: {
            projectContext: () => ({ key: 'proj' }),
            allViews: signal<string[]>([]),
            projectInfo: {
              views: [],
              data_dir: '',
              model_dir: '',
              keypoint_names: [],
            },
          },
        },
        {
          provide: SessionService,
          useValue: {
            loadLabelFiles,
            allLabelFiles: signal([labelFile]),
            getDefaultLabelFile: () => null,
          },
        },
        { provide: ToastService, useValue: { showToast } },
        { provide: LabelFileFetcherService, useValue: { loadLabelFileData } },
        { provide: RpcService, useValue: { call: rpcCall } },
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(LabelerPageComponent);
    navigateSpy = spyOn(TestBed.inject(Router), 'navigate').and.resolveTo(true);
    fixture.componentRef.setInput('labelFileKey', labelFile.key);
    fixture.componentRef.setInput('frameKey', 'img001');
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
  });

  function centerPanel(): StubLabelerCenterPanelComponent {
    return fixture.debugElement.query(
      By.directive(StubLabelerCenterPanelComponent),
    ).componentInstance;
  }

  function openFrame(): MVFrame {
    return centerPanel().frame() as MVFrame;
  }

  function button(label: string): HTMLButtonElement {
    const buttons: HTMLButtonElement[] = Array.from(
      fixture.nativeElement.querySelectorAll('button'),
    );
    return buttons.find(
      (b) =>
        b.getAttribute('aria-label') === label ||
        b.textContent!.trim() === label,
    )!;
  }

  async function click(label: string) {
    button(label).click();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
  }

  function frameListText(): string {
    return fixture.nativeElement.querySelector('as-split-area').textContent;
  }

  it('reloads label files, labels and images and keeps the open frame', async () => {
    expect(openFrame().key).toBe('img001');
    expect(centerPanel().imageReload()).toBe(0);
    loadLabelFiles.calls.reset();
    // A frame was labeled on disk while the page was open.
    loadLabelFileData.and.callFake(() =>
      Promise.resolve([makeFrame('img001'), makeFrame('img002')]),
    );

    await click('Refresh label data and images');

    expect(loadLabelFiles).toHaveBeenCalledTimes(1);
    expect(frameListText()).toContain('img002');
    expect(openFrame().key).toBe('img001');
    expect(centerPanel().imageReload()).toBe(1);
    expect(navigateSpy).not.toHaveBeenCalled();
  });

  it('asks before discarding unsaved keypoint edits; Cancel keeps them', async () => {
    const edited = openFrame();
    edited.views[0].keypoints = [{ keypointName: 'nose', x: 9, y: 9 }];
    loadLabelFileData.calls.reset();

    await click('Refresh label data and images');
    expect(button('Discard and refresh')).toBeDefined();
    expect(loadLabelFileData).not.toHaveBeenCalled();

    await click('Cancel');
    expect(button('Discard and refresh')).toBeUndefined();
    expect(openFrame()).toBe(edited);
    expect(openFrame().views[0].keypoints[0].x).toBe(9);

    await click('Refresh label data and images');
    await click('Discard and refresh');
    expect(loadLabelFileData).toHaveBeenCalledTimes(1);
    expect(openFrame().views[0].keypoints[0].x).toBe(1);
  });

  it('keeps Refresh off while a save is being written', async () => {
    centerPanel().savingChange.emit(true);
    fixture.detectChanges();
    expect(button('Refresh label data and images').disabled).toBeTrue();

    centerPanel().savingChange.emit(false);
    fixture.detectChanges();
    expect(button('Refresh label data and images').disabled).toBeFalse();
  });

  it('applies a save that finishes after a Refresh (Save and next still moves on)', async () => {
    const session = TestBed.inject(SessionService) as unknown as {
      allLabelFiles: ReturnType<typeof signal<MVLabelFile[]>>;
    };
    // Refresh loads an equal label file as a new object.
    loadLabelFiles.and.callFake(async () =>
      session.allLabelFiles.set([{ ...labelFile }]),
    );
    loadLabelFileData.and.callFake(() =>
      Promise.resolve([makeFrame('img001'), makeFrame('img002')]),
    );
    await click('Refresh label data and images');

    centerPanel().saved.emit({
      labelFile,
      frame: openFrame(),
      shouldAdvanceFrame: true,
    });

    expect(navigateSpy).toHaveBeenCalledWith([], {
      queryParams: { labelFileKey: labelFile.key, frameKey: 'img002' },
    });
  });

  it('keeps what is shown and says why when Refresh fails to load', async () => {
    const shown = openFrame();
    loadLabelFileData.and.callFake(() =>
      Promise.reject(
        new Error('Failed to load CSV file: CollectedData_camA.csv'),
      ),
    );

    await click('Refresh label data and images');

    expect(showToast).toHaveBeenCalledWith(
      jasmine.objectContaining({ variant: 'error' }),
    );
    expect(openFrame()).toBe(shown);
    expect(button('Refresh label data and images').disabled).toBeFalse();
    expect(navigateSpy).not.toHaveBeenCalled();
  });

  it('closes the label file, with a warning, when it is gone after Refresh', async () => {
    const session = TestBed.inject(SessionService) as unknown as {
      allLabelFiles: ReturnType<typeof signal<MVLabelFile[]>>;
    };
    loadLabelFiles.and.callFake(async () => session.allLabelFiles.set([]));

    await click('Refresh label data and images');

    expect(navigateSpy).toHaveBeenCalledWith([], { queryParams: {} });
    expect(showToast).toHaveBeenCalledWith(
      jasmine.objectContaining({ variant: 'warning' }),
    );
    expect(centerPanel().frame()).toBeNull();
  });

  it('closes the open frame, with a warning, when it is gone after Refresh', async () => {
    loadLabelFileData.and.callFake(() =>
      Promise.resolve([makeFrame('img002')]),
    );

    await click('Refresh label data and images');

    expect(navigateSpy).toHaveBeenCalledWith([], {
      queryParams: { labelFileKey: labelFile.key },
    });
    expect(showToast).toHaveBeenCalledWith(
      jasmine.objectContaining({ variant: 'warning' }),
    );
  });

  it('Sort rewrites the label file by video and frame, then lists it in its new order', async () => {
    loadLabelFileData.and.callFake(() =>
      Promise.resolve([makeFrame('img002'), makeFrame('img001')]),
    );
    await click('Refresh label data and images');
    loadLabelFileData.and.callFake(() =>
      Promise.resolve([makeFrame('img001'), makeFrame('img002')]),
    );

    await click('Sort label file by video and frame');

    expect(rpcCall).toHaveBeenCalledOnceWith('sortLabelFile', {
      projectKey: 'proj',
      path: 'CollectedData_camA.csv',
    });
    const text = frameListText();
    expect(text.indexOf('img001')).toBeLessThan(text.indexOf('img002'));
    expect(openFrame().key).toBe('img001');
  });

  it('refuses to sort while a frame has unsaved keypoint edits', async () => {
    openFrame().views[0].keypoints = [{ keypointName: 'nose', x: 9, y: 9 }];

    await click('Sort label file by video and frame');

    expect(rpcCall).not.toHaveBeenCalled();
    expect(showToast).toHaveBeenCalledWith(
      jasmine.objectContaining({ variant: 'error' }),
    );
    expect(openFrame().views[0].keypoints[0].x).toBe(9);
  });
});

describe('LabelerPageComponent — inference-only project', () => {
  it('says the project is inference only, points to Models, and loads no label files', async () => {
    const loadLabelFiles = jasmine
      .createSpy('loadLabelFiles')
      .and.resolveTo(undefined);
    TestBed.overrideComponent(LabelerPageComponent, {
      remove: {
        imports: [
          ExtractFramesDialogComponent,
          LabelerCenterPanelComponent,
          LabelFilePickerComponent,
          LoadingBarComponent,
        ],
      },
      add: {
        imports: [
          StubExtractFramesDialogComponent,
          StubLabelerCenterPanelComponent,
          StubLabelFilePickerComponent,
          StubLoadingBarComponent,
        ],
      },
    });
    await TestBed.configureTestingModule({
      imports: [LabelerPageComponent],
      providers: [
        provideRouter([]),
        {
          provide: ProjectInfoService,
          useValue: {
            projectContext: () => ({
              key: 'mm',
              projectInfo: { pretrained: 'mightymouse' },
            }),
            allViews: signal<string[]>([]),
            projectInfo: {
              views: [],
              data_dir: '',
              model_dir: '',
              keypoint_names: [],
              pretrained: 'mightymouse',
            },
          },
        },
        {
          provide: SessionService,
          useValue: {
            loadLabelFiles,
            allLabelFiles: signal<MVLabelFile[]>([]),
            getDefaultLabelFile: () => null,
          },
        },
        { provide: ToastService, useValue: { showToast: () => {} } },
        {
          provide: LabelFileFetcherService,
          useValue: { loadLabelFileData: () => Promise.resolve([]) },
        },
      ],
    }).compileComponents();
    const fixture = TestBed.createComponent(LabelerPageComponent);
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    const el: HTMLElement = fixture.nativeElement;
    expect(el.querySelector('[role="status"]')?.textContent).toContain(
      'inference only',
    );
    const models = Array.from(el.querySelectorAll('a')).find((a) =>
      a.textContent?.includes('Go to Models'),
    );
    expect(models?.getAttribute('href')).toBe('/project/mm/models');
    expect(el.querySelector('app-label-file-picker')).toBeNull();
    expect(loadLabelFiles).not.toHaveBeenCalled();
  });
});
