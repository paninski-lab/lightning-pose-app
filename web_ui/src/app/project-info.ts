export class ProjectInfo {
  // absolute path on server filesystem
  data_dir: string;
  // absolute path on server filesystem
  model_dir: string;
  views: string[];
  keypoint_names: string[];
  /** Raw project.yaml value. null means the key is absent. */
  skeleton: unknown;
  /** videos* folders left on disk but skipped by the app. */
  ignored_video_dirs: string[];
  /**
   * An inference-only project: the pre-trained family it runs (`mightymouse`). Null for a
   * regular project. Such a project has no Labeler and no training, for good.
   */
  pretrained: string | null;

  constructor(projectInfo: Partial<ProjectInfo>) {
    this.data_dir = String(projectInfo.data_dir);
    this.model_dir = String(projectInfo.model_dir);
    this.views = projectInfo.views ?? [];
    this.keypoint_names = projectInfo.keypoint_names ?? [];
    this.skeleton = projectInfo.skeleton ?? null;
    this.ignored_video_dirs = projectInfo.ignored_video_dirs ?? [];
    this.pretrained = projectInfo.pretrained ?? null;
  }
}
