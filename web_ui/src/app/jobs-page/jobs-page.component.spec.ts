import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { HttpErrorResponse } from '@angular/common/http';
import { JobsPageComponent } from './jobs-page.component';
import { ActiveTaskService } from '../active-task.service';
import { describeGpuHolder, JobsSnapshot } from '../jobs';
import { makeJob } from '../jobs.testing';

describe('JobsPageComponent', () => {
  async function setup(snapshot: JobsSnapshot) {
    const snap = signal(snapshot);
    const service = {
      snapshot: snap,
      gpuHolderText: () => describeGpuHolder(snap()),
      setFastPolling: jasmine.createSpy('setFastPolling'),
      stop: jasmine.createSpy('stop').and.resolveTo(undefined),
    };
    await TestBed.configureTestingModule({
      imports: [JobsPageComponent],
      providers: [{ provide: ActiveTaskService, useValue: service }],
    }).compileComponents();
    const fixture = TestBed.createComponent(JobsPageComponent);
    fixture.autoDetectChanges();
    await fixture.whenStable();
    const el: HTMLElement = fixture.nativeElement;
    return { fixture, el, service, snap };
  }

  const training = makeJob({
    id: 'train:mice:cz1',
    kind: 'training',
    model: 'cz1',
    state: 'RUNNING',
    completed: 3,
    total: 300,
    unit: 'epochs',
  });
  const waiting = makeJob({ id: 'i1', kind: 'inference', model: 'eks', state: 'WAITING' });
  const transcode = makeJob({
    id: 'transcode:1',
    kind: 'transcode',
    gpu: false,
    inputs: 'videos/a.mp4',
    completed: 50,
    total: 100,
    unit: 'frames',
  });
  const extract = makeJob({ id: 'x:1', kind: 'extract_frames', gpu: false, canStop: false });

  it('polls fast while open and slow again when closed', async () => {
    const { fixture, service } = await setup({ gpu: null, jobs: [], finished: [] });
    expect(service.setFastPolling).toHaveBeenCalledWith(true);
    fixture.destroy();
    expect(service.setFastPolling).toHaveBeenCalledWith(false);
  });

  it('says so when nothing runs', async () => {
    const { el } = await setup({ gpu: null, jobs: [], finished: [] });
    expect(el.textContent).toContain('No jobs are running or waiting');
    expect(el.querySelector('table')).toBeNull();
  });

  it('lists GPU jobs and other jobs, with progress, and a waiting job names the holder', async () => {
    const { el } = await setup({
      gpu: { taskId: training.id, type: 'training', projectKey: 'mice', pid: 1, startedAt: 0, ours: true },
      jobs: [training, waiting, transcode, extract],
      finished: [],
    });
    const gpu = el.querySelector('section[aria-labelledby="jobs-gpu-heading"]')!;
    const other = el.querySelector('section[aria-labelledby="jobs-other-heading"]')!;
    expect(gpu.querySelectorAll('tr[data-job-id]').length).toBe(2);
    expect(other.querySelectorAll('tr[data-job-id]').length).toBe(2);

    const trainRow = el.querySelector(`tr[data-job-id="${training.id}"]`)!;
    const progress = trainRow.querySelector('progress') as HTMLProgressElement;
    expect([progress.value, progress.max]).toEqual([3, 300]);

    const waitRow = el.querySelector('tr[data-job-id="i1"]')!;
    expect(waitRow.textContent).toContain('training cz1 for mice is running');

    // Frame extraction can't stop: no button.
    expect(el.querySelector('tr[data-job-id="x:1"] button')).toBeNull();
  });

  it("shows another server's GPU job with Stop turned off", async () => {
    const { el } = await setup({
      gpu: { taskId: 'abc', type: 'inference', projectKey: 'mighty-mouse-tiny', pid: 4821, startedAt: 0, ours: false },
      jobs: [],
      finished: [],
    });
    const row = el.querySelector('[data-testid="foreign-holder"]')!;
    expect(row.textContent).toContain('mighty-mouse-tiny');
    expect(row.textContent).toContain('4821');
    expect((row.querySelector('button') as HTMLButtonElement).disabled).toBeTrue();
  });

  it('Stop asks first; confirming stops that job', async () => {
    const { fixture, el, service } = await setup({ gpu: null, jobs: [training], finished: [] });
    const stop = el.querySelector('button[aria-label="Stop Training cz1"]') as HTMLButtonElement;
    stop.click();
    await fixture.whenStable();
    const dialog = el.querySelector('dialog') as HTMLDialogElement;
    expect(dialog.open).toBeTrue();
    expect(service.stop).not.toHaveBeenCalled();

    const confirm = Array.from(dialog.querySelectorAll('button')).find(
      (b) => b.textContent?.trim() === 'Stop',
    )!;
    confirm.click();
    await fixture.whenStable();
    expect(service.stop).toHaveBeenCalledWith(training.id);
    expect(dialog.open).toBeFalse();
  });

  it('Keep running closes the question without stopping', async () => {
    const { fixture, el, service } = await setup({ gpu: null, jobs: [transcode], finished: [] });
    (el.querySelector('button[aria-label="Stop Transcode videos/a.mp4"]') as HTMLButtonElement).click();
    await fixture.whenStable();
    const dialog = el.querySelector('dialog') as HTMLDialogElement;
    Array.from(dialog.querySelectorAll('button'))
      .find((b) => b.textContent?.trim() === 'Keep running')!
      .click();
    await fixture.whenStable();
    expect(dialog.open).toBeFalse();
    expect(service.stop).not.toHaveBeenCalled();
  });

  it("shows the server's reason when a Stop is refused", async () => {
    const { fixture, el, service } = await setup({ gpu: null, jobs: [training], finished: [] });
    service.stop.and.rejectWith(
      new HttpErrorResponse({ status: 409, error: { detail: 'The training scheduler is busy; try Stop again.' } }),
    );
    (el.querySelector('button[aria-label="Stop Training cz1"]') as HTMLButtonElement).click();
    await fixture.whenStable();
    Array.from(el.querySelectorAll('dialog button'))
      .find((b) => b.textContent?.trim() === 'Stop')!
      .dispatchEvent(new Event('click'));
    await fixture.whenStable();
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('scheduler is busy');
  });

  it('lists finished jobs with their outcome', async () => {
    const { el } = await setup({
      gpu: null,
      jobs: [],
      finished: [makeJob({ id: 'f1', state: 'FAILED', error: 'FFmpeg failed with code 1', kind: 'transcode' })],
    });
    const finished = el.querySelector('section[aria-labelledby="jobs-finished-heading"]')!;
    expect(finished.textContent).toContain('FFmpeg failed with code 1');
  });

  it("says which projects' models could not be read", async () => {
    const { el } = await setup({
      gpu: null,
      jobs: [training],
      finished: [],
      errors: ['Could not read the models of project lab-share: [Errno 13] Permission denied'],
    });
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('lab-share');
    expect(el.querySelector(`tr[data-job-id="${training.id}"]`)).not.toBeNull();
  });

  it('stopping a detector names the crop-and-zoom models that will fail', async () => {
    const detector = makeJob({ id: 'train:mice:det', kind: 'training', model: 'det' });
    const pose = makeJob({
      id: 'train:mice:pose',
      kind: 'training',
      model: 'pose',
      state: 'PENDING',
      waitsOn: 'det',
    });
    const { fixture, el } = await setup({ gpu: null, jobs: [detector, pose], finished: [] });
    (el.querySelector('button[aria-label="Stop Training det"]') as HTMLButtonElement).click();
    await fixture.whenStable();
    expect(el.querySelector('[data-testid="dependents"]')?.textContent).toContain('pose');

    // Stopping the pose model itself names nothing.
    (el.querySelector('dialog button') as HTMLButtonElement).click();
    await fixture.whenStable();
    (el.querySelector('button[aria-label="Stop Training pose"]') as HTMLButtonElement).click();
    await fixture.whenStable();
    expect(el.querySelector('[data-testid="dependents"]')).toBeNull();
  });

  it('a waiting job shows when it was queued; a running one when it started', async () => {
    const queued = makeJob({ id: 'q1', state: 'WAITING', queuedAt: 1_700_000_000, startedAt: null });
    const running = makeJob({ id: 'r1', state: 'RUNNING', queuedAt: 1_700_000_000, startedAt: 1_700_000_060 });
    const { el } = await setup({ gpu: null, jobs: [queued, running], finished: [] });
    expect(el.querySelector('tr[data-job-id="q1"] [data-testid="queued-at"]')).not.toBeNull();
    expect(el.querySelector('tr[data-job-id="r1"] [data-testid="queued-at"]')).toBeNull();
  });

  it('a training row names Training once, and shows what else it is doing', async () => {
    const plain = makeJob({ id: 't1', kind: 'training', model: 'a', message: 'Training' });
    const evaluating = makeJob({ id: 't2', kind: 'training', model: 'b', message: 'Evaluating' });
    const { el } = await setup({ gpu: null, jobs: [plain, evaluating], finished: [] });
    const jobCell = (id: string) => el.querySelector(`tr[data-job-id="${id}"] td`)!.textContent!;
    expect(jobCell('t1').match(/Training/g)?.length).toBe(1);
    expect(jobCell('t2')).toContain('Evaluating');
  });

  it('keeps the state badge on one line next to a long step message', async () => {
    const job = makeJob({
      id: 'i1',
      message: 'Step 1/2: normal — mightymouse-v14-base on clip2',
    });
    const { el } = await setup({
      gpu: { taskId: 'i1', type: 'inference', projectKey: 'mice', pid: 1, startedAt: 0, ours: true },
      jobs: [job],
      finished: [],
    });
    const badge = el.querySelector('tr[data-job-id="i1"] [data-testid="job-state"]')!;
    expect(badge.textContent).toContain('holds GPU');
    expect(badge.classList).toContain('whitespace-nowrap');
  });
});
