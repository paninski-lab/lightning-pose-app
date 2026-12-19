import {
  ChangeDetectionStrategy,
  Component,
  computed,
  inject,
  signal,
} from '@angular/core';
import { RouterLink } from '@angular/router';
import { ProjectInfoService } from '../project-info.service';
import { SessionImportComponent } from '../session-import/session-import.component';

interface HomeCard {
  link: unknown[];
  queryParams: Record<string, string> | undefined;
  title: string;
  description: string;
  imgSrc: string;
  imgAlt: string;
}

@Component({
  selector: 'app-project-home-page',
  imports: [RouterLink, SessionImportComponent],
  templateUrl: './project-home-page.component.html',
  styleUrl: './project-home-page.component.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ProjectHomePageComponent {
  private projectInfo = inject(ProjectInfoService);

  projectKey = computed(() => this.projectInfo.projectContext()?.key ?? null);
  /** An inference-only project: Import videos takes the Labeler card's place. */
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
      return cards.filter((c) => c.title !== 'Labeler');
    }
    return cards;
  });
}
