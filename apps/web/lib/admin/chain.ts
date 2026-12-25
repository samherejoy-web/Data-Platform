import { RequestError } from './request';

/** The answer for one part of the audit log. */
export type ChainPart = {
  ok: boolean;
  first_bad_id: number | null;
  checked: number;
  next_after: number | null;
};

export type ChainEnd =
  | { state: 'complete' | 'stopped' | 'shorter'; checked: number }
  | { state: 'broken'; checked: number; badId: number | null };

/**
 * Checks the log in parts, from its first row. One part says nothing about the rows before it, so
 * only a full series can give "complete".
 */
export const checkChain = async ({
  read,
  wait,
  stopped,
  onProgress,
}: {
  read: (after: number) => Promise<ChainPart>;
  /** The time before the same part goes again, because a different check runs. */
  wait: () => Promise<unknown>;
  stopped: () => boolean;
  onProgress: (checked: number, waiting: boolean) => void;
}): Promise<ChainEnd> => {
  let checked = 0;
  let after = 0;
  while (!stopped()) {
    let part: ChainPart;
    try {
      part = await read(after);
    } catch (error) {
      const code = error instanceof RequestError ? error.code : '';
      if (code === 'log_changed') return { state: 'shorter', checked };
      if (code !== 'check_running') throw error;
      onProgress(checked, true);
      await wait();
      continue;
    }
    checked += part.checked;
    if (!part.ok) return { state: 'broken', checked, badId: part.first_bad_id };
    if (part.next_after === null) return { state: 'complete', checked };
    after = part.next_after;
    onProgress(checked, false);
  }
  return { state: 'stopped', checked };
};
