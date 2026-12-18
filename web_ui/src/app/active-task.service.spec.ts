import { fakeAsync, TestBed, tick, discardPeriodicTasks } from '@angular/core/testing';
import { ActiveTaskService, FAST_POLL_MS, SLOW_POLL_MS } from './active-task.service';
import { RpcService } from './rpc.service';
import { JobsSnapshot } from './jobs';

describe('ActiveTaskService', () => {
  const held: JobsSnapshot = {
    gpu: { taskId: 't1', type: 'inference', projectKey: 'mice', pid: 1, startedAt: 0, ours: true },
    jobs: [],
    finished: [],
  };

  function setup(snapshot: JobsSnapshot = held) {
    const rpc = jasmine.createSpyObj<RpcService>('RpcService', ['call']);
    rpc.call.and.callFake(async (method: string) =>
      method === 'listJobs' ? snapshot : { ok: true },
    );
    TestBed.configureTestingModule({ providers: [{ provide: RpcService, useValue: rpc }] });
    const service = TestBed.inject(ActiveTaskService);
    const listCalls = () => rpc.call.calls.allArgs().filter(([m]) => m === 'listJobs').length;
    return { service, rpc, listCalls };
  }

  it('lists jobs at once and exposes the GPU holder as the active task', fakeAsync(() => {
    const { service, listCalls } = setup();
    tick();
    expect(listCalls()).toBe(1);
    expect(service.activeTask()).toEqual({ taskId: 't1', type: 'inference', projectKey: 'mice' });
    expect(service.gpuHolderText()).toBe('inference for mice is running');
    discardPeriodicTasks();
  }));

  it('asks every 5 s, and every 2 s while the Jobs screen is open', fakeAsync(() => {
    const { service, listCalls } = setup();
    tick(SLOW_POLL_MS);
    expect(listCalls()).toBe(2);

    service.setFastPolling(true);
    tick();
    expect(listCalls()).toBe(3);
    tick(FAST_POLL_MS);
    expect(listCalls()).toBe(4);
    discardPeriodicTasks();
  }));

  it('Stop asks the server to stop the job, then lists again', fakeAsync(() => {
    const { service, rpc, listCalls } = setup();
    tick();
    service.stop('train:mice:m1');
    tick();
    expect(rpc.call).toHaveBeenCalledWith('stopJob', { id: 'train:mice:m1' });
    expect(listCalls()).toBe(2);
    discardPeriodicTasks();
  }));

  it('a GPU that is free means no active task', fakeAsync(() => {
    const { service } = setup({ gpu: null, jobs: [], finished: [] });
    tick();
    expect(service.activeTask()).toBeNull();
    discardPeriodicTasks();
  }));

  it('uses an answer slower than the poll period, and asks again only after it', fakeAsync(() => {
    const rpc = jasmine.createSpyObj<RpcService>('RpcService', ['call']);
    rpc.call.and.callFake(
      (method: string) =>
        new Promise((resolve) =>
          setTimeout(() => resolve(method === 'listJobs' ? held : { ok: true }), 3000),
        ),
    );
    TestBed.configureTestingModule({ providers: [{ provide: RpcService, useValue: rpc }] });
    const service = TestBed.inject(ActiveTaskService);
    service.setFastPolling(true);
    const listCalls = () => rpc.call.calls.allArgs().filter(([m]) => m === 'listJobs').length;

    tick(2900);
    expect(listCalls()).toBe(1); // no new request while one is in flight
    expect(service.snapshot().gpu).toBeNull();
    tick(100);
    expect(service.snapshot()).toEqual(held); // the slow answer is used
    tick(FAST_POLL_MS);
    expect(listCalls()).toBe(2);
    tick(3000);
    discardPeriodicTasks();
  }));

  it('a Stop during a list in flight lists again as soon as it returns', fakeAsync(() => {
    const rpc = jasmine.createSpyObj<RpcService>('RpcService', ['call']);
    rpc.call.and.callFake((method: string) =>
      method === 'listJobs'
        ? new Promise((resolve) => setTimeout(() => resolve(held), 1000))
        : Promise.resolve({ ok: true }),
    );
    TestBed.configureTestingModule({ providers: [{ provide: RpcService, useValue: rpc }] });
    const service = TestBed.inject(ActiveTaskService);
    const listCalls = () => rpc.call.calls.allArgs().filter(([m]) => m === 'listJobs').length;
    tick(500);
    service.stop('j1');
    tick(500); // the list in flight returns
    expect(listCalls()).toBe(2);
    tick(1000);
    discardPeriodicTasks();
  }));
});
