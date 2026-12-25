import {
  ConfirmAction,
  InputWithCopyButton,
  InputWithLabel,
} from '@/components/shared';
import { Button } from '@/components/ui/button';
import { toast } from '@/components/ui/toast';
import { isValidDomain, maxLengthPolicies } from '@/lib/common';
import { availableRoles } from '@/lib/permissions';
import { send } from '@/lib/send';
import type { Team } from '@prisma/client';
import { useFormik } from 'formik';
import useInvitations from 'hooks/useInvitations';
import { useTranslation } from 'next-i18next';
import { useState } from 'react';
import * as Yup from 'yup';
import RoleField from './RoleField';

const whoCanJoin = (domains: string) =>
  domains
    ? `Anyone with an email address ending with ${domains} can use this link to join your team.`
    : 'Anyone can use this link to join your team.';

const InviteViaLink = ({ team }: { team: Team }) => {
  const [deleting, setDeleting] = useState(false);
  const { t } = useTranslation('common');
  const { invitations, mutateInvitation } = useInvitations({
    slug: team.slug,
    sentViaEmail: false,
  });

  const formik = useFormik({
    initialValues: {
      domains: '',
      role: availableRoles[0].id,
      sentViaEmail: false,
    },
    validationSchema: Yup.object().shape({
      domains: Yup.string()
        .nullable()
        .max(maxLengthPolicies.domains)
        .test(
          'domains',
          'Enter one or more valid domains, separated by commas.',
          (value) => !value || value.split(',').every(isValidDomain)
        ),
      role: Yup.string()
        .required(t('required-role'))
        .oneOf(availableRoles.map((r) => r.id)),
    }),
    onSubmit: async (values) => {
      try {
        await send('POST', `/api/teams/${team.slug}/invitations`, values);
        await mutateInvitation();
        toast.success(t('invitation-link-created'));
        formik.resetForm();
      } catch (error) {
        toast.error((error as Error).message);
      }
    },
  });

  const invitation = invitations?.[0];

  const deleteLink = async () => {
    await send(
      'DELETE',
      `/api/teams/${team.slug}/invitations?id=${invitation!.id}`
    );
    await mutateInvitation();
    toast.success(t('invitation-link-deleted'));
  };

  return (
    <div>
      {invitation ? (
        <>
          {invitation.url && (
            <InputWithCopyButton
              label={t('share-invitation-link')}
              value={invitation.url}
            />
          )}
          <p className="my-3 text-sm text-mut [overflow-wrap:anywhere]">
            {whoCanJoin(invitation.allowedDomains.join(', '))}
          </p>
          <Button variant="danger" onClick={() => setDeleting(true)}>
            {t('delete-link')}
          </Button>
        </>
      ) : (
        <form onSubmit={formik.handleSubmit} noValidate>
          <h3 className="mb-3 font-semibold">{t('invite-via-link')}</h3>
          <div className="space-y-3">
            <InputWithLabel
              label={t('allowed-domains')}
              name="domains"
              onChange={formik.handleChange}
              value={formik.values.domains}
              error={formik.errors.domains}
              hint={whoCanJoin(
                formik.errors.domains ? '' : formik.values.domains
              )}
              placeholder="Restrict domain: company.example"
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
            disabled={!formik.isValid}
          >
            {t('create-link')}
          </Button>
        </form>
      )}
      <ConfirmAction
        open={deleting}
        onOpenChange={setDeleting}
        onConfirm={deleteLink}
        title={t('delete-invitation-link')}
        description={t('delete-invitation-warning')}
        confirmLabel={t('delete')}
      />
    </div>
  );
};

export default InviteViaLink;
