import { ChevronDownIcon } from '@heroicons/react/24/outline';
import { useTranslation } from 'next-i18next';
import { useRouter } from 'next/router';
import {
  type ReactNode,
  useCallback,
  useEffect,
  useRef,
  useState,
} from 'react';
import cn from 'classnames';
import useSWR from 'swr';
import { Balance } from '@/components/credits/Balance';
import { Button } from '@/components/ui/button';
import { PageState } from '@/components/ui/page-state';
import { toast } from '@/components/ui/toast';
import { textOf } from '@/lib/admin/request';
import type { Contact } from '@/lib/money/api';
import {
  type SearchResult,
  type SearchRow,
  type View,
  countAll,
  findRows,
  listFields,
  listViews,
} from '@/lib/search/api';
import { SearchCursor } from '@/lib/search/cursor';
import {
  COMPANY,
  type Entity,
  type Node,
  type SearchState,
  TREE,
  entityOfView,
  fromView,
  isRule,
  nextSort,
  pageCount,
  requestColumns,
  startState,
  toFilters,
} from '@/lib/search/state';
import { ColumnDialog } from './ColumnDialog';
import { DetailsPanel } from './DetailsPanel';
import { ExportDialog } from './ExportDialog';
import { FilterPanel, type FilterTarget } from './FilterPanel';
import { FilterTokens } from './FilterTokens';
import { GroupEditor } from './GroupEditor';
import { Pager } from './Pager';
import { ResultTable } from './ResultTable';
import { RevealDialog } from './RevealDialog';
import { SentenceBox } from './SentenceBox';
import { Views } from './Views';

// One reveal has 100 records at most.
const MOST_SELECTED = 100;

const NO_FILTERS: Node[] = [];

/** The search of one team. */
export const Search = ({
  teamId,
  title,
  intro,
  base = NO_FILTERS,
  start = 'person',
  readOnly = false,
}: {
  teamId: string;
  title?: string;
  /** Text and controls above the search. */
  intro?: ReactNode;
  /** Filters of the page itself. The person cannot remove them here. */
  base?: Node[];
  start?: Entity;
  /** For staff in a view: no button that takes credits. */
  readOnly?: boolean;
}) => {
  const { t, i18n } = useTranslation('common');
  // These get the focus when a button of the filters goes away.
  const addButton = useRef<HTMLButtonElement>(null);
  const countText = useRef<HTMLParagraphElement>(null);
  const router = useRouter();
  const [state, setState] = useState<SearchState>(() => startState(start));
  /** Filters from a sentence. The search uses them only after the user agrees. */
  const [draft, setDraft] = useState<Node[] | null>(null);
  const [page, setPage] = useState(1);
  const [editing, setEditing] = useState<number | 'group' | null>(null);
  /** Null until the browser runs: then a wide screen shows the panel, and a phone does not. */
  const [panel, setPanel] = useState<boolean | null>(null);
  const [target, setTarget] = useState<FilterTarget>();
  useEffect(() => {
    setPanel(window.matchMedia('(min-width: 1024px)').matches);
  }, []);
  const [details, setDetails] = useState<SearchRow | null>(null);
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
  const [cursor, setCursor] = useState(() => new SearchCursor());
  const { entity, columns, sort, size } = state;
  const filters = [...base, ...state.filters];
  const isOwnPage = title !== undefined;

  // A view that is on its way must not replace something that the person did later.
  const turn = useRef(0);
  const startSearch = useCallback((next: SearchState) => {
    turn.current += 1;
    setState(next);
    setPage(1);
    setCursor(new SearchCursor());
  }, []);

  const {
    data: fields,
    error: fieldError,
    mutate: loadFields,
  } = useSWR(['search-fields', teamId, entity], () =>
    listFields(teamId, entity)
  );

  const query = JSON.stringify([entity, filters, sort, size]);
  const selected = chosen.query === query ? chosen.ids : [];
  const wanted = fields ? requestColumns(columns, fields) : [];
  const { data, error, isValidating, mutate } = useSWR(
    fields ? ['search-rows', teamId, cursor.id, wanted.join(), page] : null,
    async (): Promise<SearchResult & { entity: Entity; page: number }> => {
      const found = await cursor.run((value) =>
        findRows(teamId, entity, {
          filters: toFilters(filters),
          columns: wanted,
          sort,
          size,
          page,
          cursor: value,
        })
      );
      return { ...found, entity, page };
    },
    { keepPreviousData: true, shouldRetryOnError: false }
  );
  // The old rows stay during a change, but not the rows of the other kind.
  const result = !error && data?.entity === entity ? data : undefined;

  // The search started again after a long time, and now it has fewer pages.
  const last = result?.page === page ? pageCount(result.total, size) : page;
  useEffect(() => {
    if (page > last) setPage(last);
  }, [page, last]);

  const change = (more: Partial<SearchState>) =>
    startSearch({ ...state, ...more });
  const shownFilters = draft ?? state.filters;
  const setFilters = (next: Node[]) => {
    // An open group keeps its place when a different filter goes away.
    if (typeof editing === 'number') {
      const place = next.indexOf(shownFilters[editing]);
      setEditing(place < 0 ? null : place);
    }
    if (draft) setDraft(next);
    else change({ filters: next });
  };
  const openFilter = (key?: string) => {
    setPanel(true);
    setTarget({ key });
  };

  const setAddress = useCallback(
    (id?: string) => {
      // The other values are the team or the customer of this page.
      const query = { ...router.query };
      delete query.view;
      void router.replace(
        {
          pathname: router.pathname,
          query: { ...query, ...(id && { view: id }) },
        },
        undefined,
        { shallow: true }
      );
    },
    [router]
  );

  const open = useCallback(
    async (next: View) => {
      const mine = ++turn.current;
      try {
        const kind = entityOfView(next.filters);
        const usable = await listFields(teamId, kind);
        if (turn.current !== mine) return;
        const found = fromView(next, usable);
        startSearch(found.state);
        setMissing(found.missing);
        setDraft(null);
        // An open dialog has the number of a filter that is not there now.
        setEditing(null);
        setView(next);
        setAddress(next.id);
      } catch (problem) {
        if (turn.current === mine) toast.error(textOf(problem));
      }
    },
    [teamId, setAddress, startSearch]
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
    startSearch({ ...startState(next), size });
    setDraft(null);
    setMissing([]);
    setView(null);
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

  const saveGroup = (group: Node) => {
    setFilters(
      editing === 'group'
        ? [...shownFilters, group]
        : shownFilters.map((node, index) => (index === editing ? group : node))
    );
    setEditing(null);
  };

  // The filters and an open dialog stay when only a later load fails.
  if (fieldError && !fields)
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
    <div className="grid min-w-0 grid-cols-1 gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="mr-auto text-xl font-semibold">
          {title ?? t('search')}
        </h1>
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
        {!isOwnPage && (
          <Views
            teamId={teamId}
            // A view has the filters that the page shows, also before their search.
            state={{ ...state, filters: shownFilters }}
            current={view}
            onOpen={open}
            onCurrent={(next) => {
              setView(next);
              setAddress(next?.id);
            }}
          />
        )}
      </div>
      {intro}
      <SentenceBox
        key={entity}
        teamId={teamId}
        entity={entity}
        basis={
          editing === null
            ? JSON.stringify([view?.id, shownFilters])
            : 'An editor changes a group.'
        }
        onFilters={setDraft}
      />
      <div className="flex flex-wrap items-start gap-2">
        <Button
          aria-expanded={panel ?? undefined}
          aria-controls="filter-panel"
          onClick={() => setPanel(!panel)}
        >
          <ChevronDownIcon
            aria-hidden="true"
            className={cn('size-4', panel && 'rotate-180')}
          />
          {panel === false || panel === null
            ? t('filters-show')
            : t('filters-hide')}
        </Button>
        <FilterTokens
          addButton={addButton}
          teamId={teamId}
          filters={shownFilters}
          fields={fields ?? []}
          onEdit={(index) => {
            const node = shownFilters[index];
            if (isRule(node)) openFilter(node.field);
            else setEditing(index);
          }}
          onRemove={(index) =>
            setFilters(shownFilters.filter((_, i) => i !== index))
          }
          onAdd={() => openFilter()}
          onAddGroup={() => setEditing('group')}
          onClear={() => setFilters([])}
        />
      </div>
      {(editing === 'group' || (edited && !isRule(edited))) && (
        <GroupEditor
          key={String(editing)}
          teamId={teamId}
          entity={entity}
          fields={fields ?? []}
          group={edited && !isRule(edited) ? edited : undefined}
          level={2}
          onSave={saveGroup}
          onClose={() => setEditing(null)}
        />
      )}
      {/* A screen reader reads only a change of a status that was there before. */}
      <div
        className={
          draft
            ? 'flex flex-wrap items-center gap-2 rounded-[7px] border border-act px-3 py-2'
            : 'sr-only'
        }
      >
        <p role="status" className="mr-auto">
          {draft && t('search-check-filters')}
        </p>
        {draft && (
          <>
            <Button
              onClick={() => {
                setDraft(null);
                addButton.current?.focus();
              }}
            >
              {t('cancel')}
            </Button>
            <Button
              variant="primary"
              onClick={() => {
                change({ filters: draft });
                setDraft(null);
                countText.current?.focus();
              }}
            >
              {t('search-show-results')}
            </Button>
          </>
        )}
      </div>
      <div className="grid grid-cols-1 gap-4">
        <section
          id="filter-panel"
          aria-label={t('filters-panel')}
          className={cn(
            'min-w-0 rounded-[10px] border border-ln bg-p1 p-3 lg:max-h-[50dvh] lg:overflow-y-auto',
            panel === null && 'max-lg:hidden',
            panel === false && 'hidden'
          )}
        >
          {fields && (
            <FilterPanel
              key={entity}
              teamId={teamId}
              entity={entity}
              fields={fields}
              base={base}
              filters={shownFilters}
              target={target}
              onChange={setFilters}
            />
          )}
          {/* On a phone, the panel has its full height, so the results are far below. */}
          <Button
            variant="primary"
            className="sticky bottom-3 mt-3 w-full lg:hidden"
            onClick={() => {
              setPanel(false);
              countText.current?.focus();
            }}
          >
            {t('filters-see')}
          </Button>
        </section>
        <div className="grid min-w-0 grid-cols-1 gap-4">
          <p
            role="status"
            className="rounded-[7px] border border-warn px-3 py-2 empty:sr-only"
          >
            {missing.length > 0 &&
              t('search-view-missing', { fields: missing.join(', ') })}
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <p
              ref={countText}
              tabIndex={-1}
              role="status"
              className="mr-auto text-lg font-semibold tabular-nums"
            >
              {result &&
                (entity === 'person'
                  ? t('search-count-people', { number, count: total })
                  : t('search-count-companies', { number, count: total }))}
            </p>
            {result && !isExact && (
              <Button variant="ghost" onClick={count}>
                {t('search-count-all')}
              </Button>
            )}
            {!readOnly && (
              <>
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
              </>
            )}
            <Button
              aria-pressed={compact}
              onClick={() => setCompact((old) => !old)}
            >
              {t('search-compact')}
            </Button>
            <Button onClick={() => setChoosing(true)}>
              {t('search-columns')}
            </Button>
          </div>
          {error ? (
            <PageState
              kind="error"
              title={t('search-failed')}
              description={textOf(error)}
              action={
                <Button onClick={() => mutate()}>{t('search-retry')}</Button>
              }
            />
          ) : (
            <>
              <ResultTable
                label={
                  entity === 'person'
                    ? t('search-people')
                    : t('search-companies')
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
                onOpen={setDetails}
                loading={isValidating || !result || page > last}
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
        </div>
      </div>
      <DetailsPanel
        teamId={teamId}
        entity={entity}
        row={details}
        fields={fields ?? []}
        onClose={() => setDetails(null)}
        onFilter={(rule) => {
          setDetails(null);
          setDraft(null);
          setEditing(null);
          // A filter for a company replaces the last one.
          change({
            filters: [
              ...state.filters.filter(
                (node) => !isRule(node) || ![COMPANY, TREE].includes(node.field)
              ),
              rule,
            ],
          });
        }}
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
        state={{ ...state, filters }}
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
