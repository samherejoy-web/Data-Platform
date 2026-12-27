import { ChevronDownIcon } from '@heroicons/react/24/outline';
import { useTranslation } from 'next-i18next';
import { type FormEvent, useEffect, useRef, useState } from 'react';
import useSWR from 'swr';
import { Button } from '@/components/ui/button';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { Dialog } from '@/components/ui/dialog';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Field } from '@/components/ui/field';
import { Input } from '@/components/ui/input';
import { toast } from '@/components/ui/toast';
import { RequestError, isConflict, textOf } from '@/lib/admin/request';
import {
  type View,
  createView,
  deleteView,
  listViews,
  updateView,
} from '@/lib/search/api';
import { type SearchState, toView } from '@/lib/search/state';

const NameForm = ({
  onSave,
  onClose,
}: {
  onSave: (name: string) => Promise<unknown>;
  onClose: () => void;
}) => {
  const { t } = useTranslation('common');
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState('');
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (busy) return;
    if (!name.trim()) return setProblem(t('search-name-needed'));
    setBusy(true);
    try {
      await onSave(name.trim());
      onClose();
    } catch (error) {
      setProblem(textOf(error));
      setBusy(false);
    }
  };
  return (
    <form onSubmit={submit} noValidate className="grid gap-4">
      <Field label={t('name')} error={problem} required>
        {(props) => (
          <Input
            {...props}
            value={name}
            maxLength={80}
            onChange={(event) => {
              setName(event.target.value);
              setProblem('');
            }}
          />
        )}
      </Field>
      <div className="flex flex-wrap justify-end gap-2">
        <Button onClick={onClose}>{t('cancel')}</Button>
        <Button type="submit" variant="primary" busy={busy}>
          {t('search-save-view')}
        </Button>
      </div>
    </form>
  );
};

/** The saved views of the team. All members see the same views. */
export const Views = ({
  teamId,
  state,
  current,
  onOpen,
  onCurrent,
}: {
  teamId: string;
  state: SearchState;
  /** The view that is open now. */
  current: View | null;
  onOpen: (view: View) => void;
  /** After a save or a delete. It does not change the search. */
  onCurrent: (view: View | null) => void;
}) => {
  const { t } = useTranslation('common');
  const { data, error, mutate } = useSWR(['search-views', teamId], () =>
    listViews(teamId)
  );
  const [naming, setNaming] = useState(false);
  const [removing, setRemoving] = useState(false);

  // After a slow save, the person can have a different view open. That view must stay.
  const openId = useRef(current?.id);
  useEffect(() => {
    openId.current = current?.id;
  }, [current?.id]);
  const replace = (before: string | undefined, next: View | null) => {
    if (openId.current === before) onCurrent(next);
  };

  const save = async () => {
    if (!current) return;
    try {
      const saved = await updateView(teamId, current, toView(state));
      replace(current.id, saved);
      toast.success(t('search-view-saved'));
    } catch (problem) {
      toast.error(
        isConflict(problem) ? t('search-view-conflict') : textOf(problem)
      );
    }
    void mutate();
  };

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button className="max-w-60">
            <span className="truncate">
              {current?.name ?? t('search-views')}
            </span>
            <ChevronDownIcon className="size-4 shrink-0" aria-hidden="true" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent>
          <DropdownMenuLabel>
            {error
              ? t('search-views-failed')
              : data?.length
                ? t('search-views')
                : t('search-no-views')}
          </DropdownMenuLabel>
          {data?.map((view) => (
            <DropdownMenuItem key={view.id} onSelect={() => onOpen(view)}>
              <span className="max-w-72 truncate">{view.name}</span>
            </DropdownMenuItem>
          ))}
          <DropdownMenuSeparator />
          {current && (
            <DropdownMenuItem onSelect={save}>
              {t('search-update-view')}
            </DropdownMenuItem>
          )}
          <DropdownMenuItem onSelect={() => setNaming(true)}>
            {t('search-new-view')}
          </DropdownMenuItem>
          {current && (
            <DropdownMenuItem danger onSelect={() => setRemoving(true)}>
              {t('search-delete-view')}
            </DropdownMenuItem>
          )}
        </DropdownMenuContent>
      </DropdownMenu>
      <Dialog
        open={naming}
        onOpenChange={setNaming}
        title={t('search-new-view')}
        description={t('search-view-shared')}
        closeLabel={t('close')}
      >
        <NameForm
          onClose={() => setNaming(false)}
          onSave={async (name) => {
            const view = await createView(teamId, { name, ...toView(state) });
            replace(current?.id, view);
            toast.success(t('search-view-saved'));
            void mutate();
          }}
        />
      </Dialog>
      <ConfirmDialog
        open={removing}
        onOpenChange={setRemoving}
        title={t('search-delete-view')}
        description={t('search-delete-view-text', { name: current?.name })}
        confirmLabel={t('delete')}
        cancelLabel={t('cancel')}
        errorText={t('search-delete-failed')}
        danger
        onConfirm={async () => {
          if (!current) return;
          await deleteView(teamId, current.id).catch((problem) => {
            // A colleague deleted it first.
            if (!(problem instanceof RequestError) || problem.status !== 404)
              throw problem;
          });
          replace(current.id, null);
          void mutate();
        }}
      />
    </>
  );
};
