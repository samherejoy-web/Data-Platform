/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import { useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { type ChainEnd, type ChainPart, checkChain } from '@/lib/admin/chain';
import { showNumber } from '@/lib/admin/format';
import { core, textOf } from '@/lib/admin/request';

const WAIT_MS = 1500;

const textOfEnd = (end: ChainEnd) => {
  const checked = `${showNumber(end.checked)} rows checked.`;
  switch (end.state) {
    case 'complete':
      return `The log is complete. ${checked} This check cannot find rows that are missing at the end of the log.`;
    case 'stopped':
      return `You stopped the check. ${checked} There is no result for the full log.`;
    case 'shorter':
      return `The check failed. The log is shorter than before. ${checked}`;
    case 'broken':
      return end.badId === null
        ? `The check failed. ${checked}`
        : `The check failed at row ${end.badId}. ${checked}`;
  }
};

/** Checks the full audit log, one part after the other. */
export const Chain = () => {
  const [text, setText] = useState('Not checked on this page yet.');
  const [tone, setTone] = useState('');
  const [running, setRunning] = useState(false);
  const stopped = useRef(false);
  const button = useRef<HTMLButtonElement>(null);
  // A person who leaves the page needs no more parts.
  useEffect(
    () => () => {
      stopped.current = true;
    },
    []
  );

  const check = async () => {
    stopped.current = false;
    setRunning(true);
    setTone('');
    setText('The check started.');
    try {
      const end = await checkChain({
        read: (after) => core<ChainPart>(`/audit/chain?after=${after}`),
        wait: () => new Promise((resolve) => setTimeout(resolve, WAIT_MS)),
        stopped: () => stopped.current,
        onProgress: (checked, waiting) =>
          setText(
            `${showNumber(checked)} rows checked until now.` +
              (waiting ? ' A different check runs, so this one waits.' : '')
          ),
      });
      setText(textOfEnd(end));
      if (end.state === 'complete') setTone('text-ok');
      else if (end.state !== 'stopped') setTone('text-no');
    } catch (error) {
      setText(`The check has no result. ${textOf(error)}`);
      setTone('text-no');
    } finally {
      setRunning(false);
    }
  };

  return (
    <Card
      title="Check of the log"
      description="Each row has a code from the row before it. The check finds rows that somebody changed or removed."
    >
      <p
        role="status"
        data-testid="chain-result"
        className={`mb-3.5 ${tone}`.trim()}
      >
        {text}
      </p>
      <div className="flex flex-wrap gap-2">
        <Button ref={button} busy={running} onClick={() => void check()}>
          Check the log
        </Button>
        {running && (
          <Button
            onClick={() => {
              stopped.current = true;
              // This button goes away.
              button.current?.focus();
            }}
          >
            Stop
          </Button>
        )}
      </div>
    </Card>
  );
};
