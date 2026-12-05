import { ComponentFixture, TestBed } from '@angular/core/testing';
import { CropZoomSectionComponent } from './crop-zoom-section.component';
import { SessionService } from '../../session.service';
import { ModelListResponseEntry } from '../../modelconf';

function entry(
  name: string,
  status: string,
  extra: Partial<ModelListResponseEntry> = {},
  modelType = 'heatmap',
): ModelListResponseEntry {
  return {
    model_name: name,
    model_relative_path: name,
    model_kind: 'normal',
    config: {
      data: { csv_file: 'CollectedData.csv' },
      model: { model_type: modelType },
    } as any,
    status: { status: status as any },
    ...extra,
  };
}

const POSE = entry('pose1', 'COMPLETED', {
  cropzoom_config: {
    detector: 'det',
    crop_size: null,
    crop_ratio: 3,
    anchor_keypoints: ['nose', 'ear'],
    detector_confidence_thresh: 0.2,
  },
});

async function setup(models: ModelListResponseEntry[]) {
  const session = jasmine.createSpyObj('SessionService', [
    'listModels',
    'suggestCropSize',
  ]);
  session.listModels.and.resolveTo({ models });
  session.suggestCropSize.and.callFake(async (req: any) => ({
    suggested_crop_size: 96,
    coverage: { nose: 1, ear: 1, tail: req.cropSize === 64 ? 0.5 : 0.9 },
  }));
  await TestBed.configureTestingModule({
    imports: [CropZoomSectionComponent],
    providers: [{ provide: SessionService, useValue: session }],
  }).compileComponents();
  const fixture = TestBed.createComponent(CropZoomSectionComponent);
  fixture.componentRef.setInput('csvFile', '/data/CollectedData.csv');
  fixture.componentRef.setInput('keypoints', ['nose', 'ear', 'tail']);
  fixture.autoDetectChanges();
  await fixture.whenStable();
  return { fixture, session };
}

const el = (f: ComponentFixture<unknown>, sel: string) =>
  f.nativeElement.querySelector(sel);

async function choose(f: ComponentFixture<unknown>, detector: string) {
  const select = el(f, 'select[aria-label="Detector"]') as HTMLSelectElement;
  select.value = detector;
  select.dispatchEvent(new Event('change'));
  await new Promise((r) => setTimeout(r, 350)); // the suggestion is debounced
  await f.whenStable();
}

describe('CropZoomSectionComponent', () => {
  it('offers trained or training single-view models, fills in the suggested size and warns on coverage', async () => {
    const { fixture, session } = await setup([
      entry('det', 'COMPLETED'),
      entry('det2', 'TRAINING'),
      entry('ctx', 'COMPLETED', {}, 'heatmap_mhcrnn'),
      entry('failed', 'FAILED'),
    ]);
    const options = [...fixture.nativeElement.querySelectorAll('option')]
      .map((o: HTMLOptionElement) => o.value)
      .filter((v) => ['det', 'det2', 'ctx', 'failed'].includes(v));
    expect(options).toEqual(['det', 'det2']);

    await choose(fixture, 'det');
    expect(session.suggestCropSize).toHaveBeenCalledWith({
      csvFile: '/data/CollectedData.csv',
      anchorKeypoints: [],
      cropSize: null,
    });
    expect(el(fixture, '[aria-label="Crop size in pixels"]').value).toBe('96');
    expect(el(fixture, '[role="alert"]').textContent).toContain('tail');
    expect(fixture.componentInstance.config()).toEqual({
      detector: 'det',
      crop_size: 96,
      crop_ratio: null,
      anchor_keypoints: [],
      detector_confidence_thresh: 0.5,
    });
    expect(fixture.componentInstance.invalidReason()).toBe('');
  });

  it('keeps a typed size and asks for its coverage', async () => {
    const { fixture, session } = await setup([entry('det', 'COMPLETED')]);
    await choose(fixture, 'det');
    const size = el(fixture, '[aria-label="Crop size in pixels"]');
    size.value = '64';
    size.dispatchEvent(new Event('input'));
    await new Promise((r) => setTimeout(r, 350));
    await fixture.whenStable();
    expect(session.suggestCropSize).toHaveBeenCalledWith(
      jasmine.objectContaining({ cropSize: 64 }),
    );
    expect(size.value).toBe('64');
    expect(fixture.componentInstance.config()?.crop_size).toBe(64);
  });

  it('locks the box to the one a pose model on the detector already uses', async () => {
    const { fixture } = await setup([entry('det', 'COMPLETED'), POSE]);
    await choose(fixture, 'det');
    expect(el(fixture, '[aria-label="Crop ratio"]').disabled).toBeTrue();
    expect(el(fixture, 'input[type="checkbox"]').disabled).toBeTrue();
    expect(fixture.componentInstance.config()).toEqual({
      ...POSE.cropzoom_config!,
    });
  });

  for (const status of ['FAILED', 'CANCELED']) {
    it(`leaves the box free when the pose model on the detector is ${status}`, async () => {
      const { fixture } = await setup([
        entry('det', 'COMPLETED'),
        entry('pose1', status, { cropzoom_config: POSE.cropzoom_config }),
      ]);
      await choose(fixture, 'det');
      expect(
        el(fixture, '[aria-label="Crop size in pixels"]').disabled,
      ).toBeFalse();
      expect(el(fixture, 'input[type="checkbox"]').disabled).toBeFalse();
      expect(el(fixture, '[role="status"]')).toBeNull();
    });
  }

  it('accepts one anchor keypoint for a fixed size, and needs two for a ratio', async () => {
    const { fixture } = await setup([entry('det', 'COMPLETED')]);
    await choose(fixture, 'det');
    const boxes = [
      ...fixture.nativeElement.querySelectorAll('input[type="checkbox"]'),
    ] as HTMLInputElement[];
    for (const box of boxes.slice(1)) box.click(); // keep only "nose"
    await fixture.whenStable();
    expect(fixture.componentInstance.config()?.anchor_keypoints).toEqual([
      'nose',
    ]);
    expect(fixture.componentInstance.invalidReason()).toBe('');

    const mode = el(fixture, '#cz-box-mode') as HTMLSelectElement;
    mode.value = 'ratio';
    mode.dispatchEvent(new Event('change'));
    await fixture.whenStable();
    expect(fixture.componentInstance.invalidReason()).not.toBe('');
  });
});
