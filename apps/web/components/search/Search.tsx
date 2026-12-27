import { useTranslation } from 'next-i18next';
import { useRouter } from 'next/router';
import { useCallback, useEffect, useRef, useState } from 'react';
import useSWR from 'swr';
import { Balance } from '@/components/credits/Balance';
import { Button } from '@/components/ui/button';
import { PageState } from '@/components/ui/page-state';
import { toast } from '@/components/ui/toast';
import { RequestError, textOf } from '@/lib/admin/request';
import type { Contact } from '@/lib/money/api';
import {
  type SearchResult,
  type View,
  countAll,
  findRows,
  listFields,
  listViews,
} from '@/lib/search/api';
import {
  type Entity,
  type Node,
  type Rule,
  type SearchState,
  entityOfView,
  fromView,
  isRule,
  nextSort,
  requestColumns,
  startState,
  toFilters,
} from '@/lib/search/state';
import { ColumnDialog } from './ColumnDialog';
import { ExportDialog } from './ExportDialog';
import { FilterEditor } from './FilterEditor';
import { FilterTokens } from './FilterTokens';
import { Pager } from './Pager';
import { ResultTable } from './ResultTable';
import { RevealDialog } from './RevealDialog';
import { SentenceBox } from './SentenceBox';
import { Views } from './Views';

const isExpired = (error: unknown) =>
  error instanceof RequestError && error.code === 'search_expired';

// One reveal has 100 records at most.
const MOST_SELECTED = 100;

/** The search of one team. */
export const Search = ({ teamId }: { teamId: string }) => {
  const { t, i18n } = useTranslation('common');
  const router = useRouter();
  const [state, setState] = useState<SearchState>(() => startState('person'));
  /** Filters from a sentence. The search uses them only after the user agrees. */
  const [draft, setDraft] = useState<Node[] | null>(null);
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState<number | 'new' | null>(null);
  const [choosing, setChoosing] = useState(false);
  const [compact, setCompact] = useState(false);
  const [view, setView] = useState<View | null>(null);
  const [missing, setMissing] = useState<string[]>([]);
  const [exact, setExact] = useState<{ query: string; total: number }>();
  // The selection stays when the page or the columns change, but not for a new search.
  const [chosen, setChosen] = useState<{ query: string; ids: string[] }>({
    query: '',
    ids: [],
  });
  const [revealed, setRevealed] = useState<
    Record<string, Record<string, Contact>>
  >({});
  const [asking, setAsking] = useState<'reveal' | 'export' | null>(null);
  const { entity, filters, columns, sort, size } = state;

  const {
    data: fields,
    error: fieldError,
    mutate: loadFields,
  } = useSWR(['search-fields', teamId, entity], () =>
    listFields(teamId, entity)
  );

  // The first page gives the cursor. The other pages of the same search use it.
  const query = JSON.stringify([entity, filters, sort, size]);
  const cursor = useRef({ query: '', value: '' });
  const selected = chosen.query === query ? chosen.ids : [];
  const wanted = fields ? requestColumns(columns, fields) : [];
  const { data, error, isValidating, mutate } = useSWR(
    fields ? ['search-rows', teamId, query, wanted.join(), page] : null,
    async (): Promise<SearchResult & { entity: Entity }> => {
      const find = async (value: string | null) => {
        const result = await findRows(teamId, entity, {
          filters: toFilters(filters),
          columns: wanted,
          sort,
          size,
          page,
          cursor: value,
        });
        cursor.current = { query, value: result.cursor };
        return { ...result, entity };
      };
      const present =
        page > 1 && cursor.current.query === query
          ? cursor.current.value
          : null;
      try {
        return await find(present);
      } catch (problem) {
        // The page was open for a long time. A new search gives new places to the rows.
        if (!isExpired(problem)) throw problem;
        return find(null);
      }
    },
    { keepPreviousData: true, shouldRetryOnError: false }
  );
  // The old rows stay during a change, but not the rows of the other kind.
  const result = !error && data?.entity === entity ? data : undefined;

  const change = (more: Partial<SearchState>) => {
    setState((old) => ({ ...old, ...more }));
    setPage(1);
  };
  const shownFilters = draft ?? filters;
  const setFilters = (next: Node[]) =>
    draft ? setDraft(next) : change({ filters: next });

  const setAddress = useCallback(
    (id?: string) => {
      const { slug } = router.query;
      void router.replace(
        { pathname: router.pathname, query: { slug, ...(id && { view: id }) } },
        undefined,
        { shallow: true }
      );
    },
    [router]
  );

  const open = useCallback(
    async (next: View) => {
      try {
        const kind = entityOfView(next.filters);
        const found = fromView(next, await listFields(teamId, kind));
        setState(found.state);
        setMissing(found.missing);
        setDraft(null);
        setPage(1);
        setView(next);
        setAddress(next.id);
      } catch (problem) {
        toast.error(textOf(problem));
      }
    },
    [teamId, setAddress]
  );

  // The address can have a view, so a person can send it to a colleague.
  const first = useRef(true);
  useEffect(() => {
    if (!router.isReady || !first.current) return;
    first.current = false;
    const { view: id } = router.query;
    if (typeof id !== 'string') return;
    listViews(teamId)
      .then((views) => {
        const found = views.find((item) => item.id === id);
        if (found) return open(found);
        toast.error(t('search-view-gone'));
        setAddress();
      })
      .catch((problem) => toast.error(textOf(problem)));
  }, [router, teamId, open, setAddress, t]);

  const select = (next: Entity) => {
    if (next === entity) return;
    setState({ ...startState(next), size });
    setDraft(null);
    setMissing([]);
    setView(null);
    setPage(1);
    setAddress();
  };

  const count = async () => {
    try {
      const { total } = await countAll(teamId, entity, toFilters(filters));
      setExact({ query, total });
    } catch (problem) {
      toast.error(textOf(problem));
    }
  };

  const saveRule = (rule: Rule) => {
    setFilters(
      editing === 'new'
        ? [...shownFilters, rule]
        : shownFilters.map((node, index) => (index === editing ? rule : node))
    );
    setEditing(null);
  };

  if (fieldError)
    return (
      <PageState
        kind="error"
        title={t('search-failed')}
        description={textOf(fieldError)}
        action={
          <Button onClick={() => loadFields()}>{t('search-retry')}</Button>
        }
      />
    );

  const known = exact?.query === query ? exact.total : undefined;
  const total = known ?? result?.total ?? 0;
  const isExact = known !== undefined || !!result?.exact;
  const number = `${total.toLocaleString(i18n.language)}${isExact ? '' : '+'}`;
  const edited =
    typeof editing === 'number' ? shownFilters[editing] : undefined;

  return (
    <div className="grid min-w-0 gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="mr-auto text-xl font-semibold">{t('search')}</h1>
        <div
          role="group"
          aria-label={t('search-kind')}
          className="flex rounded-[7px] border border-ln p-0.5"
        >
          {(['person', 'company'] as const).map((kind) => (
            <button
              key={kind}
              type="button"
              aria-pressed={entity === kind}
              onClick={() => select(kind)}
              className="rounded-[5px] px-3 py-1 text-mut hover:text-ink aria-pressed:bg-p2 aria-pressed:font-semibold aria-pressed:text-ink"
            >
              {kind === 'person' ? t('search-people') : t('search-companies')}
            </button>
          ))}
        </div>
        <Balance teamId={teamId} />
        <Views
          teamId={teamId}
          state={state}
          current={view}
          onOpen={open}
          onCurrent={(next) => {
            setView(next);
            setAddress(next?.id);
          }}
        />
      </div>
      <SentenceBox
        key={entity}
        teamId={teamId}
        entity={entity}
        onFilters={setDraft}
      />
      <FilterTokens
        filters={shownFilters}
        fields={fields ?? []}
        onEdit={setEditing}
        onRemove={(index) =>
          setFilters(shownFilters.filter((_, i) => i !== index))
        }
        onAdd={() => setEditing('new')}
        onClear={() => setFilters([])}
      />
      {draft && (
        <div className="flex flex-wrap items-center gap-2 rounded-[7px] border border-act px-3 py-2">
          <p role="status" className="mr-auto">
            {t('search-check-filters')}
          </p>
          <Button onClick={() => setDraft(null)}>{t('cancel')}</Button>
          <Button
            variant="primary"
            onClick={() => {
              change({ filters: draft });
              setDraft(null);
            }}
          >
            {t('search-show-results')}
          </Button>
        </div>
      )}
      {missing.length > 0 && (
        <p role="status" className="rounded-[7px] border border-warn px-3 py-2">
          {t('search-view-missing', { fields: missing.join(', ') })}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <p role="status" className="mr-auto text-lg font-semibold tabular-nums">
          {result &&
            (entity === 'person'
              ? t('search-count-people', { number })
              : t('search-count-companies', { number }))}
        </p>
        {result && !isExact && (
          <Button variant="ghost" onClick={count}>
            {t('search-count-all')}
          </Button>
        )}
        <Button
          disabled={selected.length === 0}
          onClick={() => setAsking('reveal')}
        >
          {t('reveal')}
          {selected.length > 0 && ` (${selected.length})`}
        </Button>
        <Button
          disabled={!result || result.total === 0}
          onClick={() => setAsking('export')}
        >
          {t('export')}
          {selected.length > 0 && ` (${selected.length})`}
        </Button>
        <Button
          aria-pressed={compact}
          onClick={() => setCompact((old) => !old)}
        >
          {t('search-compact')}
        </Button>
        <Button onClick={() => setChoosing(true)}>{t('search-columns')}</Button>
      </div>
      {error ? (
        <PageState
          kind="error"
          title={t('search-failed')}
          description={textOf(error)}
          action={<Button onClick={() => mutate()}>{t('search-retry')}</Button>}
        />
      ) : (
        <>
          <ResultTable
            label={
              entity === 'person' ? t('search-people') : t('search-companies')
            }
            columns={columns}
            fields={fields ?? []}
            rows={result?.rows ?? []}
            sort={sort}
            onSort={(field) => change({ sort: nextSort(sort, field) })}
            compact={compact}
            selected={selected}
            onSelect={(ids) => {
              if (ids.length > MOST_SELECTED)
                toast.error(t('select-limit', { number: MOST_SELECTED }));
              setChosen({ query, ids: ids.slice(0, MOST_SELECTED) });
            }}
            revealed={revealed}
            loading={isValidating || !result}
            empty={
              <PageState
                kind="empty"
                title={t('search-empty')}
                description={t('search-empty-hint')}
              />
            }
          />
          {result && (
            <Pager
              page={page}
              size={size}
              total={result.total}
              onPage={setPage}
              onSize={(next) => change({ size: next })}
            />
          )}
        </>
      )}
      <FilterEditor
        teamId={teamId}
        entity={entity}
        fields={fields ?? []}
        open={editing !== null}
        rule={edited && isRule(edited) ? edited : undefined}
        others={shownFilters.filter((_, index) => index !== editing)}
        onSave={saveRule}
        onClose={() => setEditing(null)}
      />
      <RevealDialog
        open={asking === 'reveal'}
        onClose={() => setAsking(null)}
        teamId={teamId}
        entity={entity}
        ids={selected}
        fields={fields ?? []}
        onRevealed={(found) =>
          setRevealed((old) => {
            const next = { ...old };
            for (const { id, requested_ids, contacts } of found)
              for (const one of [id, ...requested_ids])
                next[one] = { ...next[one], ...contacts };
            return next;
          })
        }
      />
      <ExportDialog
        open={asking === 'export'}
        onClose={() => setAsking(null)}
        teamId={teamId}
        state={state}
        fields={fields ?? []}
        ids={selected}
        total={result?.total ?? 0}
      />
      <ColumnDialog
        open={choosing}
        onClose={() => setChoosing(false)}
        fields={fields ?? []}
        columns={columns}
        // The rows stay the same, so the page number stays too.
        onChange={(next) => setState((old) => ({ ...old, columns: next }))}
      />
    </div>
  );
};
