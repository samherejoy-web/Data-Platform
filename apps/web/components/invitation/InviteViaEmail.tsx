import { InputWithLabel } from '@/components/shared';
import { Button } from '@/components/ui/button';
import { toast } from '@/components/ui/toast';
import { maxLengthPolicies } from '@/lib/common';
import { availableRoles } from '@/lib/permissions';
import { send } from '@/lib/send';
import type { Team } from '@prisma/client';
import { useFormik } from 'formik';
import useInvitations from 'hooks/useInvitations';
import { useTranslation } from 'next-i18next';
import * as Yup from 'yup';
import RoleField from './RoleField';

const InviteViaEmail = ({
  setVisible,
  team,
}: {
  team: Team;
  setVisible: (visible: boolean) => void;
}) => {
  const { t } = useTranslation('common');
  const { mutateInvitation } = useInvitations({
    slug: team.slug,
    sentViaEmail: true,
  });

  const formik = useFormik({
    initialValues: {
      email: '',
      role: availableRoles[0].id,
      sentViaEmail: true,
    },
    validationSchema: Yup.object().shape({
      email: Yup.string()
        .email()
        .max(maxLengthPolicies.email)
        .required(t('require-email')),
      role: Yup.string()
        .required(t('required-role'))
        .oneOf(availableRoles.map((r) => r.id)),
    }),
    onSubmit: async (values) => {
      try {
        await send('POST', `/api/teams/${team.slug}/invitations`, values);
        toast.success(t('invitation-sent'));
        mutateInvitation();
        setVisible(false);
        formik.resetForm();
      } catch (error) {
        toast.error((error as Error).message);
      }
    },
  });

  return (
    <form onSubmit={formik.handleSubmit} noValidate>
      <h3 className="mb-3 font-semibold">{t('invite-via-email')}</h3>
      <div className="space-y-3">
        <InputWithLabel
          label={t('email')}
          name="email"
          type="email"
          onChange={formik.handleChange}
          value={formik.values.email}
          error={formik.touched.email ? formik.errors.email : undefined}
          placeholder={t('email-placeholder')}
        />
        <RoleField
          slug={team.slug}
          value={formik.values.role}
          onChange={formik.handleChange}
        />
      </div>
      <Button
        type="submit"
        variant="primary"
        className="mt-4"
        busy={formik.isSubmitting}
        disabled={!formik.isValid || !formik.dirty}
      >
        {t('send-invite')}
      </Button>
    </form>
  );
};

export default InviteViaEmail;
