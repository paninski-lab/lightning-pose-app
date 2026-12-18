import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import CreateModelDialogComponent from '../create-model-dialog/create-model-dialog.component';
import { CreateEksModelDialogComponent } from '../create-eks-model-dialog/create-eks-model-dialog.component';

import { ModelsListComponent } from '../models-list/models-list.component';
import { ModelListResponseEntry } from '../modelconf';
import { ModelDetailComponent } from './model-detail/model-detail.component';
import { MightyMouseDialogComponent } from './mighty-mouse-dialog/mighty-mouse-dialog.component';
import { PretrainedCatalog, SessionService } from '../session.service';
import { RunModelInferenceDialogComponent } from '../run-model-inference-dialog/run-model-inference-dialog.component';
import { SplitAreaComponent, SplitComponent } from 'angular-split';
import {
  DropdownComponent,
  DropdownContentComponent,
  DropdownTriggerComponent,
  DropdownTriggerDirective,
} from '../components/dropdown/dropdown.component';

@Component({
  selector: 'app-models-page',
  imports: [
    CreateModelDialogComponent,
    CreateEksModelDialogComponent,
    ModelsListComponent,
    ModelDetailComponent,
    MightyMouseDialogComponent,
    RunModelInferenceDialogComponent,
    SplitComponent,
    SplitAreaComponent,
    DropdownComponent,
    DropdownTriggerComponent,
    DropdownContentComponent,
    DropdownTriggerDirective,
  ],
  templateUrl: './models-page.component.html',
  styleUrl: './models-page.component.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ModelsPageComponent {
  protected isCreateModelDialogOpen = signal(false);
  protected isCreateEksModelDialogOpen = signal(false);
  protected isRunModelInferenceDialogOpen = signal(false);
  protected isMightyMouseDialogOpen = signal(false);

  private modelsListComponent = viewChild(ModelsListComponent);
  private modelsDetailComponent = viewChild(ModelDetailComponent);
  protected selectedModel = signal<ModelListResponseEntry | null>(null);
  protected selectedModelsForAction = signal<ModelListResponseEntry[]>([]);

  private sessionService = inject(SessionService);
  /** Ready-made models LP offers; null until LP answers (or if it can't be asked). */
  private pretrainedCatalog = signal<PretrainedCatalog | null>(null);

  protected projectModels = computed(
    () => this.modelsListComponent()?.models().models ?? [],
  );

  /** The line under "Mighty Mouse" in the New model menu. */
  protected mightyMouseNote = computed(() => {
    const cat = this.pretrainedCatalog();
    if (cat && !cat.available) {
      return cat.error
        ? 'Lightning Pose could not be asked'
        : 'Needs Lightning Pose 2.5.0 or later';
    }
    if (cat && cat.models.length === 0)
      return 'Update Lightning Pose App to use it';
    if (cat?.models.some((m) => m.downloading)) return 'Downloading…';
    if (this.projectModels().some((m) => m.model_kind === 'pretrained')) {
      return 'In this project';
    }
    return 'Ready-made mouse model, no training';
  });

  constructor() {
    void this.refreshPretrainedCatalog();
  }

  /** On page load, on opening the New model menu, and when the dialog closes. */
  protected async refreshPretrainedCatalog() {
    try {
      this.pretrainedCatalog.set(
        await this.sessionService.listPretrainedModels(),
      );
    } catch {
      this.pretrainedCatalog.set(null);
    }
  }

  async handleCreateModelDialogDone(modelName: string | null) {
    this.isCreateModelDialogOpen.set(false);
    await this.modelsListComponent()?.reloadModels();
    if (modelName) {
      const newlyCreatedModel = this.modelsListComponent()!
        .models()
        .models.find((m) => m.model_relative_path === modelName);
      if (newlyCreatedModel) {
        this.selectedModel.set(newlyCreatedModel);
        this.modelsDetailComponent()?.activeTab.set('logs');
      }
    }
  }

  async handleCreateEksModelDialogDone(modelName: string | null) {
    this.isCreateEksModelDialogOpen.set(false);
    await this.modelsListComponent()?.reloadModels();
    if (modelName) {
      const newlyCreatedModel = this.modelsListComponent()!
        .models()
        .models.find((m) => m.model_relative_path === modelName);
      if (newlyCreatedModel) {
        this.selectedModel.set(newlyCreatedModel);
        this.modelsDetailComponent()?.activeTab.set('general');
      }
    }
  }

  /** A ready-made model was added: show it in the list, selected. */
  async handlePretrainedAdded(modelPath: string) {
    void this.refreshPretrainedCatalog();
    await this.modelsListComponent()?.reloadModels();
    const added = this.modelsListComponent()
      ?.models()
      .models.find((m) => m.model_relative_path === modelPath);
    if (added) this.selectedModel.set(added);
  }

  handleMightyMouseDialogDone() {
    this.isMightyMouseDialogOpen.set(false);
    void this.refreshPretrainedCatalog();
  }

  openRunModelInferenceDialog() {
    this.isRunModelInferenceDialogOpen.set(true);
  }

  handleRunModelInferenceDialogDone() {
    this.isRunModelInferenceDialogOpen.set(false);
  }
}
