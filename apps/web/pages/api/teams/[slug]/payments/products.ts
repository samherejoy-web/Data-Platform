import { paymentsApi, requirePayer } from '@/lib/payments';
import { getStripeCustomerId } from '@/lib/stripe';
import { getAllPrices } from 'models/price';
import { getAllServices } from 'models/service';
import { getByCustomerId } from 'models/subscription';

export default paymentsApi({
  GET: async (req, res) => {
    const teamMember = await requirePayer(req, res, 'read');
    const customerId = await getStripeCustomerId(teamMember, teamMember);

    const [subscriptions, products, prices] = await Promise.all([
      getByCustomerId(customerId),
      getAllServices(),
      getAllPrices(),
    ]);

    // create a unified object with prices associated with the product
    const productsWithPrices = products.map((product: any) => {
      product.prices = prices.filter((price) => price.serviceId === product.id);
      return product;
    });

    // Subscriptions with product and price
    const _subscriptions: any[] = subscriptions.map((subscription: any) => {
      const _price = prices.find((p) => p.id === subscription.priceId);
      if (!_price) {
        return undefined;
      }
      const subscriptionProduct = products.find(
        (p) => p.id === _price.serviceId
      );

      return {
        ...subscription,
        product: subscriptionProduct,
        price: _price,
      };
    });

    res.json({
      data: {
        products: productsWithPrices,
        subscriptions: (_subscriptions || []).filter((s) => !!s),
      },
    });
  },
});
