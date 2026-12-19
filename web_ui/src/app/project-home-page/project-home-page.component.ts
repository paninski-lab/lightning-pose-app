import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  signal,
} from '@angular/core';
import { NgTemplateOutlet } from '@angular/common';
import { RouterLink } from '@angular/router';
import { ProjectInfoService } from '../project-info.service';
import { SessionImportComponent } from '../session-import/session-import.component';

interface HomeCard {
  /** Where the card goes; null for Import videos, which opens the import dialog. */
  link: unknown[] | null;
  queryParams: Record<string, string> | undefined;
  title: string;
  description: string;
  imgSrc: string;
  imgAlt: string;
}

@Component({
  selector: 'app-project-home-page',
  imports: [RouterLink, NgTemplateOutlet, SessionImportComponent],
  templateUrl: './project-home-page.component.html',
  styleUrl: './project-home-page.component.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ProjectHomePageComponent {
  private projectInfo = inject(ProjectInfoService);

  projectKey = computed(() => this.projectInfo.projectContext()?.key ?? null);
  /** An inference-only project has no Labeler card. */
  protected inferenceOnly = computed(
    () => !!this.projectInfo.projectContext()?.projectInfo?.pretrained,
  );
  protected sessionImportOpen = signal(false);

  cards = computed((): HomeCard[] => {
    const key = this.projectKey();
    const base = ['/project', key] as const;
    const cards: HomeCard[] = [
      {
        link: [],
        queryParams: { settingsOpen: 'true' },
        title: 'Project settings',
        description: 'View and edit configuration for the current Project',
        imgSrc: '/static/project_home_card_settings.jpg',
        imgAlt: 'Accordion',
      },
      {
        link: [...base, 'labeler'],
        queryParams: undefined,
        title: 'Labeler',
        description: 'View labeled data and label new frames',
        imgSrc: '/static/project_home_card_labeler.jpg',
        imgAlt: 'Accordion',
      },
      {
        link: null,
        queryParams: undefined,
        title: 'Import videos',
        description: 'Add videos to label and to run models on',
        imgSrc: '/static/project_home_card_import_videos.svg',
        imgAlt: 'Folder with a play symbol',
      },
      {
        link: [...base, 'models'],
        queryParams: undefined,
        title: 'Models',
        description: 'Train, evaluate, and run models',
        imgSrc: '/static/project_home_card_models.png',
        imgAlt: 'Accordion',
      },
      {
        link: [...base, 'viewer'],
        queryParams: undefined,
        title: 'Viewer',
        description: 'View sessions and model predictions',
        imgSrc: '/static/project_home_card_viewer.png',
        imgAlt: 'Accordion',
      },
    ];
    if (this.inferenceOnly()) {
      const models = cards.find((c) => c.title === 'Models')!;
      models.description = 'Add pre-trained models and run them on your videos';
      const importVideos = cards.find((c) => c.title === 'Import videos')!;
      importVideos.description = 'Add the videos to run the model on';
      return cards.filter((c) => c.title !== 'Labeler');
    }
    return cards;
  });

  /** One row on a wide screen: four cards, or five with the Labeler. */
  protected gridColumns = computed(() =>
    this.cards().length === 5
      ? 'gap-x-8 md:grid-cols-3 lg:grid-cols-5'
      : 'gap-x-12 md:grid-cols-4',
  );
}
