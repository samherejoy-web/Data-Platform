import { InputWithCopyButton, InputWithLabel } from '@/components/shared';
import { Button } from '@/components/ui/button';
import { Dialog } from '@/components/ui/dialog';
import { toast } from '@/components/ui/toast';
import { send } from '@/lib/send';
import { createApiKeySchema } from '@/lib/zod';
import type { Team } from '@prisma/client';
import { useFormik } from 'formik';
import { useTranslation } from 'next-i18next';
import { useState } from 'react';
import { z } from 'zod';

/** Asks for a name, and then shows the new key one time. */
const NewAPIKey = ({
  team,
  visible,
  setVisible,
  onCreated,
}: {
  team: Team;
  visible: boolean;
  setVisible: (visible: boolean) => void;
  onCreated: () => void;
}) => {
  const { t } = useTranslation('common');
  const [apiKey, setApiKey] = useState('');

  const close = () => {
    setVisible(false);
    setApiKey('');
  };

  return (
    <Dialog
      open={visible}
      onOpenChange={close}
      title={t('new-api-key')}
      description={apiKey ? t('new-api-warning') : t('api-key-description')}
      footer={apiKey && <Button onClick={close}>{t('close')}</Button>}
    >
      {apiKey ? (
        <InputWithCopyButton label={t('api-key')} value={apiKey} />
      ) : (
        <CreateForm
          team={team}
          close={close}
          onCreated={(key) => {
            setApiKey(key);
            onCreated();
          }}
        />
      )}
    </Dialog>
  );
};

const CreateForm = ({
  team,
  close,
  onCreated,
}: {
  team: Team;
  close: () => void;
  onCreated: (apiKey: string) => void;
}) => {
  const { t } = useTranslation('common');

  const formik = useFormik<z.infer<typeof createApiKeySchema>>({
    initialValues: { name: '' },
    validateOnBlur: false,
    validate: (values) => {
      const { error } = createApiKeySchema.safeParse(values);
      const name = error && z.flattenError(error).fieldErrors.name?.[0];
      return name ? { name } : {};
    },
    onSubmit: async (values) => {
      try {
        const { apiKey } = await send<{ apiKey: string }>(
          'POST',
          `/api/teams/${team.slug}/api-keys`,
          values
        );
        onCreated(apiKey);
        toast.success(t('api-key-created'));
      } catch (error) {
        toast.error((error as Error).message);
      }
    },
  });

  return (
    <form onSubmit={formik.handleSubmit} noValidate>
      <InputWithLabel
        label={t('name')}
        name="name"
        value={formik.values.name}
        onChange={formik.handleChange}
        placeholder="My API Key"
        error={formik.errors.name}
      />
      <div className="mt-5 flex flex-wrap justify-end gap-2">
        <Button onClick={close}>{t('close')}</Button>
        <Button
          type="submit"
          variant="primary"
          busy={formik.isSubmitting}
          disabled={!formik.dirty || !formik.isValid}
        >
          {t('create-api-key')}
        </Button>
      </div>
    </form>
  );
};

export default NewAPIKey;
