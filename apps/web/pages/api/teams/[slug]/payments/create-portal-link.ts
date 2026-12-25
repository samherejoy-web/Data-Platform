import env from '@/lib/env';
import { paymentsApi, requirePayer } from '@/lib/payments';
import { getStripe, getStripeCustomerId } from '@/lib/stripe';

export default paymentsApi({
  POST: async (req, res) => {
    const teamMember = await requirePayer(req, res, 'create');
    const customerId = await getStripeCustomerId(teamMember, teamMember);

    const { url } = await getStripe().billingPortal.sessions.create({
      customer: customerId,
      return_url: `${env.appUrl}/teams/${teamMember.team.slug}/billing`,
    });

    res.json({ data: { url } });
  },
});
