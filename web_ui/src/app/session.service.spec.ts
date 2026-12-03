import { TestBed } from '@angular/core/testing';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { BehaviorSubject } from 'rxjs';

import { SessionService } from './session.service';
import { ProjectInfoService } from './project-info.service';
import { RpcService } from './rpc.service';

describe('SessionService session/view grouping', () => {
  let service: SessionService;
  let rpcPaths: string[];

  function setUp(views: string[], keypointNames = ['nose']) {
    const projectInfo = {
      projectInfo: {
        data_dir: '/data',
        model_dir: '/models',
        views,
        keypoint_names: keypointNames,
        ignored_video_dirs: [],
      },
      projectContext: () => ({ key: 'p' }),
      allViews: () => views,
      _allViews: new BehaviorSubject(views),
      setAllModels: jasmine.createSpy('setAllModels'),
      setAllKeypoints: jasmine.createSpy('setAllKeypoints'),
    };
    TestBed.configureTestingModule({
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        { provide: ProjectInfoService, useValue: projectInfo },
        {
          provide: RpcService,
          useValue: {
            call: async () => ({
              entries: rpcPaths.map((path) => ({ path })),
            }),
          },
        },
      ],
    });
    service = TestBed.inject(SessionService);
  }

  async function sessions() {
    await service.loadSessions();
    return service
      .allSessions()
      .map((s) => ({ key: s.key, views: s.views.map((v) => v.viewName) }))
      .sort((a, b) => a.key.localeCompare(b.key));
  }

  it('keeps cam1 and cam10 as separate views of one session', async () => {
    setUp(['cam1', 'cam10']);
    rpcPaths = ['videos/trial_cam1.mp4', 'videos/trial_cam10.mp4'];
    expect(await sessions()).toEqual([
      { key: 'trial_*', views: ['cam1', 'cam10'] },
    ]);
  });

  it('groups stop_top and stop_side into session stop', async () => {
    setUp(['top', 'side']);
    rpcPaths = ['videos/stop_top.mp4', 'videos/stop_side.mp4'];
    expect(await sessions()).toEqual([
      { key: 'stop_*', views: ['top', 'side'] },
    ]);
  });

  it('lists a file whose last part is not a view on its own, as unknown', async () => {
    setUp(['top', 'side']);
    rpcPaths = ['videos/mouse1_top.mp4', 'videos/mouse1_back.mp4'];
    expect(await sessions()).toEqual([
      { key: 'mouse1_*', views: ['top'] },
      { key: 'mouse1_back', views: ['unknown'] },
    ]);
  });

  it('files prediction CSVs under the same session keys', async () => {
    setUp(['top', 'side']);
    rpcPaths = [
      'm1/video_preds/stop_top.csv',
      'm1/video_preds/stop_side.csv',
      'm1/video_preds/trial_cam10.csv',
    ];
    spyOn(
      service as unknown as { initKeypoints: () => Promise<void> },
      'initKeypoints',
    ).and.resolveTo();
    await service.loadPredictionIndex();
    expect(
      service.getPredictionFilesForSession('stop_*').map((p) => p.viewName),
    ).toEqual(['top', 'side']);
    expect(
      service
        .getPredictionFilesForSession('trial_cam10')
        .map((p) => p.viewName),
    ).toEqual(['unknown']);
  });

  it('lists every project keypoint in the Viewer, not only those of the first prediction file (#209)', async () => {
    // A detector on 2 keypoints (crop and zoom) after inference on it; its file sorts first.
    setUp([], ['nose', 'l_paw', 'r_paw', 'tail']);
    rpcPaths = ['det/video_preds/s1.csv', 'pose/video_preds/s1.csv'];
    spyOn(
      service as unknown as { getPredictionFile: () => Promise<string> },
      'getPredictionFile',
    ).and.resolveTo(
      'scorer,a,a,a,a,a,a\nbodyparts,l_paw,l_paw,l_paw,tail,tail,tail\ncoords,x,y,likelihood,x,y,likelihood\n',
    );
    await service.loadPredictionIndex();
    const info = TestBed.inject(ProjectInfoService) as unknown as {
      setAllKeypoints: jasmine.Spy;
    };
    expect(info.setAllKeypoints).toHaveBeenCalledWith([
      'nose',
      'l_paw',
      'r_paw',
      'tail',
    ]);
  });

  it('also lists keypoints a prediction file has that the project no longer does', async () => {
    // An older model, or one trained before a keypoint was renamed.
    setUp([], ['nose', 'paw']);
    rpcPaths = ['old/video_preds/s1.csv'];
    spyOn(
      service as unknown as { getPredictionFile: () => Promise<string> },
      'getPredictionFile',
    ).and.resolveTo(
      'scorer,a,a,a,a,a,a\nbodyparts,paw,paw,paw,old_tail,old_tail,old_tail\ncoords,x,y,likelihood,x,y,likelihood\n',
    );
    await service.loadPredictionIndex();
    const info = TestBed.inject(ProjectInfoService) as unknown as {
      setAllKeypoints: jasmine.Spy;
    };
    expect(info.setAllKeypoints).toHaveBeenCalledWith([
      'nose',
      'paw',
      'old_tail',
    ]);
  });
});
