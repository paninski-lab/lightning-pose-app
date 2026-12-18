import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ModelDetailComponent } from './model-detail.component';
import { ProjectInfoService } from '../../project-info.service';
import { ToastService } from '../../toast.service';

describe('ModelDetailComponent', () => {
  let component: ModelDetailComponent;
  let fixture: ComponentFixture<ModelDetailComponent>;
  let mockProjectInfoService: jasmine.SpyObj<ProjectInfoService>;

  beforeEach(async () => {
    mockProjectInfoService = jasmine.createSpyObj('ProjectInfoService', [], {
      projectInfo: { model_dir: '/mock/model/dir' },
    });

    await TestBed.configureTestingModule({
      imports: [ModelDetailComponent],
      providers: [
        { provide: ProjectInfoService, useValue: mockProjectInfoService },
      ],
    }).compileComponents();

    fixture = TestBed.createComponent(ModelDetailComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('selectedModel', null);
    fixture.detectChanges();
  });

  it('should show TensorBoard instructions when activeTab is "tensorboard"', () => {
    component.activeTab.set('tensorboard');
    fixture.detectChanges();
    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.textContent).toContain('TensorBoard Instructions');
    expect(compiled.textContent).toContain(
      'tensorboard --logdir /mock/model/dir',
    );
    expect(compiled.textContent).toContain('Note for cloud users');
  });

  it('should show ensemble warning in TensorBoard tab for eks models', () => {
    fixture.componentRef.setInput('selectedModel', { model_kind: 'eks' });
    component.activeTab.set('tensorboard');
    fixture.detectChanges();

    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.textContent).toContain('Note: This is an ensemble model');
    const alert = compiled.querySelector('.alert.alert-warning');
    expect(alert).toBeTruthy();
  });

  it('should show model path, type, and absolute directory in the header', () => {
    fixture.componentRef.setInput('selectedModel', {
      model_relative_path: 'test/model',
      model_kind: 'normal',
      config: {
        model: {
          model_type: 'mhcrnn',
          losses_to_use: [],
        },
      },
    });
    fixture.detectChanges();

    const compiled = fixture.nativeElement as HTMLElement;
    // test / model because of PathPipe
    expect(compiled.textContent).toContain('test / model');
    // Supervised Context because of modelType pipe and mc_util logic
    expect(compiled.textContent).toContain('Supervised Context');
    // Absolute path in app-path-display
    const pathDisplay = compiled.querySelector('app-path-display');
    expect(pathDisplay).toBeTruthy();
    expect(pathDisplay?.textContent).toContain('/mock/model/dir/test/model');
  });

  it('should show Config tab by default and display YAML content', () => {
    fixture.componentRef.setInput('selectedModel', {
      model_relative_path: 'test/model',
      model_kind: 'normal',
      config: {
        model: {
          model_name: 'test-model',
          model_type: 'regression',
          losses_to_use: [],
        },
      },
    });
    fixture.detectChanges();

    const compiled = fixture.nativeElement as HTMLElement;
    expect(component.activeTab()).toBe('config');
    const tab = compiled.querySelector('.tab-active');
    expect(tab?.textContent).toContain('Config');

    expect(compiled.textContent).toContain('config.yaml:');
    expect(compiled.textContent).toContain('/mock/model/dir/test/model/config.yaml');

    const pre = compiled.querySelector('pre.text-xs');
    expect(pre).toBeTruthy();
    expect(pre?.textContent).toContain('model_name: test-model');
  });

  it('should show ensemble_config and ensemble.yaml in Config tab for eks models', () => {
    fixture.componentRef.setInput('selectedModel', {
      model_relative_path: 'test/eks',
      model_kind: 'eks',
      ensemble_config: {
        smooth_param: 0.5,
      },
    });
    fixture.detectChanges();

    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.textContent).toContain('ensemble.yaml:');
    expect(compiled.textContent).toContain('/mock/model/dir/test/eks/ensemble.yaml');

    const pre = compiled.querySelector('pre.text-xs');
    expect(pre?.textContent).toContain('smooth_param: 0.5');
  });

  it('a pre-trained model shows its pretrained.yaml and no training tabs', () => {
    fixture.componentRef.setInput('selectedModel', {
      model_name: 'mightymouse-v14-base',
      model_relative_path: 'mightymouse-v14-base',
      model_kind: 'pretrained',
      pretrained_name: 'mightymouse-v14-base',
    });
    fixture.detectChanges();

    const compiled = fixture.nativeElement as HTMLElement;
    const tabs = Array.from(compiled.querySelectorAll('[role="tab"]')).map(
      (t) => t.textContent?.trim(),
    );
    expect(tabs).toEqual(['Config']);
    expect(compiled.textContent).toContain('Pre-trained');
    expect(compiled.textContent).toContain(
      '/mock/model/dir/mightymouse-v14-base/pretrained.yaml',
    );
    const pre = compiled.querySelector('pre.text-xs');
    expect(pre?.textContent).toContain('model: mightymouse-v14-base');
  });
});

describe('ModelDetailComponent — crop and zoom', () => {
  it('names the detector and shows why LPA failed the model', async () => {
    await TestBed.configureTestingModule({
      imports: [ModelDetailComponent],
      providers: [
        {
          provide: ProjectInfoService,
          useValue: { projectInfo: { model_dir: '/m' } },
        },
      ],
    }).compileComponents();
    const fixture = TestBed.createComponent(ModelDetailComponent);
    fixture.componentRef.setInput('selectedModel', {
      model_relative_path: 'pose',
      model_kind: 'normal',
      config: { model: { model_type: 'heatmap', losses_to_use: [] } },
      cropzoom_config: { detector: 'det' },
      status: { status: 'FAILED', error: "Detector model 'det' failed" },
    });
    fixture.detectChanges();
    const el = fixture.nativeElement as HTMLElement;
    expect(el.textContent).toContain('Crop and zoom, detector: det');
    expect(el.querySelector('[role="alert"]')?.textContent).toContain(
      "Detector model 'det' failed",
    );
  });
});

describe('ModelDetailComponent — log polling', () => {
  afterEach(() => jasmine.clock().uninstall());

  it('shows log text once when the server answers slower than the poll', async () => {
    jasmine.clock().install();
    const pending: (() => void)[] = [];
    spyOn(window, 'fetch').and.callFake(
      () =>
        new Promise<Response>((resolve) => {
          pending.push(() =>
            resolve(
              new Response('line\n', {
                status: 206,
                headers: { 'Content-Range': 'bytes 0-4/5' },
              }),
            ),
          );
        }),
    );
    await TestBed.configureTestingModule({
      imports: [ModelDetailComponent],
      providers: [
        {
          provide: ProjectInfoService,
          useValue: { projectInfo: { model_dir: '/m' } },
        },
      ],
    }).compileComponents();
    const fixture = TestBed.createComponent(ModelDetailComponent);
    fixture.componentRef.setInput('selectedModel', {
      model_relative_path: 'pose',
      model_kind: 'normal',
      config: { model: { model_type: 'heatmap', losses_to_use: [] } },
    });
    fixture.detectChanges();
    fixture.componentInstance.activeTab.set('logs');

    // Two polls go by while the first requests are still waiting.
    jasmine.clock().tick(3100);
    jasmine.clock().uninstall();
    pending.forEach((answer) => answer());
    await new Promise((r) => setTimeout(r, 50));
    fixture.detectChanges();

    const stdout = Array.from(
      (fixture.nativeElement as HTMLElement).querySelectorAll('.collapse'),
    ).find((el) => el.textContent?.includes('train_stdout.log'));
    expect(stdout?.querySelector('pre')?.textContent?.trim()).toBe('line');
    fixture.destroy();
  });
});

describe('ModelDetailComponent — hung log request', () => {
  afterEach(() => jasmine.clock().uninstall());

  it('asks for a log again after its request times out, without an error toast', async () => {
    jasmine.clock().install();
    // Stand-in for AbortSignal.timeout: the test decides when it fires.
    const timeouts: AbortController[] = [];
    spyOn(AbortSignal, 'timeout').and.callFake(() => {
      const c = new AbortController();
      timeouts.push(c);
      return c.signal;
    });
    let calls = 0;
    spyOn(window, 'fetch').and.callFake((_url, init) => {
      calls++;
      if (calls <= 2) {
        // The first request for each log hangs until its signal aborts.
        return new Promise<Response>((_resolve, reject) => {
          const signal = init!.signal!;
          signal.addEventListener('abort', () => reject(signal.reason));
        });
      }
      return Promise.resolve(
        new Response('line\n', {
          status: 206,
          headers: { 'Content-Range': 'bytes 0-4/5' },
        }),
      );
    });
    const toast = jasmine.createSpyObj('ToastService', ['showToast']);
    await TestBed.configureTestingModule({
      imports: [ModelDetailComponent],
      providers: [
        {
          provide: ProjectInfoService,
          useValue: { projectInfo: { model_dir: '/m' } },
        },
        { provide: ToastService, useValue: toast },
      ],
    }).compileComponents();
    const fixture = TestBed.createComponent(ModelDetailComponent);
    fixture.componentRef.setInput('selectedModel', {
      model_relative_path: 'pose',
      model_kind: 'normal',
      config: { model: { model_type: 'heatmap', losses_to_use: [] } },
    });
    fixture.detectChanges();
    fixture.componentInstance.activeTab.set('logs');

    timeouts.forEach((c) =>
      c.abort(new DOMException('timed out', 'TimeoutError')),
    );
    for (let i = 0; i < 20; i++) await Promise.resolve();
    jasmine.clock().tick(1600);
    jasmine.clock().uninstall();
    await new Promise((r) => setTimeout(r, 50));
    fixture.detectChanges();

    const stdout = Array.from(
      (fixture.nativeElement as HTMLElement).querySelectorAll('.collapse'),
    ).find((el) => el.textContent?.includes('train_stdout.log'));
    expect(stdout?.querySelector('pre')?.textContent?.trim()).toBe('line');
    expect(toast.showToast).not.toHaveBeenCalled();
    fixture.destroy();
  });
});

describe('ModelDetailComponent — browser without AbortSignal.any', () => {
  const saved = {
    any: Object.getOwnPropertyDescriptor(AbortSignal, 'any'),
    timeout: Object.getOwnPropertyDescriptor(AbortSignal, 'timeout'),
  };
  afterEach(() => {
    jasmine.clock().uninstall();
    Object.defineProperty(AbortSignal, 'any', saved.any!);
    Object.defineProperty(AbortSignal, 'timeout', saved.timeout!);
  });

  it('still loads the logs (Chrome < 116, Safari < 17.4)', async () => {
    for (const name of ['any', 'timeout']) {
      Object.defineProperty(AbortSignal, name, {
        value: undefined,
        configurable: true,
        writable: true,
      });
    }
    jasmine.clock().install();
    spyOn(window, 'fetch').and.callFake(() =>
      Promise.resolve(
        new Response('line\n', {
          status: 206,
          headers: { 'Content-Range': 'bytes 0-4/5' },
        }),
      ),
    );
    await TestBed.configureTestingModule({
      imports: [ModelDetailComponent],
      providers: [
        {
          provide: ProjectInfoService,
          useValue: { projectInfo: { model_dir: '/m' } },
        },
      ],
    }).compileComponents();
    const fixture = TestBed.createComponent(ModelDetailComponent);
    fixture.componentRef.setInput('selectedModel', {
      model_relative_path: 'pose',
      model_kind: 'normal',
      config: { model: { model_type: 'heatmap', losses_to_use: [] } },
    });
    fixture.detectChanges();
    fixture.componentInstance.activeTab.set('logs');

    jasmine.clock().tick(1600);
    jasmine.clock().uninstall();
    await new Promise((r) => setTimeout(r, 50));
    fixture.detectChanges();

    const stdout = Array.from(
      (fixture.nativeElement as HTMLElement).querySelectorAll('.collapse'),
    ).find((el) => el.textContent?.includes('train_stdout.log'));
    expect(stdout?.querySelector('pre')?.textContent?.trim()).toBe('line');
    fixture.destroy();
  });
});
