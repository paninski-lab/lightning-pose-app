import { computed, Signal } from '@angular/core';
import { Point } from '@angular/cdk/drag-drop';
import * as dfd from 'danfojs';
import { Pair } from '../../utils/pair';

/**
 * One keypoint's predictions, indexed by frame. Float32 (about 7 significant
 * digits) is plenty for pixel coordinates and likelihoods, and halves the
 * memory of a long video's arrays.
 */
export interface KeypointSeries {
  x: Float32Array;
  y: Float32Array;
  /** `null` when the file has no likelihood column for this keypoint. */
  likelihood: Float32Array | null;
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
    const columnArray = (key: string): Float32Array | null => {
      const c = columns.indexOf(key);
      if (c < 0) return null;
      const out = new Float32Array(frameCount).fill(NaN);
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

  /**
   * `frame` clamped to the file's rows, as the Viewer has always read it;
   * -1 for a file with no rows, which reads as NaN.
   */
  clampFrame(frame: number): number {
    if (this.frameCount === 0) return -1;
    return Math.min(Math.max(frame, 0), this.frameCount - 1);
  }
}

/** The Viewer's per-frame signals for one keypoint of a predictions file. */
export interface KeypointFrameSignals {
  position: Signal<Point>;
  isVisible: Signal<boolean>;
  hoverText: Signal<string>;
}

/**
 * Position, visibility and hover text of `keypoint` at `frame`, read from
 * `lookup`. With no likelihood column the keypoint is always visible and
 * its hover text is its name. A frame or keypoint the file lacks reads as
 * NaN, which the overlay does not draw.
 */
export function keypointFrameSignals(
  lookup: PredictionLookup,
  keypoint: string,
  frame: Signal<number>,
  likelihoodThreshold: Signal<number>,
): KeypointFrameSignals {
  const series = lookup.keypoint(keypoint);
  const row = computed(() => lookup.clampFrame(frame()));
  const at = (values: Float32Array | undefined) => {
    const i = row();
    return values && i >= 0 ? values[i] : NaN;
  };
  return {
    position: computed(() => ({ x: at(series?.x), y: at(series?.y) })),
    isVisible: computed(() => {
      const likelihood = series?.likelihood;
      if (!likelihood) return true;
      return at(likelihood) >= likelihoodThreshold();
    }),
    hoverText: computed(() => {
      const likelihood = series?.likelihood;
      if (!likelihood) return keypoint;
      const value = at(likelihood);
      return Number.isNaN(value)
        ? keypoint
        : `${keypoint}: ${parseFloat(value.toFixed(3))}`;
    }),
  };
}

function keypointOfColumn(key: string): string | null {
  try {
    return Pair.fromMapKey<string, string>(key).first;
  } catch {
    return null;
  }
}
