import { signal } from '@angular/core';
import { CsvParserService } from '../../csv-parser.service';
import { Pair } from '../../utils/pair';
import { predictedKeypoints } from './predicted-keypoints';
import { keypointFrameSignals, PredictionLookup } from './prediction-lookup';

describe('predictedKeypoints', () => {
  const columns = (kps: string[]) =>
    kps.flatMap((k) =>
      ['x', 'y', 'likelihood'].map((c) => new Pair(k, c).toMapKey()),
    );

  it("draws only the shown keypoints that are in a model's own file", () => {
    // The project's model has nose and tail; Mighty Mouse has nose_tip and nose.
    const shown = ['nose', 'tail', 'nose_tip'];
    expect(predictedKeypoints(shown, columns(['nose', 'tail']))).toEqual([
      'nose',
      'tail',
    ]);
    expect(
      predictedKeypoints(shown, columns(['nose_tip', 'ear_tip_left', 'nose'])),
    ).toEqual(['nose', 'nose_tip']);
  });
});

describe('predictedKeypoints with PredictionLookup (two models, own keypoints)', () => {
  // The project's model predicts paw; Mighty Mouse predicts nose_tip and paw.
  const project = new CsvParserService().parsePredictionFile(
    [
      'scorer,a,a,a',
      'bodyparts,paw,paw,paw',
      'coords,x,y,likelihood',
      '0,1,2,0.9',
      '1,3,4,0.9',
    ].join('\n'),
  );
  const mightyMouse = new CsvParserService().parsePredictionFile(
    [
      'scorer,mm,mm,mm,mm,mm,mm',
      'bodyparts,nose_tip,nose_tip,nose_tip,paw,paw,paw',
      'coords,x,y,likelihood,x,y,likelihood',
      '0,100,200,0.8,10,20,0.8',
      '1,101,201,0.8,11,21,0.8',
    ].join('\n'),
  );

  it("reads each model's own keypoints from its own file", () => {
    const shown = ['paw', 'nose_tip'];
    const frame = signal(1);
    const threshold = signal(0.5);
    const drawn = (df: typeof project) => {
      const lookup = PredictionLookup.fromDataFrame(df);
      return predictedKeypoints(shown, df.columns).map((k) => [
        k,
        keypointFrameSignals(lookup, k, frame, threshold).position(),
      ]);
    };
    expect(drawn(project)).toEqual([['paw', { x: 3, y: 4 }]]);
    expect(drawn(mightyMouse)).toEqual([
      ['paw', { x: 11, y: 21 }],
      ['nose_tip', { x: 101, y: 201 }],
    ]);
  });
});
