import { Pair } from '../../utils/pair';
import { predictedKeypoints } from './predicted-keypoints';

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
