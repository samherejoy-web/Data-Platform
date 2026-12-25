import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { toast } from '@/components/ui/toast';
import { send } from '@/lib/send';
import { CheckIcon } from '@heroicons/react/24/outline';
import type { Price, Service, Subscription } from '@prisma/client';
import useTeam from 'hooks/useTeam';
import { useTranslation } from 'next-i18next';
import PaymentButton from './PaymentButton';

interface ProductPricingProps {
  plans: any[];
  subscriptions: (Subscription & { product: Service })[];
}

const ProductPricing = ({ plans, subscriptions }: ProductPricingProps) => {
  const { team } = useTeam();
  const { t } = useTranslation('common');

  const initiateCheckout = async (price: string, quantity?: number) => {
    try {
      const data = await send<{ url?: string }>(
        'POST',
        `/api/teams/${team?.slug}/payments/create-checkout-session`,
        { price, quantity }
      );
      if (!data?.url) throw new Error(t('stripe-checkout-fallback-error'));
      window.open(data.url, '_blank', 'noopener,noreferrer');
    } catch (error) {
      toast.error((error as Error).message);
    }
  };

  const hasActiveSubscription = (price: Price) =>
    subscriptions.some((s) => s.priceId === price.id);

  return (
    <section className="grid gap-[18px] md:grid-cols-2">
      {plans.map((plan) => (
        <Card key={plan.id} title={plan.name} description={plan.description}>
          <div className="space-y-2.5">
            {plan.prices.map((price: Price) =>
              hasActiveSubscription(price) ? (
                <Button key={price.id} disabled className="w-full">
                  {t('current')}
                </Button>
              ) : (
                <PaymentButton
                  key={price.id}
                  price={price}
                  initiateCheckout={initiateCheckout}
                />
              )
            )}
          </div>
          <ul className="mt-5 space-y-2.5">
            {plan.features.map((feature: string) => (
              <li className="flex gap-2.5" key={feature}>
                <CheckIcon
                  className="size-5 shrink-0 text-ok"
                  aria-hidden="true"
                />
                {feature}
              </li>
            ))}
          </ul>
        </Card>
      ))}
    </section>
  );
};

export default ProductPricing;
