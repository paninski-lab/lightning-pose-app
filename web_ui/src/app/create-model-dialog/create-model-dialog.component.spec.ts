import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import CreateModelDialogComponent from './create-model-dialog.component';
import { ProjectInfoService } from '../project-info.service';
import { SessionService } from '../session.service';
import { CameraCalibrationService } from '../camera-calibration.service';
import { ToastService } from '../toast.service';
import { ModelType } from '../modelconf';
import { parse as yamlParse } from 'yaml';

function makeProjectInfoMock(
  views: string[],
  keypointNames = ['nose', 'tail'],
  lpVersion: string | null = null,
) {
  return {
    projectInfo: {
      views,
      data_dir: '/data',
      model_dir: '/models',
      keypoint_names: keypointNames,
    },
    globalContext: () =>
      lpVersion ? { versions: { 'lightning-pose': lpVersion } } : null,
  };
}

/** The epoch-counted part of LPA's config_default.yaml. */
const DEFAULT_CONFIG = {
  training: {
    unfreezing_epoch: 20,
    min_epochs: 300,
    max_epochs: 300,
    lr_scheduler: 'multisteplr',
    lr_scheduler_params: { multisteplr: { milestones: [150, 200, 250] } },
  },
};

function makeSessionServiceMock(defaultConfig: object = {}) {
  const mock = jasmine.createSpyObj('SessionService', [
    'getYamlFile',
    'getDefaultYamlFile',
    'getDefaultMultiviewYamlFile',
    'createTrainingTask',
    'countLabeledFrames',
    'allLabelFiles',
    'writeDefaultModelConfig',
    'recommendModelConfig',
    'listModels',
    'getDetectorConfidence',
    'suggestCropSize',
  ]);
  mock.listModels.and.returnValue(Promise.resolve({ models: [] }));
  mock.getDetectorConfidence.and.returnValue(Promise.resolve(null));
  mock.suggestCropSize.and.returnValue(
    Promise.resolve({
      suggested_crop_size: 576,
      source: 'detector',
      frames: 493,
      frame_size: [1120, 1120],
      coverage: { nose: 1, l_paw: 1 },
    }),
  );
  mock.getYamlFile.and.returnValue(Promise.resolve(null));
  mock.getDefaultYamlFile.and.returnValue(Promise.resolve(defaultConfig));
  mock.getDefaultMultiviewYamlFile.and.returnValue(
    Promise.resolve(defaultConfig),
  );
  mock.countLabeledFrames.and.returnValue(Promise.resolve(100));
  mock.allLabelFiles.and.returnValue([
    {
      key: 'CollectedData.csv',
      views: [{ viewName: 'unknown', csvPath: '/data/CollectedData.csv' }],
    },
  ]);
  return mock;
}

function makeCameraCalibrationServiceMock() {
  const mock = jasmine.createSpyObj('CameraCalibrationService', [
    'projectHasCalibrations',
    'getCalibrationStatus',
  ]);
  mock.projectHasCalibrations.and.returnValue(Promise.resolve(false));
  return mock;
}

async function createComponent(
  views: string[],
  sessionService = makeSessionServiceMock(),
  keypointNames?: string[],
  lpVersion: string | null = null,
): Promise<ComponentFixture<CreateModelDialogComponent>> {
  await TestBed.configureTestingModule({
    imports: [CreateModelDialogComponent],
    providers: [
      {
        provide: ProjectInfoService,
        useValue: makeProjectInfoMock(views, keypointNames, lpVersion),
      },
      { provide: SessionService, useValue: sessionService },
      {
        provide: CameraCalibrationService,
        useValue: makeCameraCalibrationServiceMock(),
      },
      {
        provide: ToastService,
        useValue: jasmine.createSpyObj('ToastService', ['showToast']),
      },
      provideHttpClient(),
      provideHttpClientTesting(),
    ],
  }).compileComponents();

  const fixture = TestBed.createComponent(CreateModelDialogComponent);
  fixture.detectChanges();
  return fixture;
}

/** The config the dialog would write, as shown in the YAML preview. */
async function previewConfig(
  fixture: ComponentFixture<CreateModelDialogComponent>,
): Promise<any> {
  await fixture.componentInstance.onPreviewYamlClick();
  return yamlParse(fixture.componentInstance['yamlPreviewText']());
}

const MULTIVIEW_LOSSES_ON = {
  multiviewLosses: {
    supervised_reprojection_heatmap_mse: { enabled: true, logWeight: 3.0 },
  },
};

describe('CreateModelDialogComponent — imgaug_3d in config patch', () => {
  describe('multiview project', () => {
    let component: CreateModelDialogComponent;

    beforeEach(async () => {
      component = (await createComponent(['top', 'bot'])).componentInstance;
    });

    it('sets imgaug_3d to true when calibrations are on', () => {
      component['useCameraCalibrations'].set(true);
      const patch = component['computeConfigPatch']({ augmentation: 'dlc' });
      expect(patch.training?.imgaug_3d).toBe(true);
    });

    it('sets imgaug_3d to false when calibrations are off', () => {
      component['useCameraCalibrations'].set(false);
      const patch = component['computeConfigPatch']({ augmentation: 'dlc' });
      expect(patch.training?.imgaug_3d).toBe(false);
    });

    it('sets imgaug_3d even when augmentation is absent from formObject', () => {
      component['useCameraCalibrations'].set(true);
      const patch = component['computeConfigPatch']({});
      expect(patch.training?.imgaug_3d).toBe(true);
    });
  });

  describe('singleview project', () => {
    let component: CreateModelDialogComponent;

    beforeEach(async () => {
      component = (await createComponent(['top'])).componentInstance;
    });

    it('does not set imgaug_3d', () => {
      const patch = component['computeConfigPatch']({ augmentation: 'dlc' });
      expect(patch.training?.imgaug_3d).toBeUndefined();
    });
  });
});

describe('CreateModelDialogComponent — learning rate', () => {
  const BASE = { training: { optimizer_params: { learning_rate: 1e-3 } } };

  async function open(views: string[], base: object = BASE) {
    const fixture = await createComponent(views, makeSessionServiceMock(base));
    await fixture.whenStable();
    return { fixture, component: fixture.componentInstance };
  }

  function lr(component: CreateModelDialogComponent): number {
    return component['trainingForm'].controls['learningRate'].value;
  }

  it('single-view: a ViT backbone starts at 5e-5, others at the base config rate', async () => {
    const { fixture, component } = await open(['top']);
    const backbone = component['generalForm'].controls['backbone'];
    backbone.setValue('vits_dino');
    expect(lr(component)).toBe(5e-5);
    expect(
      (await previewConfig(fixture)).training.optimizer_params.learning_rate,
    ).toBe(5e-5);
    backbone.setValue('resnet50');
    expect(lr(component)).toBe(1e-3);
  });

  it('keeps a typed learning rate when the backbone changes', async () => {
    const { component } = await open(['top']);
    component['trainingForm'].controls['learningRate'].setValue(2e-4);
    component['markLearningRateEdited']();
    component['generalForm'].controls['backbone'].setValue('vits_dino');
    expect(lr(component)).toBe(2e-4);
  });

  it('multiview: uses the base config rate for every backbone', async () => {
    const { component } = await open(['top', 'bot'], {
      training: { optimizer_params: { learning_rate: 5e-5 } },
    });
    expect(lr(component)).toBe(5e-5);
    component['generalForm'].controls['backbone'].setValue('vits_dino');
    expect(lr(component)).toBe(5e-5);
  });
});

describe('CreateModelDialogComponent — training options (#190)', () => {
  const BASE = {
    data: { image_resize_dims: { height: 384, width: 256 } },
    model: { heatmap_loss_type: 'kl' },
    training: {
      optimizer: 'AdamW',
      optimizer_params: { learning_rate: 1e-3 },
      early_stopping: false,
      early_stop_patience: 3,
      imgaug_hflip: false,
      rng_seed_model_pt: 7,
    },
  };

  async function open(views: string[], keypoints?: string[]) {
    const fixture = await createComponent(
      views,
      makeSessionServiceMock(BASE),
      keypoints,
    );
    await fixture.whenStable();
    const component = fixture.componentInstance;
    component.handleTabClick('training');
    fixture.detectChanges();
    return { fixture, component };
  }

  function input(
    fixture: ComponentFixture<CreateModelDialogComponent>,
    label: string,
  ) {
    return fixture.nativeElement.querySelector(
      `[aria-label="${label}"]`,
    ) as HTMLInputElement | null;
  }

  it('starts each new field from the base config', async () => {
    const { component } = await open(['top']);
    const t = component['trainingForm'].controls;
    expect(t['imageHeight'].value).toBe(384);
    expect(t['imageWidth'].value).toBe(256);
    expect(t['optimizer'].value).toBe('AdamW');
    expect(t['heatmapLossType'].value).toBe('kl');
    expect(component['dataForm'].controls['modelSeed'].value).toBe(7);
  });

  it('writes image size, optimizer, heatmap loss, early stopping and model seed', async () => {
    const { fixture, component } = await open(['top']);
    const t = component['trainingForm'].controls;
    t['imageHeight'].setValue(128);
    t['imageWidth'].setValue(512);
    t['optimizer'].setValue('Adam');
    t['heatmapLossType'].setValue('js');
    t['earlyStopping'].setValue(true);
    t['earlyStopPatience'].setValue(5);
    component['dataForm'].controls['modelSeed'].setValue(3);
    const config = await previewConfig(fixture);
    expect(config.data.image_resize_dims).toEqual({ height: 128, width: 512 });
    expect(config.training.optimizer).toBe('Adam');
    expect(config.model.heatmap_loss_type).toBe('js');
    expect(config.training.early_stopping).toBeTrue();
    expect(config.training.early_stop_patience).toBe(5);
    expect(config.training.rng_seed_model_pt).toBe(3);
  });

  it('refuses an image size that is not a multiple of 128', async () => {
    const { fixture, component } = await open(['top']);
    component['trainingForm'].controls['imageHeight'].setValue(200);
    fixture.detectChanges();
    expect(component['trainingForm'].valid).toBeFalse();
    expect(fixture.nativeElement.textContent).toContain('multiples of 128');
  });

  it('offers DLC-LR augmentation', async () => {
    const { component } = await open(['top']);
    expect(
      component['augmentationOptions']().map((o: { value: string }) => o.value),
    ).toContain('dlc-lr');
  });

  it('single-view: horizontal flip writes imgaug_hflip', async () => {
    const { fixture, component } = await open(['top']);
    expect(input(fixture, 'Horizontal flip')!.disabled).toBeFalse();
    component['trainingForm'].controls['hflip'].setValue(true);
    expect((await previewConfig(fixture)).training.imgaug_hflip).toBeTrue();
  });

  it('turns horizontal flip off, saying why, when a _left keypoint has no _right', async () => {
    const { fixture } = await open(
      ['top'],
      ['nose', 'paw_left', 'ear_left', 'ear_right'],
    );
    const box = input(fixture, 'Horizontal flip')!;
    expect(box.disabled).toBeTrue();
    expect(box.closest('[data-tip]')!.getAttribute('data-tip')).toContain(
      'paw_left',
    );
  });

  it('multiview: no horizontal flip (LP does not support it for multiview models)', async () => {
    const { fixture } = await open(['top', 'bot']);
    expect(input(fixture, 'Horizontal flip')).toBeNull();
    expect((await previewConfig(fixture)).training.imgaug_hflip).toBeFalse();
  });
});

describe('CreateModelDialogComponent — project default config (#190)', () => {
  it('without configs/default.yaml, says so and creates it on request', async () => {
    const session = makeSessionServiceMock(DEFAULT_CONFIG);
    session.writeDefaultModelConfig.and.callFake(async () => {
      session.getYamlFile.and.returnValue(Promise.resolve(DEFAULT_CONFIG));
      return '/data/configs/default.yaml';
    });
    const fixture = await createComponent(['top'], session);
    await fixture.whenStable();
    fixture.detectChanges();
    const text = () =>
      fixture.nativeElement.querySelector('[data-testid="base-config"]')
        .textContent;
    const createButton = () =>
      Array.from(fixture.nativeElement.querySelectorAll('button')).find((b) =>
        (b as HTMLButtonElement).textContent!.includes(
          'Create project default config',
        ),
      ) as HTMLButtonElement | undefined;
    expect(text()).toContain('no default config');

    createButton()!.click();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(session.writeDefaultModelConfig).toHaveBeenCalledTimes(1);
    expect(text()).toContain("project's default config");
    expect(createButton()).toBeUndefined();
  });

  it('with configs/default.yaml, uses it and offers no create button', async () => {
    const session = makeSessionServiceMock(DEFAULT_CONFIG);
    session.getYamlFile.and.returnValue(Promise.resolve(DEFAULT_CONFIG));
    const fixture = await createComponent(['top'], session);
    await fixture.whenStable();
    fixture.detectChanges();
    expect(
      fixture.nativeElement.querySelector('[data-testid="base-config"]')
        .textContent,
    ).toContain("project's default config");
    expect(fixture.nativeElement.textContent).not.toContain(
      'Create project default config',
    );
  });
});

describe('CreateModelDialogComponent — recommended settings (#190)', () => {
  const RECOMMENDATION = {
    recommendation: {
      model_type: 'heatmap',
      backbone: 'vits_dino',
      image_resize_height: 256,
      image_resize_width: 256,
      train_batch_size: 8,
      max_epochs: 500,
      optimizer: 'AdamW',
      learning_rate: 5e-5,
      imgaug: 'dlc-top-down',
      losses_to_use: ['temporal'],
      dali_train_sequence_length: 8,
      rationale: {
        backbone: 'vits_dino is a strong default',
        max_epochs: 'few frames',
      },
    },
    gpu: { name: 'Test GPU', vram_gb: 12 },
    labeledFrames: 40,
    imageHeight: 200,
    imageWidth: 300,
  };

  async function open() {
    const session = makeSessionServiceMock(DEFAULT_CONFIG);
    session.recommendModelConfig.and.returnValue(
      Promise.resolve(RECOMMENDATION),
    );
    const fixture = await createComponent(['top'], session);
    await fixture.whenStable();
    const component = fixture.componentInstance;
    component.handleTabClick('training');
    fixture.detectChanges();
    const button = () =>
      Array.from(fixture.nativeElement.querySelectorAll('button')).find((b) =>
        (b as HTMLButtonElement).textContent!.includes(
          'Use recommended settings',
        ),
      ) as HTMLButtonElement;
    return { fixture, component, session, button };
  }

  it('needs a label file first', async () => {
    const { button } = await open();
    expect(button().disabled).toBeTrue();
  });

  it("fills the form from LP's recommendation and lists LP's reasons", async () => {
    const { fixture, component, session, button } = await open();
    component['dataForm'].controls['labelFile'].setValue('CollectedData.csv');
    fixture.detectChanges();
    button().click();
    await fixture.whenStable();
    fixture.detectChanges();

    expect(session.recommendModelConfig).toHaveBeenCalledWith(
      jasmine.objectContaining({
        csvPaths: ['/data/CollectedData.csv'],
        viewNames: [],
      }),
    );
    const g = component['generalForm'].controls;
    const t = component['trainingForm'].controls;
    expect(g['backbone'].value).toBe('vits_dino');
    expect(g['modelType'].value).toBe(ModelType.S_SUP);
    expect(t['labeledBatchSize'].value).toBe(8);
    expect(t['unlabeledBatchSize'].value).toBe(8);
    expect(t['epochs'].value).toBe(500);
    expect(t['optimizer'].value).toBe('AdamW');
    expect(t['learningRate'].value).toBe(5e-5);
    expect(t['augmentation'].value).toBe('dlc-top-down');
    const reasons = fixture.nativeElement.querySelector(
      '[data-testid="recommendation-reasons"]',
    ).textContent;
    expect(reasons).toContain('vits_dino is a strong default');
    expect(reasons).toContain('Test GPU');
  });
});

describe('CreateModelDialogComponent — reprojection loss in config patch', () => {
  describe('multiview project', () => {
    let component: CreateModelDialogComponent;

    beforeEach(async () => {
      component = (await createComponent(['top', 'bot'])).componentInstance;
    });

    it('includes reprojection log_weight when calibrations are on and loss is enabled', () => {
      component['useCameraCalibrations'].set(true);
      const patch = component['computeConfigPatch'](MULTIVIEW_LOSSES_ON);
      expect(
        patch.losses?.supervised_reprojection_heatmap_mse?.log_weight,
      ).toBe(3.0);
    });

    it('omits reprojection log_weight when calibrations are off', () => {
      component['useCameraCalibrations'].set(false);
      const patch = component['computeConfigPatch'](MULTIVIEW_LOSSES_ON);
      expect(patch.losses?.supervised_reprojection_heatmap_mse).toBeUndefined();
    });

    it('omits reprojection log_weight when loss is disabled', () => {
      component['useCameraCalibrations'].set(true);
      const patch = component['computeConfigPatch']({
        multiviewLosses: {
          supervised_reprojection_heatmap_mse: {
            enabled: false,
            logWeight: 3.0,
          },
        },
      });
      expect(patch.losses?.supervised_reprojection_heatmap_mse).toBeUndefined();
    });
  });

  describe('singleview project', () => {
    let component: CreateModelDialogComponent;

    beforeEach(async () => {
      component = (await createComponent(['top'])).componentInstance;
    });

    it('omits reprojection log_weight regardless of loss form values', () => {
      const patch = component['computeConfigPatch'](MULTIVIEW_LOSSES_ON);
      expect(patch.losses?.supervised_reprojection_heatmap_mse).toBeUndefined();
    });
  });
});

describe('CreateModelDialogComponent — epochs scale the schedule (#172)', () => {
  async function previewFor(epochs: number, config: object = DEFAULT_CONFIG) {
    const fixture = await createComponent(
      ['top'],
      makeSessionServiceMock(config),
    );
    await fixture.whenStable();
    const component = fixture.componentInstance;
    component['trainingForm'].controls['epochs'].setValue(epochs);
    await component.onPreviewYamlClick();
    return { fixture, config: yamlParse(component['yamlPreviewText']()) };
  }

  it('writes unfreezing epoch 7 and milestones 50, 67, 83 for 100 epochs', async () => {
    const { config } = await previewFor(100);
    expect(config.training.max_epochs).toBe(100);
    expect(config.training.min_epochs).toBe(100);
    expect(config.training.unfreezing_epoch).toBe(7);
    expect(config.training.lr_scheduler_params.multisteplr.milestones).toEqual([
      50, 67, 83,
    ]);
  });

  it('writes the same schedule as before at 300 epochs', async () => {
    const { config } = await previewFor(300);
    expect(config.training.unfreezing_epoch).toBe(20);
    expect(config.training.lr_scheduler_params.multisteplr.milestones).toEqual([
      150, 200, 250,
    ]);
  });

  it('shows the scaled schedule under Epochs as the value changes', async () => {
    const fixture = await createComponent(
      ['top'],
      makeSessionServiceMock(DEFAULT_CONFIG),
    );
    await fixture.whenStable();
    const component = fixture.componentInstance;
    component.handleTabClick('training');
    fixture.detectChanges();
    const input: HTMLInputElement = fixture.nativeElement.querySelector(
      'input[formcontrolname="epochs"]',
    );
    input.value = '150';
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    const hint = fixture.nativeElement.querySelector(
      '[data-testid="epoch-schedule-hint"]',
    );
    expect(hint.textContent.trim()).toBe(
      'Backbone unfreezes at epoch 10. Learning rate drops at epochs 75, 100, 125.',
    );
  });

  it('leaves a step-based base config alone and disables Epochs', async () => {
    const steps = {
      training: {
        unfreezing_step: 100,
        min_steps: 5000,
        max_steps: 5000,
        lr_scheduler: 'multisteplr',
        lr_scheduler_params: { multisteplr: { milestone_steps: [2500] } },
      },
    };
    const { fixture, config } = await previewFor(100, steps);
    expect(config.training.max_epochs).toBeUndefined();
    expect(config.training.min_epochs).toBeUndefined();
    expect(config.training.max_steps).toBe(5000);

    fixture.componentInstance.handleTabClick('training');
    fixture.detectChanges();
    const input: HTMLInputElement = fixture.nativeElement.querySelector(
      'input[formcontrolname="epochs"]',
    );
    expect(input.disabled).toBeTrue();
    expect(
      fixture.nativeElement.querySelector('[data-testid="epoch-schedule-hint"]')
        .textContent,
    ).toContain('counts in steps');
  });
});

describe('CreateModelDialogComponent — Pose PCA needs enough frames (#54)', () => {
  // 17 keypoints: 34 PCA dimensions, so a 95/5 split needs 35 labeled frames.
  const KEYPOINTS = Array.from({ length: 17 }, (_, i) => `kp${i}`);

  async function open(labeledFrames: number) {
    const session = makeSessionServiceMock(DEFAULT_CONFIG);
    session.countLabeledFrames.and.returnValue(Promise.resolve(labeledFrames));
    const fixture = await createComponent(['top'], session, KEYPOINTS);
    const component = fixture.componentInstance;
    component['generalForm'].controls['modelType'].setValue(ModelType.S_SUP);
    component['dataForm'].controls['labelFile'].setValue('CollectedData.csv');
    fixture.detectChanges();
    await fixture.whenStable();
    component.handleTabClick('training');
    fixture.detectChanges();
    const checkbox: HTMLInputElement = fixture.nativeElement.querySelector(
      'input[aria-label="Pose PCA"]',
    );
    return { fixture, component, session, checkbox };
  }

  it('disables and unchecks Pose PCA with too few frames, and says how many are needed', async () => {
    const { fixture, session, checkbox } = await open(34);
    expect(session.countLabeledFrames).toHaveBeenCalledWith(
      '/data/CollectedData.csv',
    );
    expect(checkbox.disabled).toBeTrue();
    expect(checkbox.checked).toBeFalse();
    const tip = checkbox.closest('[data-tip]')!;
    expect(tip.getAttribute('data-tip')).toBe(
      'Pose PCA needs at least 35 labeled frames for 17 keypoints (you have 34).',
    );
    // Opens to the right: centered below, the dialog's left edge cuts it off.
    expect(tip.classList).toContain('tooltip-right');
    const { config } = await previewConfig(fixture);
    expect(config.model.losses_to_use).toEqual(['temporal']);
    expect(config.data.columns_for_singleview_pca).toBeUndefined();
  });

  it('keeps Pose PCA available with enough frames', async () => {
    const { fixture, checkbox } = await open(35);
    expect(checkbox.disabled).toBeFalse();
    expect(checkbox.checked).toBeTrue();
    expect(checkbox.closest('[data-tip]')).toBeNull();
    const { config } = await previewConfig(fixture);
    expect(config.model.losses_to_use).toEqual(['temporal', 'pca_singleview']);
  });

  it('rechecks when the train split changes, restoring the earlier choice', async () => {
    const { fixture, component, checkbox } = await open(35);
    const split = component['dataForm'].controls['trainValSplit'];
    split.setValue({ trainProb: 0.8, valProb: 0.2 });
    fixture.detectChanges();
    expect(checkbox.disabled).toBeTrue();
    split.setValue({ trainProb: 0.95, valProb: 0.05 });
    fixture.detectChanges();
    expect(checkbox.disabled).toBeFalse();
    expect(checkbox.checked).toBeTrue();
  });

  it('does not hang or block Pose PCA while a negative Train prob is typed', async () => {
    const { fixture, component, checkbox } = await open(34);
    const split = component['dataForm'].controls['trainValSplit'];
    split.setValue({ trainProb: -0.5, valProb: 0.05 });
    fixture.detectChanges();
    expect(checkbox.disabled).toBeFalse();
    expect(checkbox.closest('[data-tip]')).toBeNull();
  });

  async function previewConfig(
    fixture: ComponentFixture<CreateModelDialogComponent>,
  ) {
    await fixture.componentInstance.onPreviewYamlClick();
    return {
      config: yamlParse(fixture.componentInstance['yamlPreviewText']()),
    };
  }
});

describe('CreateModelDialogComponent — crop and zoom (#209)', () => {
  const KEYPOINTS = ['nose', 'l_paw', 'r_paw', 'tailbase'];

  function model(
    name: string,
    opts: {
      status?: string;
      modelType?: string;
      keypoints?: string[];
      cropzoom?: object;
      eks?: boolean;
    } = {},
  ): any {
    if (opts.eks) {
      return {
        model_name: name,
        model_relative_path: name,
        model_kind: 'eks',
        ensemble_config: { members: [] },
      };
    }
    return {
      model_name: name,
      model_relative_path: name,
      model_kind: 'normal',
      config: {
        data: {
          csv_file: 'CollectedData.csv',
          keypoint_names: opts.keypoints ?? KEYPOINTS,
        },
        model: { model_type: opts.modelType ?? 'heatmap', losses_to_use: [] },
      },
      cropzoom_config: opts.cropzoom ?? null,
      status: { status: opts.status ?? 'COMPLETED' },
    };
  }

  const MODELS = [
    model('det', { keypoints: ['l_paw', 'r_paw', 'tailbase'] }),
    model('det_training', { status: 'TRAINING' }),
    model('det_failed', { status: 'FAILED' }),
    model('ctx', { modelType: 'heatmap_mhcrnn' }),
    model('ens', { eks: true }),
    model('pose_on_det2', {
      cropzoom: {
        detector: 'det2',
        crop_ratio: null,
        crop_size: 320,
        anchor_keypoints: ['nose', 'tailbase'],
      },
    }),
    model('det2'),
  ];

  async function open(
    views = ['top'],
    lpVersion: string | null = '2.4.4',
    models = MODELS,
    keypoints = KEYPOINTS,
  ) {
    const session = makeSessionServiceMock(DEFAULT_CONFIG);
    session.listModels.and.returnValue(Promise.resolve({ models }));
    session.createTrainingTask.and.returnValue(Promise.resolve());
    const fixture = await createComponent(views, session, keypoints, lpVersion);
    await fixture.whenStable();
    fixture.detectChanges();
    const component = fixture.componentInstance;
    component['generalForm'].controls['modelName'].setValue('pose');
    component['dataForm'].controls['labelFile'].setValue('CollectedData.csv');
    fixture.detectChanges();
    return { fixture, component, session };
  }

  function q<T extends HTMLElement>(
    fixture: ComponentFixture<CreateModelDialogComponent>,
    label: string,
  ): T | null {
    return fixture.nativeElement.querySelector(`[aria-label="${label}"]`);
  }

  async function chooseDetector(
    fixture: ComponentFixture<CreateModelDialogComponent>,
    name: string,
  ) {
    const select = q<HTMLSelectElement>(fixture, 'Detector')!;
    select.value = name;
    select.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    await settle(fixture);
  }

  /** Let the debounced crop-size suggestion arrive. */
  async function settle(fixture: ComponentFixture<CreateModelDialogComponent>) {
    await new Promise((resolve) => setTimeout(resolve, 350));
    await fixture.whenStable();
    fixture.detectChanges();
  }

  async function create(fixture: ComponentFixture<CreateModelDialogComponent>) {
    await fixture.componentInstance.onCreateClick();
  }

  it('is not offered in multiview projects', async () => {
    const { fixture, session } = await open(['top', 'bot']);
    expect(q(fixture, 'Detector')).toBeNull();
    expect(q(fixture, 'Train on some keypoints only')).toBeNull();
    await create(fixture);
    expect(session.createTrainingTask).toHaveBeenCalledWith(
      'pose',
      jasmine.any(String),
      {},
    );
  });

  it('offers only models that can be a detector', async () => {
    const { fixture } = await open();
    const options = Array.from(
      q<HTMLSelectElement>(fixture, 'Detector')!.options,
    ).map((o) => o.value);
    // Context, EKS, failed and crop-and-zoom models can't be detectors.
    expect(options).toEqual(['', 'det', 'det_training', 'det2']);
  });

  it('offers a detector trained outside the app only when it has a checkpoint', async () => {
    // No train_status.json: copied in after training with the CLI, or never trained.
    const noStatus = (name: string, hasCheckpoint: boolean) => ({
      ...model(name),
      status: null,
      has_checkpoint: hasCheckpoint,
    });
    const { fixture } = await open(['top'], '2.4.4', [
      noStatus('cli_trained', true),
      noStatus('never_trained', false),
    ]);
    const options = Array.from(
      q<HTMLSelectElement>(fixture, 'Detector')!.options,
    ).map((o) => o.value);
    expect(options).toEqual(['', 'cli_trained']);
  });

  it('with a detector: box options, supervised non-context model only, and the setting is sent', async () => {
    const { fixture, component, session } = await open();
    expect(q(fixture, 'Crop ratio')).toBeNull();
    await chooseDetector(fixture, 'det');

    const types = component['modelTypeOptions']();
    expect(types).toEqual([ModelType.SUP]);
    expect(component['generalForm'].controls['modelType'].value).toBe(
      ModelType.SUP,
    );
    // Fixed size is the default; a ratio is the advanced choice.
    const mode = q<HTMLSelectElement>(fixture, 'Box size')!;
    expect(mode.value).toBe('size');
    mode.value = 'ratio';
    mode.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    const ratio = q<HTMLInputElement>(fixture, 'Crop ratio')!;
    expect(ratio.value).toBe('2');
    ratio.value = '2.5';
    ratio.dispatchEvent(new Event('input'));
    // Anchor keypoints are the detector's; uncheck one.
    expect(q(fixture, 'Anchor keypoint nose')).toBeNull();
    q<HTMLInputElement>(fixture, 'Anchor keypoint tailbase')!.click();
    const thresh = q<HTMLInputElement>(
      fixture,
      'Detector confidence threshold',
    )!;
    expect(thresh.value).toBe('0.5');
    thresh.value = '0.3';
    thresh.dispatchEvent(new Event('input'));
    fixture.detectChanges();

    await create(fixture);
    expect(session.createTrainingTask).toHaveBeenCalledWith(
      'pose',
      jasmine.any(String),
      {
        cropzoom: {
          detector: 'det',
          crop_ratio: 2.5,
          crop_size: null,
          anchor_keypoints: ['l_paw', 'r_paw'],
          detector_confidence_thresh: 0.3,
        },
      },
    );
    const config = yamlParse(
      session.createTrainingTask.calls.mostRecent().args[1],
    );
    expect(config.model.model_type).toBe('heatmap');
    expect(config.model.losses_to_use).toEqual([]);
  });

  it('a detector that already has a pose model keeps its box setting, locked', async () => {
    const { fixture, session } = await open();
    await chooseDetector(fixture, 'det2');

    expect(q<HTMLSelectElement>(fixture, 'Box size')!.disabled).toBeTrue();
    const size = q<HTMLInputElement>(fixture, 'Crop size')!;
    // The detector's size, not the suggestion (576).
    expect(size.value).toBe('320');
    expect(session.suggestCropSize.calls.mostRecent().args[0].cropSize).toBe(
      320,
    );
    expect(size.disabled).toBeTrue();
    expect(
      q<HTMLInputElement>(fixture, 'Anchor keypoint l_paw')!.checked,
    ).toBeFalse();
    expect(
      q<HTMLInputElement>(fixture, 'Anchor keypoint nose')!.disabled,
    ).toBeTrue();
    expect(
      fixture.nativeElement.querySelector('[data-testid="box-locked"]')
        .textContent,
    ).toContain('pose_on_det2');
    // Its cropzoom.yaml predates the threshold: 0, every anchor.
    const thresh = q<HTMLInputElement>(
      fixture,
      'Detector confidence threshold',
    )!;
    expect(thresh.value).toBe('0');
    expect(thresh.disabled).toBeTrue();

    await create(fixture);
    expect(session.createTrainingTask.calls.mostRecent().args[2]).toEqual({
      cropzoom: {
        detector: 'det2',
        crop_ratio: null,
        crop_size: 320,
        anchor_keypoints: ['nose', 'tailbase'],
        detector_confidence_thresh: 0,
      },
    });
  });

  it('fills in the suggested fixed crop size and sends it', async () => {
    const { fixture, session } = await open();
    await chooseDetector(fixture, 'det');

    expect(session.suggestCropSize).toHaveBeenCalledWith({
      detector: 'det',
      labelFile: jasmine.any(String),
      anchorKeypoints: [],
      confidenceThresh: 0.5,
      cropSize: null,
      cropRatio: null,
    });
    expect(q<HTMLInputElement>(fixture, 'Crop size')!.value).toBe('576');
    const text = fixture.nativeElement.querySelector(
      '[data-testid="crop-size-suggestion"]',
    ).textContent;
    expect(text).toContain('576');
    expect(text).toContain('493');

    await create(fixture);
    expect(
      session.createTrainingTask.calls.mostRecent().args[2].cropzoom,
    ).toEqual(jasmine.objectContaining({ crop_size: 576, crop_ratio: null }));
  });

  it('keeps a typed crop size and warns about the labels it leaves out', async () => {
    const { fixture, session } = await open();
    await chooseDetector(fixture, 'det');
    session.suggestCropSize.and.returnValue(
      Promise.resolve({
        suggested_crop_size: 576,
        source: 'labels',
        frames: 10,
        frame_size: null,
        coverage: { nose: 0.4, l_paw: 0.97, tailbase: 1 },
      }),
    );
    const size = q<HTMLInputElement>(fixture, 'Crop size')!;
    size.value = '256';
    size.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    await settle(fixture);

    expect(session.suggestCropSize.calls.mostRecent().args[0].cropSize).toBe(
      256,
    );
    expect(size.value).toBe('256');
    const warning = fixture.nativeElement.querySelector(
      '[data-testid="low-crop-coverage"]',
    );
    expect(warning.querySelector('code').textContent).toBe('nose');
    expect(warning.querySelectorAll('code').length).toBe(1);
    await create(fixture);
    expect(
      session.createTrainingTask.calls.mostRecent().args[2].cropzoom.crop_size,
    ).toBe(256);
  });

  it('warns about an anchor keypoint the detector is rarely sure of', async () => {
    const { fixture, session } = await open();
    session.getDetectorConfidence.and.returnValue(
      Promise.resolve({ l_paw: 0.98, r_paw: 0.5, tailbase: 0.03 }),
    );
    await chooseDetector(fixture, 'det');
    expect(session.getDetectorConfidence).toHaveBeenCalledWith('det');
    const warnings = () =>
      Array.from(
        fixture.nativeElement.querySelectorAll(
          '[data-testid="low-confidence-anchor"]',
        ) as NodeListOf<HTMLElement>,
      ).map((p) => p.querySelector('code')!.textContent);
    expect(warnings()).toEqual(['tailbase']);

    // Left out of the anchors: no warning.
    q<HTMLInputElement>(fixture, 'Anchor keypoint tailbase')!.click();
    fixture.detectChanges();
    expect(warnings()).toEqual([]);
  });

  it('refuses a confidence threshold of 1 or more', async () => {
    const { fixture, component } = await open();
    await chooseDetector(fixture, 'det');
    const thresh = q<HTMLInputElement>(
      fixture,
      'Detector confidence threshold',
    )!;
    thresh.value = '1';
    thresh.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(component.formInvalidReason()).toContain('confidence threshold');
  });

  it('a detector can train on some of the keypoints', async () => {
    const { fixture, component, session } = await open();
    q<HTMLInputElement>(fixture, 'Train on some keypoints only')!.click();
    fixture.detectChanges();
    for (const kp of ['nose', 'l_paw']) {
      q<HTMLInputElement>(fixture, `Detector keypoint ${kp}`)!.click();
    }
    fixture.detectChanges();
    // A box needs at least two keypoints.
    expect(component.formInvalidReason()).toBe('');

    await create(fixture);
    expect(session.createTrainingTask.calls.mostRecent().args[2]).toEqual({
      detectorKeypoints: ['r_paw', 'tailbase'],
    });
  });

  it("checks horizontal flip pairs on the detector's keypoints when it trains on some only", async () => {
    const { fixture } = await open(['top'], '2.4.4', MODELS, [
      'nose',
      'paw_left',
      'paw_right',
      'tailbase',
    ]);
    const hflip = async () => {
      fixture.componentInstance.handleTabClick('training');
      fixture.detectChanges();
      await fixture.whenStable();
      fixture.detectChanges();
      return q<HTMLInputElement>(fixture, 'Horizontal flip')!;
    };
    const general = () => {
      fixture.componentInstance.handleTabClick('general');
      fixture.detectChanges();
    };
    expect((await hflip()).disabled).toBeFalse();

    general();
    q<HTMLInputElement>(fixture, 'Train on some keypoints only')!.click();
    fixture.detectChanges();
    for (const kp of ['nose', 'paw_right']) {
      q<HTMLInputElement>(fixture, `Detector keypoint ${kp}`)!.click();
    }
    fixture.detectChanges();
    const box = await hflip();
    expect(box.disabled).toBeTrue();
    expect(box.closest('[data-tip]')!.getAttribute('data-tip')).toContain(
      'paw_left',
    );

    general();
    q<HTMLInputElement>(fixture, 'Train on some keypoints only')!.click();
    fixture.detectChanges();
    expect((await hflip()).disabled).toBeFalse();
  });

  it('a detector needs at least two keypoints', async () => {
    const { fixture, component } = await open();
    q<HTMLInputElement>(fixture, 'Train on some keypoints only')!.click();
    fixture.detectChanges();
    for (const kp of ['nose', 'l_paw', 'r_paw']) {
      q<HTMLInputElement>(fixture, `Detector keypoint ${kp}`)!.click();
    }
    fixture.detectChanges();
    expect(component.formInvalidReason()).toContain('two keypoints');
  });

  it('needs Lightning Pose 2.4.4 or later', async () => {
    const { fixture } = await open(['top'], '2.4.3');
    expect(q<HTMLSelectElement>(fixture, 'Detector')!.disabled).toBeTrue();
    expect(
      fixture.nativeElement.querySelector('[data-testid="crop-and-zoom"]')
        .textContent,
    ).toContain('2.4.4');
  });
});
