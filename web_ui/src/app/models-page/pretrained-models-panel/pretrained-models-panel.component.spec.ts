import { ComponentFixture, TestBed } from '@angular/core/testing';
import { PretrainedModelsPanelComponent } from './pretrained-models-panel.component';
import {
  PretrainedFamiliesResponse,
  PretrainedSize,
  SessionService,
} from '../../session.service';

const BASE = 'mightymouse-v14-base';
const SMALL = 'mightymouse-v14-small';

function size(
  name: string,
  label: string,
  extra: Partial<PretrainedSize> = {},
): PretrainedSize {
  return {
    name,
    label,
    note: '',
    size_mb: 1,
    is_default: name === BASE,
    offered: true,
    downloaded: true,
    downloading: false,
    in_project: false,
    error: null,
    ...extra,
  };
}

function listing(
  sizes: PretrainedSize[],
  licenseAccepted = true,
): PretrainedFamiliesResponse {
  return {
    available: true,
    error: null,
    families: [
      {
        id: 'mightymouse',
        title: 'Mighty Mouse',
        summary: '',
        license_id: 'cc-by-nc-4.0',
        license_name: 'CC BY-NC 4.0',
        license_url: 'https://creativecommons.org/licenses/by-nc/4.0/',
        license_accepted: licenseAccepted,
        keypoint_names: [],
        single_view: true,
        sizes,
      },
    ],
  };
}

describe('PretrainedModelsPanelComponent', () => {
  let fixture: ComponentFixture<PretrainedModelsPanelComponent>;
  let session: jasmine.SpyObj<SessionService>;

  async function render(...responses: PretrainedFamiliesResponse[]) {
    session = jasmine.createSpyObj('SessionService', [
      'listPretrainedFamilies',
      'addPretrainedModel',
      'downloadPretrainedModel',
    ]);
    session.listPretrainedFamilies.and.returnValues(
      ...responses.map((r) => Promise.resolve(r)),
    );
    session.addPretrainedModel.and.resolveTo(SMALL);
    session.downloadPretrainedModel.and.resolveTo();
    TestBed.configureTestingModule({
      imports: [PretrainedModelsPanelComponent],
      providers: [{ provide: SessionService, useValue: session }],
    });
    fixture = TestBed.createComponent(PretrainedModelsPanelComponent);
    fixture.componentRef.setInput('projectKey', 'mm');
    fixture.detectChanges();
    await settle();
  }

  async function settle() {
    await fixture.whenStable();
    fixture.detectChanges();
  }

  const row = (name: string): HTMLElement =>
    fixture.nativeElement.querySelector(
      `[data-testid="pretrained-size-${name}"]`,
    );
  const button = (label: string): HTMLButtonElement =>
    fixture.nativeElement.querySelector(`button[aria-label="${label}"]`);

  it("lists the project's sizes: the one it holds, and Add for the other", async () => {
    await render(
      listing([size(BASE, 'Base', { in_project: true }), size(SMALL, 'Small')]),
    );
    expect(session.listPretrainedFamilies).toHaveBeenCalledWith('mm');
    expect(row(BASE).textContent).toContain('In project');
    expect(button('Add Mighty Mouse Base')).toBeNull();
    expect(button('Add Mighty Mouse Small').disabled).toBeFalse();
  });

  it('says to update Lightning Pose for a size it does not publish', async () => {
    await render(
      listing([
        size(BASE, 'Base', { offered: false }),
        size(SMALL, 'Small', { in_project: true }),
      ]),
    );
    expect(button('Add Mighty Mouse Base').disabled).toBeTrue();
    const why = row(BASE).querySelector('[role="status"]');
    expect(why?.textContent).toContain('Update Lightning Pose');
    expect(row(SMALL).querySelector('[role="status"]')).toBeNull();
  });

  it('Add adds the size, says which folder, and looks again', async () => {
    const after = listing([
      size(BASE, 'Base', { in_project: true }),
      size(SMALL, 'Small', { in_project: true }),
    ]);
    await render(
      listing([size(BASE, 'Base', { in_project: true }), size(SMALL, 'Small')]),
      after,
    );
    const added: string[] = [];
    fixture.componentInstance.added.subscribe((p) => added.push(p));
    button('Add Mighty Mouse Small').click();
    await settle();
    expect(session.addPretrainedModel).toHaveBeenCalledWith(SMALL, false);
    expect(added).toEqual([SMALL]);
    expect(row(SMALL).textContent).toContain('In project');
  });

  it('asks for the licence first on a computer where it was never accepted', async () => {
    await render(
      listing(
        [size(BASE, 'Base', { in_project: true }), size(SMALL, 'Small')],
        false,
      ),
      listing(
        [size(BASE, 'Base', { in_project: true }), size(SMALL, 'Small')],
        true,
      ),
    );
    expect(button('Add Mighty Mouse Small').disabled).toBeTrue();
    const confirm = Array.from(row(BASE).querySelectorAll('button')).find((b) =>
      b.textContent!.includes('Confirm licence'),
    )!;
    expect(confirm.disabled).toBeTrue();

    (
      fixture.nativeElement.querySelector(
        'input[aria-label="Accept the licence"]',
      ) as HTMLInputElement
    ).click();
    fixture.detectChanges();
    expect(button('Add Mighty Mouse Small').disabled).toBeFalse();
    confirm.click();
    await settle();
    expect(session.addPretrainedModel).toHaveBeenCalledWith(BASE, true);
  });

  it('a failed download says why and can be tried again', async () => {
    await render(
      listing([
        size(BASE, 'Base', {
          in_project: true,
          downloaded: false,
          error: 'Could not download from huggingface.co',
        }),
      ]),
      listing([size(BASE, 'Base', { in_project: true, downloading: true })]),
      listing([size(BASE, 'Base', { in_project: true })]),
    );
    expect(row(BASE).textContent).toContain('huggingface.co');
    const retry = button('Download Mighty Mouse Base');
    expect(retry.textContent).toContain('Try again');
    retry.click();
    await settle();
    expect(session.downloadPretrainedModel).toHaveBeenCalledWith(BASE);
    // Downloading, then (looked at again while it runs) done.
    expect(session.listPretrainedFamilies).toHaveBeenCalledTimes(3);
    expect(row(BASE).textContent).not.toContain('huggingface.co');
    expect(button('Download Mighty Mouse Base')).toBeNull();
  });

  it('looks again while a download runs, and stops once it is done', async () => {
    jasmine.clock().install();
    try {
      await render(
        listing([size(BASE, 'Base', { in_project: true, downloading: true })]),
        listing([size(BASE, 'Base', { in_project: true })]),
      );
      expect(session.listPretrainedFamilies).toHaveBeenCalledTimes(1);
      jasmine.clock().tick(2000);
      await settle();
      expect(session.listPretrainedFamilies).toHaveBeenCalledTimes(2);
      expect(row(BASE).textContent).not.toContain('Downloading');
      jasmine.clock().tick(10000);
      expect(session.listPretrainedFamilies).toHaveBeenCalledTimes(2);
    } finally {
      jasmine.clock().uninstall();
    }
  });
});
