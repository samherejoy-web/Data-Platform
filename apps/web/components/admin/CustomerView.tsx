/* eslint-disable i18next/no-literal-string -- only staff see this, in English */
import Link from 'next/link';
import { useRouter } from 'next/router';
import { useEffect, useState } from 'react';
import { SWRConfig } from 'swr';
import { BillingOf } from '@/components/billing/Billing';
import { Exports } from '@/components/exports/Exports';
import { Search } from '@/components/search/Search';
import { PageTitle } from '@/components/shared';
import { Button, buttonClass } from '@/components/ui/button';
import { PageState } from '@/components/ui/page-state';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { toast } from '@/components/ui/toast';
import type { OpenView } from '@/lib/admin/control';
import { useCore } from '@/lib/admin/data';
import { showTime } from '@/lib/admin/format';
import { core, textOf } from '@/lib/admin/request';
import { LoadError } from './AdminPage';
import type { TeamOfPage } from './Customer';

/** The pages of a customer, for staff with an open view. The core service refuses each change. */
export const CustomerView = ({ team }: { team: TeamOfPage }) => {
  const router = useRouter();
  const home = `/admin/customers/${encodeURIComponent(team.id)}`;
  const path = `/accounts/${encodeURIComponent(team.id)}/view`;
  const { data: view, error, mutate } = useCore<OpenView | null>(path);
  const [ending, setEnding] = useState(false);
  const endsAt = view?.ends_at;

  // At the end of the time, the pages must go away without a click.
  useEffect(() => {
    if (!endsAt) return;
    const wait = Math.max(0, Date.parse(endsAt) - Date.now()) + 1000;
    const timer = setTimeout(() => void mutate(), wait);
    return () => clearTimeout(timer);
  }, [endsAt, mutate]);

  const end = async () => {
    setEnding(true);
    try {
      await core(path, 'DELETE');
      await mutate(null, { revalidate: false });
      await router.push(home);
    } catch (problem) {
      toast.error(textOf(problem));
      setEnding(false);
    }
  };

  if (error && view === undefined)
    return <LoadError error={error} onRetry={mutate} />;
  if (view === undefined) return <PageState kind="loading" title="Loading…" />;
  if (view === null)
    return (
      <PageState
        kind="empty"
        title="The view of this customer is not open"
        description="A view ends after 30 minutes. Start a new one on the page of the customer."
        action={
          <Link href={home} className={buttonClass()}>
            {`Go to ${team.name}`}
          </Link>
        }
      />
    );
  return (
    <div className="space-y-[18px]">
      <PageTitle title={`View as ${team.name}`} />
      <section
        aria-label="View as a customer"
        className="sticky top-0 z-20 flex flex-wrap items-center gap-3 rounded-xl border border-act bg-p2 px-[18px] py-3"
      >
        <p className="mr-auto">
          <strong>{`You see the pages of ${team.name}.`}</strong>{' '}
          {`You can only read. The view ends on ${showTime(view.ends_at)}.`}
        </p>
        <Button busy={ending} onClick={() => void end()}>
          End the view
        </Button>
      </section>
      <SWRConfig value={{ revalidateOnFocus: false }}>
        <Tabs defaultValue="search">
          <TabsList aria-label="Pages of the customer">
            <TabsTrigger value="search">Search</TabsTrigger>
            <TabsTrigger value="exports">Exports</TabsTrigger>
            <TabsTrigger value="billing">Credits and billing</TabsTrigger>
          </TabsList>
          <TabsContent value="search">
            <Search teamId={team.id} readOnly />
          </TabsContent>
          <TabsContent value="exports">
            <Exports teamId={team.id} slug={team.slug} />
          </TabsContent>
          <TabsContent value="billing">
            <BillingOf team={team} role="OWNER" readOnly />
          </TabsContent>
        </Tabs>
      </SWRConfig>
    </div>
  );
};
