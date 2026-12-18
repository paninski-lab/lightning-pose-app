import { ComponentFixture, TestBed } from '@angular/core/testing';

import { ProjectSettingsComponent } from './project-settings.component';
import { ProjectInfoService } from '../project-info.service';
import { PretrainedFamiliesResponse, SessionService } from '../session.service';

describe('ProjectSettingsComponent', () => {
  let component: ProjectSettingsComponent;
  let fixture: ComponentFixture<ProjectSettingsComponent>;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ProjectSettingsComponent],
    }).compileComponents();

    fixture = TestBed.createComponent(ProjectSettingsComponent);
    component = fixture.componentInstance;
    fixture.componentRef.setInput('setupMode', true);
    fixture.detectChanges();
  });

  it('disables save when exactly one camera view is entered', () => {
    const multiviewTab = [...fixture.nativeElement.querySelectorAll('a')].find(
      (el: HTMLElement) => el.textContent?.includes('Multiview'),
    );
    multiviewTab.click();

    const views = component['multiviewForm'].controls['views'];
    views.setValue('front');
    views.markAsDirty();
    fixture.detectChanges();

    const save = fixture.nativeElement.querySelector(
      '[data-testid="create-project-save"]',
    ) as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    expect(fixture.nativeElement.textContent).toContain(
      'at least two camera views',
    );

    views.setValue('front\nside');
    fixture.detectChanges();
    expect(save.disabled).toBe(false);
    expect(fixture.nativeElement.textContent).not.toContain(
      'at least two camera views',
    );
  });
});

describe('ProjectSettingsComponent view and keypoint name checks', () => {
  function open(setupMode: boolean) {
    const projectInfoService = {
      globalContext: () => ({ homeDir: '/home' }),
      projectInfo: {
        data_dir: '/data',
        model_dir: '/data/models',
        views: ['front', 'side'],
        keypoint_names: ['nose'],
        skeleton: [],
      },
      projectContext: () => null,
      reloadProjectInfo: async () => ({ skeleton: [] }),
    };
    TestBed.configureTestingModule({
      imports: [ProjectSettingsComponent],
      providers: [
        { provide: ProjectInfoService, useValue: projectInfoService },
      ],
    });
    const fixture = TestBed.createComponent(ProjectSettingsComponent);
    fixture.componentRef.setInput('setupMode', setupMode);
    if (!setupMode) fixture.componentRef.setInput('projectKey', 'demo');
    fixture.detectChanges();
    return fixture;
  }

  function showTab(
    fixture: ComponentFixture<ProjectSettingsComponent>,
    name: string,
  ) {
    const tab = [...fixture.nativeElement.querySelectorAll('a')].find(
      (el: HTMLElement) => el.textContent?.includes(name),
    );
    tab.click();
    fixture.detectChanges();
  }

  function setViews(
    fixture: ComponentFixture<ProjectSettingsComponent>,
    text: string,
  ) {
    const views = fixture.componentInstance['multiviewForm'].controls['views'];
    views.setValue(text);
    views.markAsDirty();
    fixture.detectChanges();
  }

  const byTestId = (
    fixture: ComponentFixture<ProjectSettingsComponent>,
    id: string,
  ): HTMLElement | null =>
    fixture.nativeElement.querySelector(`[data-testid="${id}"]`);

  const UNDERSCORE =
    "View names can't contain _ (cam_top), because video and folder names " +
    'are split at the last _. Use - instead (for example cam-top).';

  it('refuses a new project with cam_top and says why', () => {
    const fixture = open(true);
    showTab(fixture, 'Multiview');
    setViews(fixture, 'cam_top\ncam-side');
    const message = byTestId(fixture, 'view-underscore-message')!;
    expect(message.textContent!.trim()).toBe(UNDERSCORE);
    expect(message.classList).toContain('text-error');
    const save = byTestId(fixture, 'create-project-save') as HTMLButtonElement;
    expect(save.disabled).toBeTrue();

    setViews(fixture, 'cam-top\ncam-side');
    expect(byTestId(fixture, 'view-underscore-message')).toBeNull();
    expect(save.disabled).toBeFalse();
  });

  it('warns about cam_top on an existing project but still allows Save', () => {
    const fixture = open(false);
    showTab(fixture, 'Multiview');
    setViews(fixture, 'cam_top\nside');
    const message = byTestId(fixture, 'view-underscore-message')!;
    expect(message.textContent!.trim()).toBe(UNDERSCORE);
    expect(message.classList).toContain('text-warning');
    const save = [...fixture.nativeElement.querySelectorAll('button')].find(
      (b: HTMLButtonElement) => b.textContent?.trim() === 'Save',
    ) as HTMLButtonElement;
    expect(save.disabled).toBeFalse();
  });

  it('warns about view names that differ only in letter case', () => {
    const fixture = open(true);
    showTab(fixture, 'Multiview');
    setViews(fixture, 'Top\ntop');
    expect(byTestId(fixture, 'view-case-message')!.textContent!.trim()).toBe(
      'View names Top and top differ only in letter case. ' +
        'They name the same file on macOS and Windows.',
    );
  });

  it('warns about keypoint names that differ only in letter case', () => {
    const fixture = open(true);
    showTab(fixture, 'Keypoints');
    const keypoints =
      fixture.componentInstance['keypointsForm'].controls['keypointNames'];
    keypoints.setValue('Nose\nnose\ntail');
    fixture.detectChanges();
    expect(
      byTestId(fixture, 'keypoint-case-message')!.textContent!.trim(),
    ).toBe('Keypoint names Nose and nose differ only in letter case.');
  });
});

describe('ProjectSettingsComponent inference-only project', () => {
  const MM_KEYPOINTS = ['eye_back_left', 'nose_tip', 'd4_tip_right'];

  function familiesResponse(
    licenseAccepted = false,
    baseOffered = true,
  ): PretrainedFamiliesResponse {
    const size = (name: string, label: string, isDefault: boolean) => ({
      name,
      label,
      note: '',
      size_mb: 1,
      is_default: isDefault,
      offered: true,
      downloaded: false,
      downloading: false,
      in_project: false,
      error: null,
    });
    return {
      available: true,
      error: null,
      families: [
        {
          id: 'mightymouse',
          title: 'Mighty Mouse',
          summary: '',
          license_id: 'cc-by-nc-4.0',
          license_name: 'CC BY-NC 4.0',
          license_url: 'https://creativecommons.org/licenses/by-nc/4.0/',
          license_accepted: licenseAccepted,
          keypoint_names: MM_KEYPOINTS,
          single_view: true,
          sizes: [
            {
              ...size('mightymouse-v14-base', 'Base', true),
              offered: baseOffered,
            },
            size('mightymouse-v14-small', 'Small', false),
          ],
        },
      ],
    };
  }

  async function openCreate(licenseAccepted = false, baseOffered = true) {
    const projectInfoService = {
      globalContext: () => ({ homeDir: '/home' }),
      projectInfo: null,
      projectContext: () => null,
      createNewProject: jasmine
        .createSpy('createNewProject')
        .and.resolveTo(undefined),
    };
    const sessionService = {
      listPretrainedFamilies: jasmine
        .createSpy('listPretrainedFamilies')
        .and.resolveTo(familiesResponse(licenseAccepted, baseOffered)),
    };
    TestBed.configureTestingModule({
      imports: [ProjectSettingsComponent],
      providers: [
        { provide: ProjectInfoService, useValue: projectInfoService },
        { provide: SessionService, useValue: sessionService },
      ],
    });
    const fixture = TestBed.createComponent(ProjectSettingsComponent);
    fixture.componentRef.setInput('setupMode', true);
    fixture.componentRef.setInput('pretrainedMode', true);
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    return { fixture, projectInfoService };
  }

  const q = (
    fixture: ComponentFixture<ProjectSettingsComponent>,
    selector: string,
  ): HTMLElement | null => fixture.nativeElement.querySelector(selector);

  const next = (fixture: ComponentFixture<ProjectSettingsComponent>) =>
    q(fixture, '[data-testid="create-project-next"]') as HTMLButtonElement;

  function showTab(
    fixture: ComponentFixture<ProjectSettingsComponent>,
    name: string,
  ) {
    const tab = [...fixture.nativeElement.querySelectorAll('a')].find(
      (el: HTMLElement) => el.textContent?.includes(name),
    );
    tab.click();
    fixture.detectChanges();
  }

  it('opens on the pre-trained model tab with base chosen and Next waiting for the licence', async () => {
    const { fixture } = await openCreate();
    expect(q(fixture, '[data-testid="pretrained-tab"]')).not.toBeNull();
    const base = q(
      fixture,
      'input[aria-label="Mighty Mouse Base"]',
    ) as HTMLInputElement;
    expect(base.checked).toBeTrue();
    expect(next(fixture).disabled).toBeTrue();

    (
      q(fixture, '[data-testid="pretrained-license"]') as HTMLInputElement
    ).click();
    fixture.detectChanges();
    expect(next(fixture).disabled).toBeFalse();
  });

  it('chooses Small and says why Base is greyed out when Lightning Pose publishes only Small', async () => {
    const { fixture } = await openCreate(true, false);
    const base = q(
      fixture,
      'input[aria-label="Mighty Mouse Base"]',
    ) as HTMLInputElement;
    const small = q(
      fixture,
      'input[aria-label="Mighty Mouse Small"]',
    ) as HTMLInputElement;
    expect(base.disabled).toBeTrue();
    expect(small.checked).toBeTrue();
    expect(next(fixture).disabled).toBeFalse();
    const why = base.closest('label')?.querySelector('[role="status"]');
    expect(why?.textContent).toContain('Update Lightning Pose');
  });

  it('needs no licence tick when it was accepted on this computer', async () => {
    const { fixture } = await openCreate(true);
    expect(q(fixture, '[data-testid="pretrained-license"]')).toBeNull();
    expect(next(fixture).disabled).toBeFalse();
  });

  it("fills in the model's keypoints and locks them and the views", async () => {
    const { fixture } = await openCreate();
    showTab(fixture, 'Keypoints');
    const keypoints = q(
      fixture,
      '[data-testid="create-project-keypoints"]',
    ) as HTMLTextAreaElement;
    expect(keypoints.value.split('\n')).toEqual(MM_KEYPOINTS);
    expect(keypoints.disabled).toBeTrue();
    expect(q(fixture, '[data-testid="keypoints-locked"]')).not.toBeNull();

    showTab(fixture, 'Multiview');
    // Single view: nothing to enter.
    expect(q(fixture, 'textarea')).toBeNull();
    expect(q(fixture, '[data-testid="views-locked"]')).not.toBeNull();
  });

  it('creates the project with the chosen size, its keypoints, one view and the licence', async () => {
    const { fixture, projectInfoService } = await openCreate();
    (
      q(fixture, 'input[aria-label="Mighty Mouse Small"]') as HTMLInputElement
    ).click();
    (
      q(fixture, '[data-testid="pretrained-license"]') as HTMLInputElement
    ).click();
    fixture.detectChanges();
    showTab(fixture, 'Local setup');
    const name = q(
      fixture,
      '[data-testid="create-project-name"]',
    ) as HTMLInputElement;
    name.value = 'mm';
    name.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    showTab(fixture, 'Multiview');
    const save = q(
      fixture,
      '[data-testid="create-project-save"]',
    ) as HTMLButtonElement;
    expect(save.disabled).toBeFalse();
    save.click();
    await fixture.whenStable();

    expect(projectInfoService.createNewProject).toHaveBeenCalledTimes(1);
    const payload =
      projectInfoService.createNewProject.calls.mostRecent().args[0];
    expect(payload.projectKey).toBe('mm');
    expect(payload.pretrainedModel).toBe('mightymouse-v14-small');
    expect(payload.acceptLicense).toBeTrue();
    expect(payload.projectInfo.keypoint_names).toEqual(MM_KEYPOINTS);
    expect(payload.projectInfo.views).toEqual([]);
  });

  it("keeps an existing inference-only project's keypoints and views locked in Settings", () => {
    const projectInfoService = {
      globalContext: () => ({ homeDir: '/home' }),
      projectInfo: {
        data_dir: '/data',
        model_dir: '/data/models',
        views: [],
        keypoint_names: MM_KEYPOINTS,
        skeleton: [],
        pretrained: 'mightymouse',
      },
      projectContext: () => null,
      reloadProjectInfo: async () => ({ skeleton: [] }),
    };
    TestBed.configureTestingModule({
      imports: [ProjectSettingsComponent],
      providers: [
        { provide: ProjectInfoService, useValue: projectInfoService },
      ],
    });
    const fixture = TestBed.createComponent(ProjectSettingsComponent);
    fixture.componentRef.setInput('projectKey', 'mm');
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).not.toContain(
      'Pre-trained model',
    );
    showTab(fixture, 'Keypoints');
    const keypoints = q(
      fixture,
      '[data-testid="create-project-keypoints"]',
    ) as HTMLTextAreaElement;
    expect(keypoints.disabled).toBeTrue();
    expect(keypoints.value.split('\n')).toEqual(MM_KEYPOINTS);
  });
});
