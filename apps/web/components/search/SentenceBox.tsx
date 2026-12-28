import { useTranslation } from 'next-i18next';
import { type FormEvent, useEffect, useRef, useState } from 'react';
import { Alert } from '@/components/shared';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { textOf } from '@/lib/admin/request';
import { readSentence } from '@/lib/search/api';
import { type Entity, type Node, fromFilters } from '@/lib/search/state';

/** Changes a sentence into filters. It does not search. */
export const SentenceBox = ({
  teamId,
  entity,
  basis,
  onFilters,
}: {
  teamId: string;
  entity: Entity;
  /** The present filters as text. If it changes, an answer that is on its way has no use. */
  basis: string;
  onFilters: (filters: Node[]) => void;
}) => {
  const { t } = useTranslation('common');
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [rest, setRest] = useState<string[]>([]);
  const [problem, setProblem] = useState('');
  const present = useRef<string | null>(null);
  useEffect(() => {
    present.current = basis;
    return () => {
      present.current = null;
    };
  }, [basis]);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (busy || !text.trim()) return;
    setBusy(true);
    setProblem('');
    setRest([]);
    try {
      const found = await readSentence(teamId, entity, text.trim());
      if (present.current !== basis) return setProblem(t('search-too-late'));
      setRest(found.rest);
      const filters = fromFilters(found.filters);
      if (filters.length) onFilters(filters);
      else setProblem(t('search-no-filters'));
    } catch (error) {
      setProblem(textOf(error));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="grid gap-2">
      <form onSubmit={submit} className="flex flex-wrap gap-2">
        <Input
          aria-label={t('search-sentence')}
          placeholder={t('search-sentence-example')}
          value={text}
          maxLength={500}
          onChange={(event) => setText(event.target.value)}
          className="min-w-0 flex-1 basis-56 text-base"
        />
        <Button type="submit" variant="primary" busy={busy}>
          {t('search-set-filters')}
        </Button>
      </form>
      <p role="status" className="text-sm text-mut empty:sr-only">
        {rest.length > 0 && t('search-not-used', { words: rest.join(', ') })}
      </p>
      {problem && <Alert status="error">{problem}</Alert>}
    </div>
  );
};
