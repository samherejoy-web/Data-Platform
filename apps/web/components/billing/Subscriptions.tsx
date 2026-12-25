import { SectionHeader } from '@/components/shared';
import { DataTable } from '@/components/ui/data-table';
import type { Service, Subscription } from '@prisma/client';
import { useTranslation } from 'next-i18next';

interface SubscriptionsProps {
  subscriptions: (Subscription & { product: Service })[];
}

const Subscriptions = ({ subscriptions }: SubscriptionsProps) => {
  const { t } = useTranslation('common');

  if (subscriptions.length === 0) {
    return null;
  }

  return (
    <section className="space-y-4">
      <SectionHeader title={t('subscriptions')} />
      <DataTable
        label={t('subscriptions')}
        rows={subscriptions}
        rowKey={({ id }) => id}
        columns={[
          { key: 'id', header: 'ID' },
          {
            key: 'plan',
            header: t('plan'),
            cell: ({ product }) => product.name,
          },
          {
            key: 'startDate',
            header: t('start-date'),
            cell: ({ startDate }) => new Date(startDate).toLocaleDateString(),
          },
          {
            key: 'endDate',
            header: t('end-date'),
            cell: ({ endDate }) => new Date(endDate).toLocaleDateString(),
          },
        ]}
      />
    </section>
  );
};

export default Subscriptions;
