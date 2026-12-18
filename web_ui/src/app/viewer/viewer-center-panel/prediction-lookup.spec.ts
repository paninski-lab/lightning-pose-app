import { CsvParserService } from '../../csv-parser.service';
import { Pair } from '../../utils/pair';
import { PredictionLookup } from './prediction-lookup';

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
        expect(series.x[frame]).toBe(
          df.at(String(frame), new Pair(keypoint, 'x').toMapKey()) as number,
        );
        expect(series.y[frame]).toBe(
          df.at(String(frame), new Pair(keypoint, 'y').toMapKey()) as number,
        );
      }
    }
    expect(lookup.keypoint('nose')!.likelihood![1]).toBe(0.5);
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
});
