import { useTranslation } from 'next-i18next';
import { useState } from 'react';
import { Field } from '@/components/ui/field';
import { Select } from '@/components/ui/input';
import {
  ANYWHERE,
  CENTRE,
  COMPANY,
  type Entity,
  type Rule,
  type SearchField,
  TREE,
} from '@/lib/search/state';
import { InlineCard } from './InlineCard';
import { RuleForm } from './RuleForm';
import { groupsOf } from './text';

/** Adds or changes one filter of a group. The filter panel does this for the page. */
export const FilterEditor = ({
  teamId,
  entity,
  fields,
  rule,
  onSave,
  onClose,
}: {
  teamId: string;
  entity: Entity;
  fields: SearchField[];
  /** The filter to change. Without it, the editor adds a filter. */
  rule?: Rule;
  onSave: (rule: Rule) => void;
  onClose: () => void;
}) => {
  const { t } = useTranslation('common');
  const [key, setKey] = useState(rule?.field ?? '');
  return (
    <InlineCard
      title={rule ? t('search-edit-filter') : t('search-add-filter')}
      onClose={onClose}
    >
      <Field label={t('search-field')}>
        {(props) => (
          <Select
            {...props}
            value={key}
            onChange={(event) => setKey(event.target.value)}
          >
            <option value="">{t('search-select-field')}</option>
            <option value={ANYWHERE}>{t('search-anywhere')}</option>
            <option value={CENTRE}>{t('filter-centre')}</option>
            {/* These come from the details of a company, so only an edit shows them. */}
            {(key === COMPANY || key === TREE) && (
              <option value={key}>
                {key === TREE ? t('filter-company-tree') : t('filter-company')}
              </option>
            )}
            {groupsOf(fields.filter(({ operators }) => operators.length)).map(
              ([group, items]) => (
                <optgroup key={group} label={group}>
                  {items.map((item) => (
                    <option key={item.key} value={item.key}>
                      {item.label}
                    </option>
                  ))}
                </optgroup>
              )
            )}
          </Select>
        )}
      </Field>
      {key && (
        <RuleForm
          key={key}
          teamId={teamId}
          entity={entity}
          name={key}
          field={fields.find((item) => item.key === key)}
          rule={rule?.field === key ? rule : undefined}
          // The counts of a value are for all records, because the group is not complete yet.
          others={[]}
          onSave={onSave}
          onCancel={onClose}
        />
      )}
    </InlineCard>
  );
};
