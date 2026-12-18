import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { ProjectInfoService } from '../project-info.service';
import { PretrainedModelsPanelComponent } from './pretrained-models-panel/pretrained-models-panel.component';
import CreateModelDialogComponent from '../create-model-dialog/create-model-dialog.component';
import { CreateEksModelDialogComponent } from '../create-eks-model-dialog/create-eks-model-dialog.component';

import { ModelsListComponent } from '../models-list/models-list.component';
import { ModelListResponseEntry } from '../modelconf';
import { ModelDetailComponent } from './model-detail/model-detail.component';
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
    RunModelInferenceDialogComponent,
    SplitComponent,
    SplitAreaComponent,
    DropdownComponent,
    DropdownTriggerComponent,
    DropdownContentComponent,
    DropdownTriggerDirective,
    PretrainedModelsPanelComponent,
  ],
  templateUrl: './models-page.component.html',
  styleUrl: './models-page.component.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ModelsPageComponent {
  private projectInfo = inject(ProjectInfoService);
  protected projectKey = computed(
    () => this.projectInfo.projectContext()?.key ?? null,
  );
  /** An inference-only project: its pre-trained models only, no New model. */
  protected inferenceOnly = computed(
    () => !!this.projectInfo.projectContext()?.projectInfo?.pretrained,
  );
  protected isCreateModelDialogOpen = signal(false);
  protected isCreateEksModelDialogOpen = signal(false);
  protected isRunModelInferenceDialogOpen = signal(false);

  private modelsListComponent = viewChild(ModelsListComponent);
  private modelsDetailComponent = viewChild(ModelDetailComponent);
  protected selectedModel = signal<ModelListResponseEntry | null>(null);
  protected selectedModelsForAction = signal<ModelListResponseEntry[]>([]);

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

  async handlePretrainedAdded(modelRelativePath: string) {
    await this.modelsListComponent()?.reloadModels();
    const added = this.modelsListComponent()
      ?.models()
      .models.find((m) => m.model_relative_path === modelRelativePath);
    if (added) this.selectedModel.set(added);
  }

  openRunModelInferenceDialog() {
    this.isRunModelInferenceDialogOpen.set(true);
  }

  handleRunModelInferenceDialogDone() {
    this.isRunModelInferenceDialogOpen.set(false);
  }
}
