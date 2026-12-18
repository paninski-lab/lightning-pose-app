import {
  ChangeDetectionStrategy,
  Component,
  computed,
  DestroyRef,
  inject,
  input,
  linkedSignal,
  output,
  signal,
} from '@angular/core';
import { ModelListResponseEntry } from '../../modelconf';
import {
  PretrainedCatalog,
  PretrainedModel,
  SessionService,
} from '../../session.service';
import {
  AlertDialogComponent,
  AlertFooterComponent,
  AlertHeaderComponent,
} from '../../components/alert-dialog/alert-dialog.component';

/** While a download runs, the catalog is asked again this often. */
const POLL_MS = 2000;

/**
 * New model → Mighty Mouse on the Models page: the ready-made mouse model LP publishes.
 * Pick a size, confirm the non-commercial licence once per computer, and the model is
 * added to the project (`models/<name>/pretrained.yaml`) and downloaded with LP.
 *
 * The download runs on the server: closing the dialog does not stop it. The model is in
 * the project (and the list) as soon as it is added; opening the dialog again shows the
 * download's progress.
 */
@Component({
  selector: 'app-mighty-mouse-dialog',
  imports: [AlertDialogComponent, AlertHeaderComponent, AlertFooterComponent],
  templateUrl: './mighty-mouse-dialog.component.html',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class MightyMouseDialogComponent {
  /** The project's models, to tell which ready-made ones it already has. */
  projectModels = input<Partial<ModelListResponseEntry>[]>([]);
  /** A model was added; its path in the models folder. */
  added = output<string>();
  /** Closed (✕ or Close). */
  done = output<void>();

  private sessionService = inject(SessionService);

  protected catalog = signal<PretrainedCatalog | null>(null);
  protected selectedName = linkedSignal<string | null>(
    () =>
      this.catalog()?.models.find((m) => m.is_default)?.name ??
      this.catalog()?.models[0]?.name ??
      null,
  );
  protected selected = computed<PretrainedModel | null>(
    () =>
      this.catalog()?.models.find((m) => m.name === this.selectedName()) ??
      null,
  );
  protected inProject = computed(() => {
    const name = this.selectedName();
    return this.projectModels().some(
      (m) => m.model_kind === 'pretrained' && m.pretrained_name === name,
    );
  });
  protected licenseDialogOpen = signal(false);
  protected busy = signal(false);
  protected actionError = signal<string | null>(null);

  private pollTimer: ReturnType<typeof setTimeout> | null = null;
  /** Closed: an answer that arrives later must not start polling again. */
  private destroyed = false;

  constructor() {
    inject(DestroyRef).onDestroy(() => {
      this.destroyed = true;
      this.stopPolling();
    });
    void this.refresh();
  }

  private async refresh() {
    this.stopPolling();
    try {
      const catalog = await this.sessionService.listPretrainedModels();
      if (this.destroyed) return;
      this.catalog.set(catalog);
      // Another refresh may have set a timer while this one waited: keep only one.
      this.stopPolling();
      if (catalog.models.some((m) => m.downloading)) {
        this.pollTimer = setTimeout(() => void this.refresh(), POLL_MS);
      }
    } catch {
      if (this.destroyed) return;
      this.actionError.set(
        'Could not ask Lightning Pose about ready-made models.',
      );
    }
  }

  private stopPolling() {
    if (this.pollTimer != null) clearTimeout(this.pollTimer);
    this.pollTimer = null;
  }

  /** "Add to project" / "Download (… MB) and add". */
  protected onAdd() {
    if (!this.catalog()?.license_accepted) {
      this.licenseDialogOpen.set(true);
      return;
    }
    void this.add(false);
  }

  protected onLicenseAccepted() {
    this.licenseDialogOpen.set(false);
    void this.add(true);
  }

  private async add(acceptLicense: boolean) {
    const model = this.selected();
    if (!model) return;
    this.busy.set(true);
    this.actionError.set(null);
    try {
      const path = await this.sessionService.addPretrainedModel(
        model.name,
        acceptLicense,
      );
      this.added.emit(path);
      if (!model.downloaded) {
        await this.sessionService.downloadPretrainedModel(model.name);
      }
    } catch (e) {
      this.actionError.set(errorText(e));
    } finally {
      this.busy.set(false);
    }
    await this.refresh();
  }

  /** Download only (the model is already in the project, e.g. a copied project). */
  protected async onDownload() {
    const model = this.selected();
    if (!model) return;
    if (!this.catalog()?.license_accepted) {
      this.licenseDialogOpen.set(true);
      return;
    }
    this.actionError.set(null);
    try {
      await this.sessionService.downloadPretrainedModel(model.name);
    } catch (e) {
      this.actionError.set(errorText(e));
    }
    await this.refresh();
  }
}

function errorText(e: unknown): string {
  const detail = (e as { error?: { detail?: unknown } })?.error?.detail;
  return typeof detail === 'string' && detail
    ? detail
    : 'Something went wrong.';
}
