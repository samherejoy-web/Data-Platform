import { useTranslation } from 'next-i18next';
import { useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Field } from '@/components/ui/field';
import { Select } from '@/components/ui/input';
import {
  type Entity,
  type Filters,
  MAX_LEVELS,
  type Node,
  type SearchField,
  isRule,
} from '@/lib/search/state';
import { FilterEditor } from './FilterEditor';
import { FilterTokens } from './FilterTokens';
import { InlineCard } from './InlineCard';

type Props = {
  teamId: string;
  entity: Entity;
  fields: SearchField[];
  /** The group to change. Without it, the editor adds a group. */
  group?: Filters;
  /** The filters of the page are level 1. */
  level: number;
  onSave: (group: Filters) => void;
  onClose: () => void;
};

const Form = ({
  teamId,
  entity,
  fields,
  group,
  level,
  onSave,
  onClose,
}: Props) => {
  const { t } = useTranslation('common');
  const addButton = useRef<HTMLButtonElement>(null);
  const [how, setHow] = useState<'any' | 'all'>(
    group?.all?.length ? 'all' : 'any'
  );
  const [nodes, setNodes] = useState<Node[]>(
    (group?.any?.length ? group.any : group?.all) ?? []
  );
  const [editing, setEditing] = useState<number | 'new' | 'group' | null>(null);
  const [problem, setProblem] = useState('');
  const edited = typeof editing === 'number' ? nodes[editing] : undefined;

  const save = (node: Node) => {
    setNodes(
      typeof editing === 'number'
        ? nodes.map((old, index) => (index === editing ? node : old))
        : [...nodes, node]
    );
    setEditing(null);
    setProblem('');
  };

  const buttons = (
    <>
      {problem && (
        <p role="alert" className="text-no">
          {problem}
        </p>
      )}
      <div className="flex flex-wrap justify-end gap-2">
        <Button onClick={onClose}>{t('cancel')}</Button>
        <Button
          variant="primary"
          onClick={() =>
            nodes.length
              ? onSave({ [how]: nodes })
              : setProblem(t('group-empty'))
          }
        >
          {t('group-apply')}
        </Button>
      </div>
    </>
  );

  return (
    <div className="grid grid-cols-1 gap-4">
      <Field label={t('group-match')}>
        {(props) => (
          <Select
            {...props}
            value={how}
            onChange={(event) => setHow(event.target.value as 'any' | 'all')}
          >
            <option value="any">{t('group-any')}</option>
            <option value="all">{t('group-all')}</option>
          </Select>
        )}
      </Field>
      <FilterTokens
        addButton={addButton}
        label={t('group-filters')}
        teamId={teamId}
        filters={nodes}
        fields={fields}
        onEdit={setEditing}
        onRemove={(index) => setNodes(nodes.filter((_, i) => i !== index))}
        onAdd={() => setEditing('new')}
        onAddGroup={level < MAX_LEVELS ? () => setEditing('group') : undefined}
      />
      {(editing === 'new' || (edited && isRule(edited))) && (
        <FilterEditor
          key={String(editing)}
          teamId={teamId}
          entity={entity}
          fields={fields}
          rule={edited && isRule(edited) ? edited : undefined}
          onSave={save}
          onClose={() => setEditing(null)}
        />
      )}
      {level < MAX_LEVELS &&
        (editing === 'group' || (edited && !isRule(edited))) && (
          <GroupEditor
            key={String(editing)}
            teamId={teamId}
            entity={entity}
            fields={fields}
            group={edited && !isRule(edited) ? edited : undefined}
            level={level + 1}
            onSave={save}
            onClose={() => setEditing(null)}
          />
        )}
      {buttons}
    </div>
  );
};

/** A group of filters. A group can have groups in it, up to the limit of the service. */
export const GroupEditor = (props: Props) => {
  const { t } = useTranslation('common');
  return (
    <InlineCard
      title={props.group ? t('group-edit') : t('search-add-group')}
      onClose={props.onClose}
    >
      <Form {...props} />
    </InlineCard>
  );
};
