import { Pair } from '../../utils/pair';

/**
 * The shown keypoints that a prediction file has (its x column), in shown order.
 * Models in one project can predict different keypoints (a ready-made model such as
 * Mighty Mouse has its own), so each model draws only its own.
 */
export function predictedKeypoints(
  shown: string[],
  columns: string[],
): string[] {
  const present = new Set(columns);
  return shown.filter((k) => present.has(new Pair(k, 'x').toMapKey()));
}
