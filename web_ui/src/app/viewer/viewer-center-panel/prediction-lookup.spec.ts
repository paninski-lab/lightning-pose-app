import { CsvParserService } from '../../csv-parser.service';
import { Pair } from '../../utils/pair';
import { signal } from '@angular/core';
import { keypointFrameSignals, PredictionLookup } from './prediction-lookup';

const CSV = [
  'scorer,m,m,m,m,m',
  'bodyparts,nose,nose,nose,paw,paw',
  'coords,x,y,likelihood,x,y',
  '0,10.5,20.25,0.99,1,2',
  '1,11.5,21.25,0.5,3,4',
  '2,12.5,22.25,0.75,5,6',
].join('\n');

describe('PredictionLookup', () => {
  const df = new CsvParserService().parsePredictionFile(CSV);
  const lookup = PredictionLookup.fromDataFrame(df);

  it('reads the same values as DataFrame.at for every frame', () => {
    for (const keypoint of ['nose', 'paw']) {
      const series = lookup.keypoint(keypoint)!;
      for (let frame = 0; frame < 3; frame++) {
        expect(series.x[frame]).toBeCloseTo(
          df.at(String(frame), new Pair(keypoint, 'x').toMapKey()) as number,
          4,
        );
        expect(series.y[frame]).toBeCloseTo(
          df.at(String(frame), new Pair(keypoint, 'y').toMapKey()) as number,
          4,
        );
      }
    }
    expect(lookup.keypoint('nose')!.likelihood![1]).toBeCloseTo(0.5, 6);
  });

  it('has no likelihood for a keypoint without that column', () => {
    expect(lookup.keypoint('paw')!.likelihood).toBeNull();
  });

  it('has no series for a keypoint missing from the file', () => {
    expect(lookup.keypoint('tail')).toBeUndefined();
  });

  it('clamps frames past either end to the first and last row', () => {
    expect(lookup.frameCount).toBe(3);
    expect(lookup.clampFrame(-4)).toBe(0);
    expect(lookup.clampFrame(1)).toBe(1);
    expect(lookup.clampFrame(1200)).toBe(2);
  });

  it('places rows by the frame their index names', () => {
    const shuffled = new CsvParserService().parsePredictionFile(
      [
        'scorer,m,m',
        'bodyparts,nose,nose',
        'coords,x,y',
        '1,11,21',
        '0,10,20',
      ].join('\n'),
    );
    const nose = PredictionLookup.fromDataFrame(shuffled).keypoint('nose')!;
    expect(Array.from(nose.x)).toEqual([10, 11]);
    expect(Array.from(nose.y)).toEqual([20, 21]);
  });

  it('reads nothing from a file with no rows', () => {
    const empty = PredictionLookup.fromDataFrame(
      new CsvParserService().parsePredictionFile(
        ['scorer,m,m,m', 'bodyparts,nose,nose,nose', 'coords,x,y,likelihood', ''].join('\n'),
      ),
    );
    const nose = keypointFrameSignals(empty, 'nose', signal(5), signal(0.9));
    expect(nose.position().x).toBeNaN();
    expect(nose.isVisible()).toBeFalse();
    expect(nose.hoverText()).toBe('nose');
  });
});

describe('keypointFrameSignals', () => {
  const lookup = PredictionLookup.fromDataFrame(
    new CsvParserService().parsePredictionFile(CSV),
  );

  it('follows the frame: position, visibility against the threshold, hover text', () => {
    const frame = signal(0);
    const threshold = signal(0.9);
    const nose = keypointFrameSignals(lookup, 'nose', frame, threshold);

    expect(nose.position().x).toBeCloseTo(10.5, 4);
    expect(nose.position().y).toBeCloseTo(20.25, 4);
    expect(nose.isVisible()).toBeTrue();
    expect(nose.hoverText()).toBe('nose: 0.99');

    frame.set(1);
    expect(nose.position().x).toBeCloseTo(11.5, 4);
    expect(nose.isVisible()).toBeFalse();
    expect(nose.hoverText()).toBe('nose: 0.5');

    threshold.set(0.4);
    expect(nose.isVisible()).toBeTrue();
  });

  it('reads the last row for a frame past the end of the file', () => {
    const nose = keypointFrameSignals(lookup, 'nose', signal(1200), signal(0.9));
    expect(nose.position().x).toBeCloseTo(12.5, 4);
  });

  it('shows a keypoint with no likelihood column, named by its name', () => {
    const paw = keypointFrameSignals(lookup, 'paw', signal(2), signal(0.9));
    expect(paw.position()).toEqual({ x: 5, y: 6 });
    expect(paw.isVisible()).toBeTrue();
    expect(paw.hoverText()).toBe('paw');
  });
});
