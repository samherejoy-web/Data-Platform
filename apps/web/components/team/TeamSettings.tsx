import { Form, InputWithLabel } from '@/components/shared';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { toast } from '@/components/ui/toast';
import { send } from '@/lib/send';
import { updateTeamSchema } from '@/lib/zod';
import type { Team } from '@prisma/client';
import { useFormik } from 'formik';
import useCanAccess from 'hooks/useCanAccess';
import useTeams from 'hooks/useTeams';
import { useTranslation } from 'next-i18next';
import { useRouter } from 'next/router';
import { mutate } from 'swr';
import { z } from 'zod';

const TeamSettings = ({ team }: { team: Team }) => {
  const router = useRouter();
  const { t } = useTranslation('common');
  const { mutateTeams } = useTeams();
  const { canAccess } = useCanAccess();

  const formik = useFormik<z.infer<typeof updateTeamSchema>>({
    initialValues: {
      name: team.name,
      slug: team.slug,
      domain: team.domain || '',
    },
    validateOnBlur: false,
    enableReinitialize: true,
    validate: (values) => {
      try {
        updateTeamSchema.parse(values);
      } catch (error: any) {
        return z.flattenError(error).fieldErrors;
      }
    },
    onSubmit: async (values) => {
      try {
        const { slug } = await send<Team>(
          'PUT',
          `/api/teams/${team.slug}`,
          values
        );
        toast.success(t('successfully-updated'));
        // The heading and the forms read the team from its own address.
        await Promise.all([mutateTeams(), mutate(`/api/teams/${slug}`)]);
        router.push(`/teams/${slug}/settings`);
      } catch (error) {
        toast.error((error as Error).message);
      }
    },
  });

  const field = (name: 'name' | 'slug' | 'domain', label: string) => (
    <InputWithLabel
      name={name}
      label={label}
      value={formik.values[name] ?? ''}
      onChange={formik.handleChange}
      error={formik.errors[name]}
    />
  );

  return (
    <Form formik={formik}>
      <Card
        title={t('team-settings')}
        description={t('team-settings-config')}
        footer={
          canAccess('team', ['update']) && (
            <Button
              type="submit"
              variant="primary"
              busy={formik.isSubmitting}
              disabled={!formik.isValid || !formik.dirty}
            >
              {t('save-changes')}
            </Button>
          )
        }
      >
        <div className="max-w-md space-y-4">
          {field('name', t('team-name'))}
          {field('slug', t('team-slug'))}
          {field('domain', t('team-domain'))}
        </div>
      </Card>
    </Form>
  );
};

export default TeamSettings;
