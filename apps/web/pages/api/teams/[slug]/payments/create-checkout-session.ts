import env from '@/lib/env';
import { paymentsApi, requirePayer } from '@/lib/payments';
import { getStripe, getStripeCustomerId } from '@/lib/stripe';
import { checkoutSessionSchema, validateWithSchema } from '@/lib/zod';

export default paymentsApi({
  POST: async (req, res) => {
    const teamMember = await requirePayer(req, res, 'create');
    const { price, quantity } = validateWithSchema(
      checkoutSessionSchema,
      req.body
    );
    const customer = await getStripeCustomerId(teamMember, teamMember);

    const checkoutSession = await getStripe().checkout.sessions.create({
      customer,
      mode: 'subscription',
      line_items: [
        {
          price,
          quantity,
        },
      ],

      // {CHECKOUT_SESSION_ID} is a string literal; do not change it!
      // the actual Session ID is returned in the query parameter when your customer
      // is redirected to the success page.

      success_url: `${env.appUrl}/teams/${teamMember.team.slug}/billing`,
      cancel_url: `${env.appUrl}/teams/${teamMember.team.slug}/billing`,
    });

    res.json({ data: checkoutSession });
  },
});
