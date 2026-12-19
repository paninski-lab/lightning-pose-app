import {
  ChangeDetectionStrategy,
  Component,
  computed,
  DestroyRef,
  inject,
  input,
  OnInit,
  output,
  signal,
} from '@angular/core';
import {
  PretrainedFamiliesResponse,
  PretrainedSize,
  SessionService,
} from '../../session.service';

/** How often the panel looks again while a download runs. */
const POLL_MS = 2000;

/**
 * Models page of an inference-only project: the sizes of its pre-trained family, which are
 * in the project, and Add (which downloads too). Training, EKS and New model are not offered.
 */
@Component({
  selector: 'app-pretrained-models-panel',
  templateUrl: './pretrained-models-panel.component.html',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class PretrainedModelsPanelComponent implements OnInit {
  projectKey = input.required<string>();
  /** A size was added: its folder under the model directory. */
  added = output<string>();

  private sessionService = inject(SessionService);
  private destroyRef = inject(DestroyRef);

  protected listing = signal<PretrainedFamiliesResponse | null>(null);
  protected family = computed(() => this.listing()?.families[0] ?? null);
  protected licenseChecked = signal(false);
  protected busy = signal<string | null>(null);
  protected actionError = signal<string | null>(null);
  /** The licence is confirmed here, or ticked just now. */
  protected licenseOk = computed(
    () => !!this.family()?.license_accepted || this.licenseChecked(),
  );
  /** In the project, but the licence was never confirmed on this computer (a copied project). */
  protected needsLicenseHere = computed(() => {
    const f = this.family();
    return !!f && !f.license_accepted && f.sizes.some((s) => s.in_project);
  });

  private pollTimer: ReturnType<typeof setTimeout> | null = null;
  private destroyed = false;

  constructor() {
    this.destroyRef.onDestroy(() => {
      this.destroyed = true;
      if (this.pollTimer) clearTimeout(this.pollTimer);
    });
  }

  ngOnInit() {
    void this.refresh();
  }

  async refresh() {
    const listing = await this.sessionService.listPretrainedFamilies(
      this.projectKey(),
    );
    if (this.destroyed) return;
    this.listing.set(listing);
    if (this.pollTimer) clearTimeout(this.pollTimer);
    this.pollTimer = null;
    if (listing.families.some((f) => f.sizes.some((s) => s.downloading))) {
      this.pollTimer = setTimeout(() => void this.refresh(), POLL_MS);
    }
  }

  protected async add(size: PretrainedSize) {
    await this.act(size.name, async () => {
      const path = await this.sessionService.addPretrainedModel(
        size.name,
        this.licenseChecked(),
      );
      this.added.emit(path);
    });
  }

  /** Confirm the licence for a size already in the project (it downloads if needed). */
  protected async confirmLicense(size: PretrainedSize) {
    await this.act(size.name, () =>
      this.sessionService
        .addPretrainedModel(size.name, true)
        .then(() => undefined),
    );
  }

  protected async download(size: PretrainedSize) {
    await this.act(size.name, () =>
      this.sessionService.downloadPretrainedModel(size.name),
    );
  }

  private async act(name: string, fn: () => Promise<void>) {
    this.busy.set(name);
    this.actionError.set(null);
    try {
      await fn();
    } catch (e) {
      this.actionError.set(errorText(e));
    } finally {
      this.busy.set(null);
    }
    await this.refresh();
  }
}

/** The server's own message (FastAPI's `detail`), else a plain fallback. */
function errorText(e: unknown): string {
  const detail = (e as { error?: { detail?: unknown } })?.error?.detail;
  return typeof detail === 'string' && detail
    ? detail
    : 'Something went wrong.';
}
