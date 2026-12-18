import * as dfd from 'danfojs';
import { Pair } from '../../utils/pair';

/** One keypoint's predictions, indexed by frame. */
export interface KeypointSeries {
  x: Float64Array;
  y: Float64Array;
  /** `null` when the file has no likelihood column for this keypoint. */
  likelihood: Float64Array | null;
}

/**
 * A predictions file as per-keypoint typed arrays indexed by frame, so the
 * Viewer reads a keypoint at a frame in constant time. danfo's
 * `DataFrame.at` searches the index and the columns on every call, which
 * during playback cost more than the rest of the overlay's redraw (#235).
 */
export class PredictionLookup {
  /** Number of rows in the file; frames are clamped to `[0, frameCount - 1]`. */
  readonly frameCount: number;
  private series = new Map<string, KeypointSeries>();

  private constructor(frameCount: number) {
    this.frameCount = frameCount;
  }

  /**
   * Builds the lookup from a DataFrame made by
   * `CsvParserService.parsePredictionFile`: columns are `Pair(keypoint,
   * coordinate)` map keys and the index holds frame numbers. A row's values go
   * to the frame its index names, as `DataFrame.at(String(frame), …)` found
   * them; a frame with no row reads as NaN.
   */
  static fromDataFrame(df: dfd.DataFrame): PredictionLookup {
    const index = df.index as (string | number)[];
    const frameCount = index.length;
    const lookup = new PredictionLookup(frameCount);
    const rowFrame = index.map((label) => {
      const frame = Number(label);
      return Number.isInteger(frame) && frame >= 0 && frame < frameCount
        ? frame
        : -1;
    });
    const columns = df.columns;
    const values = df.values as unknown[][];
    const columnArray = (key: string): Float64Array | null => {
      const c = columns.indexOf(key);
      if (c < 0) return null;
      const out = new Float64Array(frameCount).fill(NaN);
      for (let r = 0; r < values.length; r++) {
        const frame = rowFrame[r];
        if (frame >= 0) out[frame] = Number(values[r][c]);
      }
      return out;
    };
    const keypoints = new Set(columns.map((key) => keypointOfColumn(key)));
    for (const keypoint of keypoints) {
      if (keypoint == null) continue;
      const x = columnArray(new Pair(keypoint, 'x').toMapKey());
      const y = columnArray(new Pair(keypoint, 'y').toMapKey());
      if (!x || !y) continue;
      lookup.series.set(keypoint, {
        x,
        y,
        likelihood: columnArray(new Pair(keypoint, 'likelihood').toMapKey()),
      });
    }
    return lookup;
  }

  /** The series for a keypoint, or undefined when the file lacks it. */
  keypoint(name: string): KeypointSeries | undefined {
    return this.series.get(name);
  }

  /** `frame` clamped to the file's rows, as the Viewer has always read it. */
  clampFrame(frame: number): number {
    return Math.min(Math.max(frame, 0), this.frameCount - 1);
  }
}

function keypointOfColumn(key: string): string | null {
  try {
    return Pair.fromMapKey<string, string>(key).first;
  } catch {
    return null;
  }
}
