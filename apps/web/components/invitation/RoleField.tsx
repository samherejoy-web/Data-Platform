import { Field } from '@/components/ui/field';
import { Select } from '@/components/ui/input';
import useGivableRoles from 'hooks/useGivableRoles';
import { useTranslation } from 'next-i18next';
import type { ChangeEventHandler } from 'react';

/** The role for a new member. It shows only the roles that the user can give. */
const RoleField = ({
  slug,
  value,
  onChange,
}: {
  slug: string;
  value: string;
  onChange: ChangeEventHandler<HTMLSelectElement>;
}) => {
  const { t } = useTranslation('common');
  const roles = useGivableRoles(slug);

  return (
    <Field label={t('role')}>
      {(props) => (
        <Select {...props} name="role" value={value} onChange={onChange}>
          {roles.map(({ id, name }) => (
            <option value={id} key={id}>
              {name}
            </option>
          ))}
        </Select>
      )}
    </Field>
  );
};

export default RoleField;
