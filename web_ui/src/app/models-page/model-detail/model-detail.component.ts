import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  input,
  OnChanges,
  OnDestroy,
  signal,
  SimpleChanges,
} from '@angular/core';
import { ModelListResponseEntry, mc_util } from '../../modelconf';
import { ProjectInfoService } from '../../project-info.service';
import { ToastService } from '../../toast.service';
import { HighlightDirective } from '../../highlight.directive';
import { ModelTypeLabelPipe, PathPipe, YamlPipe } from '../../utils/pipes';
import { PathDisplayComponent } from '../../components/path-display/path-display.component';
import { TerminalCommandComponent } from '../../components/terminal-command/terminal-command.component';

/** A log request still unanswered after this long is dropped and asked for again. */
const LOG_FETCH_TIMEOUT_MS = 30_000;

/**
 * The page's signal plus a timeout that frees a hung request, so the next poll
 * asks again. Browsers before Chrome 116 / Firefox 124 / Safari 17.4 lack
 * AbortSignal.any or AbortSignal.timeout; they get the page's signal alone.
 */
function logFetchSignal(pageSignal: AbortSignal): AbortSignal {
  if (
    typeof AbortSignal.any !== 'function' ||
    typeof AbortSignal.timeout !== 'function'
  ) {
    return pageSignal;
  }
  return AbortSignal.any([
    pageSignal,
    AbortSignal.timeout(LOG_FETCH_TIMEOUT_MS),
  ]);
}

@Component({
  selector: 'app-model-detail',
  imports: [
    HighlightDirective,
    YamlPipe,
    PathPipe,
    ModelTypeLabelPipe,
    PathDisplayComponent,
    TerminalCommandComponent,
  ],
  templateUrl: './model-detail.component.html',
  styleUrl: './model-detail.component.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ModelDetailComponent implements OnChanges, OnDestroy {
  selectedModel = input.required<ModelListResponseEntry | null>();
  activeTab = signal('config');
  tabs = computed(() => {
    const model = this.selectedModel();
    const isEks = model?.model_kind === 'eks';

    const tabs = [{ id: 'config', label: 'Config' }];
    // A pre-trained model was never trained here: no logs or training curves.
    if (model?.model_kind === 'pretrained') return tabs;

    if (!isEks) {
      tabs.push({ id: 'logs', label: 'Logs' });
    }

    tabs.push(
      { id: 'tensorboard', label: 'Tensorboard' },
      //{ id: 'predictions', label: 'Predictions' },
    );

    return tabs;
  });

  protected configLabel = computed(() => {
    const kind = this.selectedModel()?.model_kind;
    if (kind === 'eks') return 'ensemble.yaml';
    if (kind === 'pretrained') return 'pretrained.yaml';
    return 'config.yaml';
  });

  /** What the Config tab shows: config.yaml, ensemble.yaml or pretrained.yaml. */
  protected configContent = computed(() => {
    const model = this.selectedModel();
    if (!model) return null;
    if (model.model_kind === 'pretrained') {
      return { model: model.pretrained_name };
    }
    return model.config || model.ensemble_config;
  });

  protected mc_util = computed(() => {
    const model = this.selectedModel();
    return model ? new mc_util(model) : null;
  });

  logs = signal<
    { filename: string; logUrl: string; content: string; nextOffset: number }[]
  >([]);
  private projectInfoService = inject(ProjectInfoService);
  private currentController: AbortController | null = null;
  private toast = inject(ToastService);
  private pollInterval?: number;
  // Log files with a request still waiting for the server. A poll skips them,
  // so a slow answer is not asked for (and appended) twice.
  private logsInFlight = new Set<string>();

  ngOnChanges(changes: SimpleChanges) {
    // Return early if model_relative_path hasn't changed (stable identifier)
    if (
      changes['selectedModel'] &&
      !changes['selectedModel'].firstChange &&
      changes['selectedModel'].previousValue?.model_relative_path ===
        changes['selectedModel'].currentValue?.model_relative_path
    ) {
      return;
    }

    // Abort any async processes for the previous model
    this.cleanup();

    this.logs.set([]);

    if (!this.tabs().some((t) => t.id === this.activeTab())) {
      this.activeTab.set('config');
    }

    if (!this.selectedModel()) {
      return;
    }

    // EKS and pre-trained models have no training logs — skip log polling
    const kind = this.selectedModel()?.model_kind;
    if (kind === 'eks' || kind === 'pretrained') {
      return;
    }

    // Create new abort controller for this model
    this.currentController = new AbortController();

    const basePath = this.getLogBasePath();

    // Initialize logs metadata
    const initialLogs = [
      {
        filename: 'train_stdout.log',
        logUrl: `${basePath}/train_stdout.log`,
        content: '',
        nextOffset: 0,
      },
      {
        filename: 'train_stderr.log',
        logUrl: `${basePath}/train_stderr.log`,
        content: '',
        nextOffset: 0,
      },
    ];

    this.logs.set(initialLogs);

    // Start polling
    this.logPollIter({ initial: true });
    this.pollInterval = setInterval(
      () => this.logPollIter(),
      1500,
    ) as unknown as number;
  }

  ngOnDestroy() {
    this.cleanup();
  }

  private cleanup() {
    if (this.currentController) {
      this.currentController.abort();
      this.currentController = null;
    }
    if (this.pollInterval) {
      clearInterval(this.pollInterval);
      this.pollInterval = undefined;
    }
    this.logsInFlight = new Set();
  }

  private logPollIter(options?: { initial: boolean }) {
    // On initial we always fetch. On subsequent polls, only fetch if we're on the logs tab.
    if (!options?.initial && this.activeTab() !== 'logs') return;

    for (const log of this.logs()) {
      this.reloadLog(log);
    }
  }

  protected projectModelsDir = computed(() => {
    return this.projectInfoService.projectInfo.model_dir;
  });

  protected modelDirAbsolutePath = computed(() => {
    const model = this.selectedModel();
    if (!model) return '';
    const modelDir = this.projectInfoService.projectInfo.model_dir;
    const relPath = model.model_relative_path;
    return relPath ? `${modelDir}/${relPath}` : modelDir;
  });

  protected modelFilePath = computed(() => {
    const model = this.selectedModel();
    if (!model) return '';
    const modelDir = this.projectInfoService.projectInfo.model_dir;
    const relPath = model.model_relative_path;
    const filename = this.configLabel();
    return relPath
      ? `${modelDir}/${relPath}/${filename}`
      : `${modelDir}/${filename}`;
  });

  private getLogBasePath() {
    const basePath =
      '/app/v0/files/' +
      this.projectInfoService.projectInfo.model_dir +
      '/' +
      this.selectedModel()?.model_relative_path;
    return basePath;
  }

  private reloadLog(logEntry: {
    content: string;
    logUrl: string;
    filename: string;
    nextOffset: number;
  }) {
    // If controller is gone, don't fetch
    if (!this.currentController) return;
    if (this.logsInFlight.has(logEntry.filename)) return;
    const signal = logFetchSignal(this.currentController.signal);
    const inFlight = this.logsInFlight;
    inFlight.add(logEntry.filename);

    fetch(logEntry.logUrl, {
      signal,
      headers: {
        Range: `bytes=${logEntry.nextOffset}-`,
      },
    })
      .then(async (response) => {
        if (response.status === 416 || response.status === 404) {
          throw '_skipPromiseChainSentinelValue';
        }
        if (!response.ok) {
          throw new Error('Failed to fetch log');
        }

        // Parse the Content-Range header to get the total file size
        // Header format: "bytes <start>-<end>/<total>"
        const contentRange = response.headers.get('Content-Range');
        let newOffset = logEntry.nextOffset;

        if (contentRange) {
          const totalSizeMatch = contentRange.match(/\/(\d+)$/);
          if (totalSizeMatch) {
            newOffset = parseInt(totalSizeMatch[1], 10);
          }
        } else if (response.status === 200) {
          // If server returns 200 OK (doesn't support Range), use Content-Length
          newOffset = parseInt(
            response.headers.get('Content-Length') || '0',
            10,
          );
        }

        const text = await response.text();
        return { text, newOffset };
      })
      .then(({ text, newOffset }) => {
        const newContent = text.replaceAll('\r', '\n');
        this.logs.update((logs) => {
          return logs.map((l) => {
            if (l.filename === logEntry.filename) {
              return {
                ...l,
                content: l.content + newContent,
                nextOffset: newOffset,
              };
            } else {
              return l;
            }
          });
        });
      })
      .catch((error: any) => {
        if (error === '_skipPromiseChainSentinelValue') return;
        if (error.name === 'AbortError') return;
        // A timed-out request is asked for again on the next poll.
        if (error.name === 'TimeoutError') return;

        // Only show toast if we haven't loaded content yet, or on explicit failure during polling
        // But requirement was "tell which log failed in the toast"
        this.toast.showToast({
          content: `Failed to refresh ${logEntry.filename}`,
          variant: 'error',
        });
        console.error(`Error fetching ${logEntry.filename}:`, error);
      })
      .finally(() => inFlight.delete(logEntry.filename));
  }
}
