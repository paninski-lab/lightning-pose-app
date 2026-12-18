import {
  ChangeDetectionStrategy,
  ChangeDetectorRef,
  Component,
  computed,
  DestroyRef,
  effect,
  inject,
  input,
  OnInit,
  output,
  signal,
} from '@angular/core';
import { ProjectInfoService } from '../project-info.service';
import {
  AbstractControl,
  FormBuilder,
  FormGroup,
  ReactiveFormsModule,
  Validators,
} from '@angular/forms';
import { ProjectInfo } from '../project-info';
import { JsonPipe, NgTemplateOutlet } from '@angular/common';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { PathEditableComponent } from '../components/path-editable/path-editable.component';
import { ModelDirInputComponent } from '../components/model-dir-input/model-dir-input.component';
import { ProjectSkeletonComponent } from './project-skeleton/project-skeleton.component';
import { skeletonProblems } from '../components/skeleton-overlay/skeleton-validity';
import { caseOnlyDuplicates, describeCaseDuplicates } from './name-checks';
import {
  viewsWithUnderscore,
  viewUnderscoreMessage,
} from '../utils/session-view';
import { PretrainedFamily, SessionService } from '../session.service';

@Component({
  selector: 'app-project-settings',
  standalone: true,
  imports: [
    ReactiveFormsModule,
    JsonPipe,
    NgTemplateOutlet,
    PathEditableComponent,
    ModelDirInputComponent,
    ProjectSkeletonComponent,
  ],
  templateUrl: './project-settings.component.html',
  styleUrl: './project-settings.component.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ProjectSettingsComponent implements OnInit {
  closeButtonClick = output<null>();
  doneCreation = output<string>();
  // Update inputs to be signals
  setupMode = input(false);
  /** With setupMode: create an inference-only project of a pre-trained model. */
  pretrainedMode = input(false);
  // required for setupMode=false
  projectKey = input<string | null>(null);

  protected selectedTab = signal<string>('directories');
  protected projectInfoForm: FormGroup;
  protected viewsInitialRows = signal(4);
  protected keypointInitialRows = signal(4);
  private projectInfoService = inject(ProjectInfoService);
  private fb = inject(FormBuilder);
  private cdr = inject(ChangeDetectorRef); // Keep cdr for markAllAsTouched
  private destroyRef = inject(DestroyRef);
  private sessionService = inject(SessionService);

  // Protected instance fields for nested form groups
  protected directoriesForm!: FormGroup;
  protected keypointsForm!: FormGroup;
  protected multiviewForm!: FormGroup;

  /**
   * An inference-only project (created here, or being edited): its keypoints and views come
   * from the pre-trained model and are locked.
   */
  protected inferenceOnly = signal(false);
  protected readonly tabs = computed(() => {
    const locked = this.inferenceOnly();
    const tabs = [
      { key: 'directories', icon: 'folder', text: 'Local setup' },
      { key: 'keypoints', icon: locked ? 'lock' : 'adjust', text: 'Keypoints' },
      { key: 'skeleton', icon: 'timeline', text: 'Skeleton' },
      {
        key: 'multiview',
        icon: locked ? 'lock' : 'camera_alt',
        text: 'Multiview',
      },
    ];
    if (this.setupMode() && this.pretrainedMode()) {
      tabs.unshift({
        key: 'pretrained',
        icon: 'pets',
        text: 'Pre-trained model',
      });
    }
    return tabs;
  });

  // Pre-trained model tab (create, inference only).
  protected pretrainedLoading = signal(false);
  protected pretrainedAvailable = signal(true);
  protected pretrainedError = signal<string | null>(null);
  protected families = signal<PretrainedFamily[]>([]);
  protected selectedFamilyId = signal<string | null>(null);
  protected selectedSizeName = signal<string | null>(null);
  protected licenseChecked = signal(false);
  protected selectedFamily = computed(
    () => this.families().find((f) => f.id === this.selectedFamilyId()) ?? null,
  );
  protected selectedSize = computed(
    () =>
      this.selectedFamily()?.sizes.find(
        (s) => s.name === this.selectedSizeName(),
      ) ?? null,
  );
  /** The model can be added: LP publishes it and its licence is confirmed. */
  protected isPretrainedTabValid = computed(
    () =>
      this.pretrainedAvailable() &&
      !!this.selectedSize()?.offered &&
      (this.licenseChecked() || !!this.selectedFamily()?.license_accepted),
  );
  protected parsedKeypointNames = signal<string[]>([]);
  protected parsedViewNames = signal<string[]>([]);
  /** View names with `_`: an error when creating a project, a warning when editing one. */
  protected viewUnderscoreMessage = computed(() => {
    const names = viewsWithUnderscore(this.parsedViewNames());
    return names.length ? viewUnderscoreMessage(names) : '';
  });
  protected viewCaseMessage = computed(() => {
    const groups = caseOnlyDuplicates(this.parsedViewNames());
    return groups.length
      ? `View names ${describeCaseDuplicates(groups)} differ only in letter case. ` +
          'They name the same file on macOS and Windows.'
      : '';
  });
  protected keypointCaseMessage = computed(() => {
    const groups = caseOnlyDuplicates(this.parsedKeypointNames());
    return groups.length
      ? `Keypoint names ${describeCaseDuplicates(groups)} differ only in letter case.`
      : '';
  });
  protected skeletonValue = signal<unknown>([]);
  protected skeletonDirty = signal(false);
  protected skeletonIssues = computed(() =>
    skeletonProblems(this.skeletonValue(), this.parsedKeypointNames()),
  );

  constructor() {
    this.projectInfoForm = this.fb.group({
      directories: this.fb.group({
        // projectKey only required in setupMode, validators set in ngOnInit
        projectKey: [''],
        dataDir: ['', Validators.required], // dataDir is typically always required
        modelDirInfo: [
          {
            modelDir: '',
            useDefaultModelDir: true,
          },
        ],
      }),
      keypoints: this.fb.group({
        keypointNames: [''],
      }),
      multiview: this.fb.group({
        views: [
          '',
          [
            (control: AbstractControl) => this.rejectSingleCameraView(control),
            (control: AbstractControl) =>
              this.rejectUnderscoreOnCreate(control),
          ],
        ],
      }),
    });

    // Assign nested form groups to protected instance fields
    this.directoriesForm = this.projectInfoForm.get('directories') as FormGroup;
    this.keypointsForm = this.projectInfoForm.get('keypoints') as FormGroup;
    this.multiviewForm = this.projectInfoForm.get('multiview') as FormGroup;

    // Sync dataDir control with dataDirPath signal
    this.directoriesForm.get('dataDir')?.valueChanges.subscribe((val) => {
      if (this.dataDirPath() !== val) {
        this.dataDirPath.set(val);
      }
    });
    this.keypointsForm.get('keypointNames')?.valueChanges.subscribe((val) => {
      this.parsedKeypointNames.set(this.parseTextAsList(val ?? ''));
    });
    this.multiviewForm.get('views')?.valueChanges.subscribe((val) => {
      this.parsedViewNames.set(this.parseTextAsList(val ?? ''));
    });

    effect(() => {
      const val = this.dataDirPath();
      const control = this.directoriesForm.get('dataDir');
      if (control && control.value !== val) {
        control.setValue(val, { emitEvent: true });
        control.markAsDirty();
      }
    });
  }

  ngOnInit() {
    if (this.setupMode() && this.pretrainedMode()) {
      this.inferenceOnly.set(true);
      this.selectedTab.set('pretrained');
      this.lockFamilyFields();
      void this.loadFamilies();
    } else if (
      !this.setupMode() &&
      this.projectInfoService.projectInfo?.pretrained
    ) {
      this.inferenceOnly.set(true);
      this.lockFamilyFields();
    }
    // Conditionally apply Validators.required to projectKey if in setup mode
    const projectKeyControl = this.directoriesForm.get('projectKey');
    const defaultDataDir =
      this.projectInfoService.globalContext()?.homeDir + '/LPProjects';
    if (this.setupMode()) {
      const dataDirControl = this.directoriesForm.get('dataDir');
      dataDirControl?.setValue(defaultDataDir);

      projectKeyControl?.setValidators(Validators.required);
    } else {
      projectKeyControl?.clearValidators();
    }
    projectKeyControl?.updateValueAndValidity();

    if (this.setupMode()) {
      projectKeyControl?.valueChanges
        .pipe(takeUntilDestroyed(this.destroyRef))
        .subscribe((projectKey) => {
          const dataDirControl = this.directoriesForm.get('dataDir');
          if (!dataDirControl?.dirty) {
            const sanitizedKey = projectKey.replace(/ /g, '_');
            dataDirControl?.setValue(`${defaultDataDir}/${sanitizedKey}`, {
              emitEvent: true,
            });
          }
        });
    }

    // Init the form with existing project settings from server.
    if (!this.setupMode()) {
      if (!this.projectKey()) {
        throw new Error('Attempt to edit a project without project key');
      }
      const projectInfo = this.projectInfoService.projectInfo;
      if (projectInfo) {
        const isDefault =
          !projectInfo.model_dir ||
          projectInfo.model_dir ===
            this.getDefaultModelDir(projectInfo.data_dir);

        this.projectInfoForm.patchValue({
          directories: {
            projectKey: this.projectKey(),
            dataDir: projectInfo.data_dir,
            modelDirInfo: {
              modelDir: projectInfo.model_dir ?? '',
              useDefaultModelDir: isDefault,
            },
          },
          multiview: {
            views: projectInfo.views.join('\n'),
          },
          keypoints: {
            keypointNames: projectInfo.keypoint_names.join('\n'),
          },
        });

        this.projectInfoForm.markAsPristine();

        this.viewsInitialRows.update((x) =>
          Math.max(x, projectInfo.views.length),
        );

        this.keypointInitialRows.update((x) =>
          Math.max(x, projectInfo.keypoint_names.length),
        );
        this.skeletonValue.set(projectInfo.skeleton ?? []);
        this.parsedKeypointNames.set(projectInfo.keypoint_names);
        this.savedKeypointNames.set(projectInfo.keypoint_names);
        const key = this.projectKey();
        if (key) void this.refreshSkeletonFromServer(key);
      }
    }
  }

  /** Keypoints and views of an inference-only project are its family's: read only here. */
  private lockFamilyFields() {
    this.keypointsForm.controls['keypointNames'].disable({ emitEvent: false });
    this.multiviewForm.controls['views'].disable({ emitEvent: false });
  }

  private async loadFamilies() {
    this.pretrainedLoading.set(true);
    try {
      const resp = await this.sessionService.listPretrainedFamilies();
      this.families.set(resp.families);
      this.pretrainedAvailable.set(resp.available);
      this.pretrainedError.set(resp.error);
      const first = resp.families[0];
      if (first) this.selectFamily(first.id);
    } finally {
      this.pretrainedLoading.set(false);
    }
  }

  protected selectFamily(familyId: string) {
    const family = this.families().find((f) => f.id === familyId);
    if (!family) return;
    this.selectedFamilyId.set(family.id);
    // The default size if LP publishes it, else the first it does publish.
    const size =
      family.sizes.find((s) => s.is_default && s.offered) ??
      family.sizes.find((s) => s.offered) ??
      family.sizes.find((s) => s.is_default) ??
      family.sizes[0];
    this.selectedSizeName.set(size?.name ?? null);
    this.licenseChecked.set(family.license_accepted);
    this.keypointsForm.controls['keypointNames'].setValue(
      family.keypoint_names.join('\n'),
    );
    this.keypointInitialRows.set(Math.min(family.keypoint_names.length, 12));
    this.multiviewForm.controls['views'].setValue('');
  }

  /** The session cache can predate project.yaml. Load the skeleton from disk when Settings opens. */
  private async refreshSkeletonFromServer(projectKey: string) {
    try {
      const fresh = await this.projectInfoService.reloadProjectInfo(projectKey);
      if (this.skeletonDirty()) return;
      this.skeletonValue.set(fresh.skeleton ?? []);
    } catch (err) {
      console.error('Failed to load skeleton from project.yaml', err);
    }
  }

  protected onSkeletonChange(value: unknown) {
    this.skeletonValue.set(value);
    this.skeletonDirty.set(true);
  }

  protected async handleSaveClick() {
    if (!this.isMultiviewFormValid()) return;
    this.saveSuccessMessage.set('');
    if (this.saveSuccessMessageClearTimerId) {
      clearInterval(this.saveSuccessMessageClearTimerId);
      this.saveSuccessMessageClearTimerId = 0;
    }

    const modelDirInfo = this.directoriesForm.get('modelDirInfo')?.value;
    const useDefaultModelDir = modelDirInfo?.useDefaultModelDir;
    const key = this.directoriesForm.get('projectKey')?.value;

    if (!key) {
      throw new Error('Project key is missing!');
    }

    if (this.setupMode()) {
      // Creation mode
      // Extract values from form groups and create a new project with them.
      const dataDir: string = this.directoriesForm.get('dataDir')?.value ?? '';
      const modelDir: string | null = useDefaultModelDir
        ? null
        : (modelDirInfo?.modelDir ?? null);

      const created: Partial<ProjectInfo> = {
        views: this.parseTextAsList(
          this.multiviewForm.get('views')?.value ?? '',
        ),
        keypoint_names: this.parseTextAsList(
          this.keypointsForm.get('keypointNames')?.value ?? '',
        ),
      };
      const skeleton = this.skeletonValue();
      if (Array.isArray(skeleton) && skeleton.length > 0) {
        created.skeleton = skeleton;
      }
      const size = this.pretrainedMode() ? this.selectedSize() : null;
      if (this.pretrainedMode()) {
        if (!size || !this.isPretrainedTabValid()) return;
        created.views = [];
        created.keypoint_names = this.selectedFamily()!.keypoint_names;
      }
      await this.projectInfoService.createNewProject({
        projectKey: key,
        data_dir: dataDir,
        model_dir: modelDir ?? undefined,
        projectInfo: created,
        pretrainedModel: size?.name,
        acceptLicense: size ? this.licenseChecked() : undefined,
      });
    } else {
      // Edit mode
      const projectInfo = {} as Partial<ProjectInfo>;

      // Check for changes in the 'directories' form group
      if (this.directoriesForm.get('dataDir')?.dirty) {
        projectInfo.data_dir = this.directoriesForm.get('dataDir')?.value ?? '';
      }

      if (this.directoriesForm.get('modelDirInfo')?.dirty) {
        if (!useDefaultModelDir) {
          projectInfo.model_dir = modelDirInfo?.modelDir ?? '';
        } else {
          const d: string = this.directoriesForm.get('dataDir')?.value ?? '';
          projectInfo.model_dir = this.getDefaultModelDir(d);
        }
      }

      // Check for changes in the 'multiview' form group
      if (this.multiviewForm.get('views')?.dirty) {
        projectInfo.views = this.parseTextAsList(
          this.multiviewForm.get('views')?.value ?? '',
        );
      }

      // Check for changes in the 'keypoints' form group
      if (this.keypointsForm.get('keypointNames')?.dirty) {
        projectInfo.keypoint_names = this.parseTextAsList(
          this.keypointsForm.get('keypointNames')?.value ?? '',
        );
      }

      if (this.skeletonDirty()) {
        projectInfo.skeleton = this.skeletonValue();
      }

      await this.projectInfoService.updateProjectConfig({
        projectKey: key,
        projectInfo,
      });
      this.savedKeypointNames.set(this.parsedKeypointNames());
      this.skeletonDirty.set(false);
      const fresh = this.projectInfoService.projectContext()?.projectInfo;
      if (fresh) {
        this.skeletonValue.set(fresh.skeleton ?? []);
      }
    }
    this.saveSuccessMessage.set('Saved.');
    // Emit 'done' output when saving is complete
    setTimeout(() => {
      this.saveSuccessMessage.set('');
      this.saveSuccessMessageClearTimerId = 0;
      this.doneCreation.emit(key);
    }, 1500); // Short delay for user to see save message
  }

  protected parseTextAsList(text: string): string[] {
    return text
      .replace(/[^\w-]/g, ' ')
      .split(/\s+/)
      .filter(Boolean);
  }

  /** Exactly one camera name is not a multiview project and not a single-view project. */
  private rejectSingleCameraView(
    control: AbstractControl,
  ): { singleView: true } | null {
    const names = this.parseTextAsList(String(control.value ?? ''));
    return names.length === 1 ? { singleView: true } : null;
  }

  /**
   * A new project can't have `_` in a view name. An existing one can still be
   * saved, so a user isn't locked out of their project; the form warns instead.
   */
  private rejectUnderscoreOnCreate(
    control: AbstractControl,
  ): { underscoreView: true } | null {
    if (!this.setupMode()) return null;
    const names = this.parseTextAsList(String(control.value ?? ''));
    return viewsWithUnderscore(names).length ? { underscoreView: true } : null;
  }

  protected savedKeypointNames = signal<string[]>([]);
  /** Edit mode: the textarea no longer matches the keypoints stored in project.yaml. */
  protected keypointNamesDiffer = computed(() => {
    if (this.setupMode()) return false;
    const saved = this.savedKeypointNames();
    const current = this.parsedKeypointNames();
    return (
      saved.length !== current.length ||
      saved.some((name, index) => name !== current[index])
    );
  });

  protected getDefaultModelDir(dataDir: string): string {
    return dataDir ? `${dataDir.replace(/\/$/, '')}/models` : '';
  }

  protected dataDirPath = signal(
    this.projectInfoService.globalContext()?.homeDir ?? '/',
  );

  protected readonly cameraViewPlaceholder = `view1
    view2
    ...`;
  protected saveSuccessMessage = signal<string>('');
  private saveSuccessMessageClearTimerId = 0;

  protected handleTabClick(tabKey: string) {
    this.selectedTab.set(tabKey);
  }
  protected selectedTabIndex = computed(() =>
    this.tabs().findIndex((t) => t.key === this.selectedTab()),
  );
  protected handleBackClick() {
    const currentIndex = this.selectedTabIndex();
    if (currentIndex > 0) {
      this.selectedTab.set(this.tabs()[currentIndex - 1].key);
    }
  }
  protected handleNextClick() {
    const currentTabKey = this.tabs()[this.selectedTabIndex()].key;
    let currentFormGroup: FormGroup | undefined;

    switch (currentTabKey) {
      case 'pretrained':
        if (!this.isPretrainedTabValid()) return;
        this.selectedTab.set(this.tabs()[this.selectedTabIndex() + 1]!.key);
        return;
      case 'directories':
        currentFormGroup = this.directoriesForm;
        break;
      case 'keypoints':
        currentFormGroup = this.keypointsForm;
        break;
      case 'skeleton':
        if (this.skeletonIssues().length > 0) return;
        this.selectedTab.set(this.tabs()[this.selectedTabIndex() + 1]!.key);
        return;
      case 'multiview':
        currentFormGroup = this.multiviewForm;
        break;
      default:
        console.warn(`Unknown tab key: ${currentTabKey}`);
        return;
    }

    if (currentFormGroup && !currentFormGroup.invalid) {
      if (this.selectedTabIndex() === this.tabs().length - 1)
        throw new Error('Should not display next button on last tab');
      this.selectedTab.set(this.tabs()[this.selectedTabIndex() + 1]!.key);
    } else {
      // If not valid, mark controls in the current tab's form group as touched
      // to display validation errors.
      currentFormGroup?.markAllAsTouched();
      this.cdr.detectChanges(); // Force change detection to show errors immediately
    }
  }

  // Helper methods to check validity of each step's form group
  protected isDirectoriesFormValid(): boolean {
    return this.directoriesForm.valid;
  }

  // `!invalid`, not `valid`: a group whose controls are all disabled (an inference-only
  // project's locked keypoints and views) is DISABLED, which is neither.
  protected isKeypointsFormValid(): boolean {
    return !this.keypointsForm.invalid;
  }

  protected isMultiviewFormValid(): boolean {
    return !this.multiviewForm.invalid;
  }
}
