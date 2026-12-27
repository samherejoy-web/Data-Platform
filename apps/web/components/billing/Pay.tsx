import { useTranslation } from 'next-i18next';
import { useEffect, useRef, useState } from 'react';
import { PageTitle } from '@/components/shared';
import { Button } from '@/components/ui/button';
import { PageState } from '@/components/ui/page-state';
import { takeOrder } from '@/lib/money/api';

const SCRIPT = 'https://checkout.razorpay.com/v1/checkout.js';

type Checkout = new (options: Record<string, unknown>) => { open: () => void };

/** Opens the checkout of Razorpay. Then the browser goes back to the billing page. */
export const Pay = ({ title, back }: { title: string; back: string }) => {
  const { t } = useTranslation('common');
  const [failed, setFailed] = useState(false);
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;
    const leave = (result: 'done' | 'cancelled') =>
      window.location.assign(`${back}?checkout=${result}`);
    const order = takeOrder();
    if (!order) {
      window.location.replace(back);
      return;
    }
    const script = document.createElement('script');
    script.src = SCRIPT;
    script.onerror = () => setFailed(true);
    script.onload = () => {
      const { Razorpay } = window as unknown as { Razorpay: Checkout };
      new Razorpay({
        key: order.key_id,
        ...(order.order_ref && { order_id: order.order_ref }),
        ...(order.subscription_ref && {
          subscription_id: order.subscription_ref,
        }),
        // The credits come with the signed event. This answer proves nothing.
        handler: () => leave('done'),
        modal: { ondismiss: () => leave('cancelled') },
      }).open();
    };
    document.body.append(script);
  }, [back]);

  return (
    <>
      <PageTitle title={title} />
      <h1 className="sr-only">{title}</h1>
      {failed ? (
        <PageState
          kind="error"
          title={t('pay-failed')}
          action={
            <Button onClick={() => window.location.assign(back)}>
              {t('pay-back')}
            </Button>
          }
        />
      ) : (
        <PageState kind="loading" title={t('pay-loading')} />
      )}
    </>
  );
};
