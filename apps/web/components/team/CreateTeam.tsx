import { InputWithLabel } from '@/components/shared';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { toast } from '@/components/ui/toast';
import { maxLengthPolicies } from '@/lib/common';
import { send } from '@/lib/send';
import type { Team } from '@prisma/client';
import { useFormik } from 'formik';
import useTeams from 'hooks/useTeams';
import { useTranslation } from 'next-i18next';
import { useRouter } from 'next/router';
import * as Yup from 'yup';

const CreateTeam = ({
  visible,
  setVisible,
}: {
  visible: boolean;
  setVisible: (visible: boolean) => void;
}) => {
  const { t } = useTranslation('common');
  const { mutateTeams } = useTeams();
  const router = useRouter();

  const formik = useFormik({
    initialValues: { name: '' },
    validationSchema: Yup.object().shape({
      name: Yup.string().required().max(maxLengthPolicies.team),
    }),
    onSubmit: async (values) => {
      try {
        const team = await send<Team>('POST', '/api/teams', values);
        formik.resetForm();
        mutateTeams();
        setVisible(false);
        toast.success(t('team-created'));
        router.push(`/teams/${team.slug}/settings`);
      } catch (error) {
        toast.error((error as Error).message);
      }
    },
  });

  // This also removes `newTeam` from the address.
  const onClose = () => {
    setVisible(false);
    router.push('/teams');
  };

  return (
    <Dialog
      open={visible}
      onOpenChange={onClose}
      title={t('create-team')}
      description={t('members-of-a-team')}
    >
      <form onSubmit={formik.handleSubmit} noValidate>
        <InputWithLabel
          label={t('name')}
          name="name"
          onChange={formik.handleChange}
          value={formik.values.name}
          error={formik.touched.name ? formik.errors.name : undefined}
          placeholder={t('team-name')}
        />
        <div className="mt-5 flex flex-wrap justify-end gap-2">
          <Button onClick={onClose}>{t('close')}</Button>
          <Button
            type="submit"
            variant="primary"
            busy={formik.isSubmitting}
            disabled={!formik.dirty || !formik.isValid}
          >
            {t('create-team')}
          </Button>
        </div>
      </form>
    </Dialog>
  );
};

export default CreateTeam;
