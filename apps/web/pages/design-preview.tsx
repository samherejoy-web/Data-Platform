/* eslint-disable i18next/no-literal-string -- only developers see this page */
import { useRouter } from 'next/router';
import { type ReactElement, type ReactNode, useState } from 'react';
import { AdminShell } from '@/components/shell/AdminShell';
import { AppShell } from '@/components/shell/AppShell';
import { BrandProvider } from '@/components/shell/BrandProvider';
import { Badge } from '@/components/ui/badge';
import { Button, buttonClass } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Checkbox, Switch } from '@/components/ui/checkbox';
import { ConfirmDialog } from '@/components/ui/confirm-dialog';
import { type Column, DataTable, type Sort } from '@/components/ui/data-table';
import { Dialog } from '@/components/ui/dialog';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { Field } from '@/components/ui/field';
import { Input, Select, Textarea } from '@/components/ui/input';
import { PageState } from '@/components/ui/page-state';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Toaster, toast } from '@/components/ui/toast';
import { Tooltip } from '@/components/ui/tooltip';

const brands: Record<string, unknown> = {
  northline: {
    product_name: 'Northline',
    accent: '#86dcd3',
    accent_ink: '#05302c',
  },
  // These two are valid, but they are hard to see on the dark page.
  dark: { product_name: 'Dark', accent: '#181311', accent_ink: '#ffffff' },
  red: { product_name: 'Red', accent: '#dc2626', accent_ink: '#ffffff' },
  bad: {
    product_name: 'Bad colour',
    accent: '#86dcd3;background:url(https://bad.example)',
    accent_ink: '#05302c',
  },
};

// check-locale.js reads a text in this property as a translation key, so the texts are here.
const descriptions = {
  rename: 'Your team sees the new name immediately.',
  remove: 'This removes the list for the full team. You cannot get it back.',
  draft: 'The button for this action goes away too.',
  fields: 'A label, a hint and an error text.',
  noLists: 'Save a search to make your first list.',
  error: 'Your data is safe. Load the page again.',
};

const people = [
  {
    name: 'Isha Kulkarni',
    title: 'Director of Engineering',
    company: 'Tallow Health',
    email: 'i•••••@tallowhealth.example',
    status: 'Deliverable',
    tags: ['Healthtech SaaS', 'Diagnostics'],
    employees: 480,
  },
  {
    name: 'Noah Bennett',
    title: 'VP Sales',
    company: 'Kestrel Logistics',
    email: 'n•••••@kestrellogistics.example',
    status: 'Risky',
    tags: ['Cold chain'],
    employees: 5200,
  },
  {
    name: 'Meera Rao',
    title: 'Head of Marketing',
    company: 'Quill Labs',
    email: 'm•••••@quilllabs.example',
    status: 'Not checked',
    tags: ['Genomics', 'Lab automation'],
    employees: 36,
  },
];
type Person = (typeof people)[number];

const tones = {
  Deliverable: 'success',
  Risky: 'warning',
  'Not checked': 'neutral',
} as const;

const columns: Column<Person>[] = [
  {
    key: 'name',
    header: 'Name',
    sortable: true,
    cell: ({ name }) => <span className="font-semibold">{name}</span>,
  },
  { key: 'title', header: 'Title', sortable: true },
  { key: 'company', header: 'Company', sortable: true },
  { key: 'email', header: 'Email' },
  {
    key: 'status',
    header: 'Email status',
    cell: ({ status }) => (
      <Badge tone={tones[status as keyof typeof tones]}>{status}</Badge>
    ),
  },
  {
    key: 'tags',
    header: 'Niche tags',
    cell: ({ tags }) => (
      <span className="flex gap-1.5">
        {tags.map((tag) => (
          <Badge key={tag}>{tag}</Badge>
        ))}
      </span>
    ),
  },
  {
    key: 'employees',
    header: 'Employees',
    sortable: true,
    align: 'end',
    cell: ({ employees }) => employees.toLocaleString('en-US'),
  },
];

const Section = ({
  title,
  children,
}: {
  title: string;
  children: ReactNode;
}) => (
  <section className="mt-9">
    <h2 className="mb-3 text-[17px] font-semibold">{title}</h2>
    {children}
  </section>
);

const Row = ({ children }: { children: ReactNode }) => (
  <div className="flex flex-wrap items-center gap-2.5">{children}</div>
);

const Layers = () => {
  const [open, setOpen] = useState<'rename' | 'delete' | 'draft' | null>(null);
  const [hasDraft, setHasDraft] = useState(true);
  const [name, setName] = useState('Heads of sales, Pune');
  const close = () => setOpen(null);
  const remove = async (reason: string) => {
    // One text fails, to show the error state.
    if (reason === 'This must fail.') throw new Error('The sample error');
    // One text is slow, to show the busy state.
    if (reason === 'This must wait.')
      await new Promise((resolve) => setTimeout(resolve, 1500));
    toast.success(`Deleted. Reason: ${reason}`);
  };
  return (
    <Row>
      <Button onClick={() => setOpen('rename')}>Rename the list</Button>
      <Button variant="danger" onClick={() => setOpen('delete')}>
        Delete the list
      </Button>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <Button>Row actions</Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent>
          <DropdownMenuLabel>Isha Kulkarni</DropdownMenuLabel>
          <DropdownMenuItem>Open</DropdownMenuItem>
          <DropdownMenuItem onSelect={() => toast.success('Export started')}>
            Export
          </DropdownMenuItem>
          <DropdownMenuItem disabled>Merge</DropdownMenuItem>
          <DropdownMenuSeparator />
          <DropdownMenuItem danger onSelect={() => setOpen('delete')}>
            Delete all rows
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <Tooltip content="One credit pays for one delivered record.">
        <Button variant="ghost">What is a credit?</Button>
      </Tooltip>
      <Button onClick={() => toast.success('The list is saved')}>
        Show a message
      </Button>
      <Button onClick={() => toast.error('The list is not saved. Try again.')}>
        Show an error
      </Button>
      {hasDraft && (
        <Button onClick={() => setOpen('draft')}>Delete the draft</Button>
      )}

      <Dialog
        open={open === 'rename'}
        onOpenChange={close}
        title="Rename the list"
        description={descriptions.rename}
        footer={
          <>
            <Button onClick={close}>Cancel</Button>
            <Button variant="primary" onClick={close}>
              Save
            </Button>
          </>
        }
      >
        <Field label="List name">
          {(props) => (
            <Input
              {...props}
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          )}
        </Field>
      </Dialog>
      <ConfirmDialog
        open={open === 'delete'}
        onOpenChange={close}
        title="Delete the list?"
        description={descriptions.remove}
        confirmLabel="Delete"
        danger
        reasonRequired
        reasonHint="The audit list keeps this text."
        onConfirm={remove}
      />
      <ConfirmDialog
        open={open === 'draft'}
        onOpenChange={close}
        title="Delete the draft?"
        description={descriptions.draft}
        confirmLabel="Delete"
        danger
        onConfirm={() => setHasDraft(false)}
      />
    </Row>
  );
};

const Controls = () => (
  <div className="grid items-start gap-[18px] md:grid-cols-2">
    <Card title="Fields" description={descriptions.fields}>
      <div className="grid gap-4">
        <Field label="Work email" hint="We send one message to this address.">
          {(props) => (
            <Input {...props} type="email" placeholder="you@company.example" />
          )}
        </Field>
        <Field
          label="Phone"
          error="Write the number with its country code."
          required
        >
          {(props) => <Input {...props} type="tel" defaultValue="555 0100" />}
        </Field>
        <Field label="Role">
          {(props) => (
            <Select {...props}>
              <option>Member</option>
              <option>Billing</option>
              <option>Admin</option>
            </Select>
          )}
        </Field>
        <Field label="Note">
          {(props) => (
            <Textarea {...props} placeholder="What must your team know?" />
          )}
        </Field>
        <Field label="Account number">
          {(props) => <Input {...props} disabled defaultValue="AC-1024" />}
        </Field>
      </div>
    </Card>
    <div className="grid gap-[18px]">
      <Card
        title="Choices"
        footer={
          <>
            <Button>Cancel</Button>
            <Button variant="primary">Save choices</Button>
          </>
        }
      >
        <Checkbox label="Only people with a mobile phone" defaultChecked />
        <Checkbox label="Skip records that my team has" />
        <Checkbox label="Include old records" disabled />
        <div className="mt-2 border-t border-ln pt-2">
          <Switch label="Weekly summary by email" defaultChecked />
          <Switch label="Alert at a low credit balance" />
          <Switch label="Single sign-on" disabled />
        </div>
      </Card>
      <Card title="Badges">
        <Row>
          <Badge>Cloud migration</Badge>
          <Badge tone="success">Deliverable</Badge>
          <Badge tone="warning">Risky</Badge>
          <Badge tone="danger">Suspended</Badge>
          <Badge tone="neutral">Not checked</Badge>
        </Row>
      </Card>
    </div>
  </div>
);

const Tables = () => {
  const [sort, setSort] = useState<Sort | null>(null);
  const rows = sort
    ? [...people].sort((a, b) => {
        const key = sort.key as 'name' | 'title' | 'company' | 'employees';
        const order = a[key] > b[key] ? 1 : a[key] < b[key] ? -1 : 0;
        return sort.direction === 'ascending' ? order : -order;
      })
    : people;
  const table = { columns, rowKey: ({ email }: Person) => email };
  return (
    <div className="grid gap-[18px]">
      <DataTable
        {...table}
        label="People"
        rows={rows}
        sort={sort}
        onSort={setSort}
      />
      <DataTable
        {...table}
        label="People, new page loads"
        rows={people.slice(0, 1)}
        loading
      />
      <div className="grid gap-[18px] lg:grid-cols-3">
        <DataTable
          {...table}
          label="People, first load"
          columns={columns.slice(0, 2)}
          rows={[]}
          loading
        />
        <DataTable
          {...table}
          label="People, no result"
          columns={columns.slice(0, 2)}
          rows={[]}
          empty={
            <PageState
              kind="empty"
              title="No person matches all of these filters"
              action={<Button>Clear all filters</Button>}
            />
          }
        />
        <DataTable
          {...table}
          label="People, error"
          columns={columns.slice(0, 2)}
          rows={people}
          error="The people did not load. Try again."
        />
      </div>
    </div>
  );
};

const DesignPreview = () => (
  <>
    <h1 className="text-[21px] font-semibold">Design preview</h1>
    <p className="mt-1 max-w-[70ch] text-mut">
      Each component in each state, with made-up records.
    </p>
    <Section title="Buttons">
      <Row>
        <Button variant="primary">Primary</Button>
        <Button>Secondary</Button>
        <Button variant="danger">Danger</Button>
        <Button variant="ghost">Ghost</Button>
        <Button variant="primary" disabled>
          Disabled
        </Button>
        <Button busy>Saving…</Button>
        <a href="#content" className={buttonClass()}>
          A link
        </a>
      </Row>
    </Section>
    <Section title="Layers and messages">
      <Layers />
    </Section>
    <Section title="Forms">
      <Controls />
    </Section>
    <Section title="Tabs">
      <Tabs defaultValue="people">
        <TabsList aria-label="Search result">
          <TabsTrigger value="people">People</TabsTrigger>
          <TabsTrigger value="companies">Companies</TabsTrigger>
          <TabsTrigger value="lists">Saved lists</TabsTrigger>
          <TabsTrigger value="exports" disabled>
            Exports
          </TabsTrigger>
        </TabsList>
        <TabsContent value="people">1,200 people match.</TabsContent>
        <TabsContent value="companies">160 companies match.</TabsContent>
        <TabsContent value="lists">You have 4 lists.</TabsContent>
      </Tabs>
    </Section>
    <Section title="Tables">
      <Tables />
    </Section>
    <Section title="Page states">
      <div className="grid gap-[18px] lg:grid-cols-3">
        <Card>
          <PageState kind="loading" />
        </Card>
        <Card>
          <PageState
            kind="empty"
            title="No lists yet"
            description={descriptions.noLists}
            action={<Button variant="primary">Start a search</Button>}
          />
        </Card>
        <Card>
          <PageState
            kind="error"
            description={descriptions.error}
            action={<Button>Try again</Button>}
          />
        </Card>
      </div>
    </Section>
    <Toaster />
  </>
);

const PreviewLayout = ({ children }: { children: ReactNode }) => {
  const { query } = useRouter();
  const admin = query.shell === 'admin';
  const Shell = admin ? AdminShell : AppShell;
  return (
    <BrandProvider brand={brands[String(query.brand)]}>
      <Shell
        nav={
          admin
            ? [
                { label: 'Overview', href: '/admin' },
                { label: 'Fields', href: '/admin/fields' },
                { label: 'Credit rates', href: '/admin/rates' },
                { label: 'Brand', href: '/admin/brand' },
                { label: 'Design', href: '/design-preview' },
              ]
            : [
                { label: 'Teams', href: '/teams' },
                { label: 'Account', href: '/settings/account' },
                { label: 'Design', href: '/design-preview' },
              ]
        }
        actions={<Button variant="ghost">Example team</Button>}
      >
        {children}
      </Shell>
    </BrandProvider>
  );
};

DesignPreview.getLayout = (page: ReactElement) => (
  <PreviewLayout>{page}</PreviewLayout>
);

export const getServerSideProps = () =>
  process.env.NODE_ENV === 'production' && process.env.DESIGN_PREVIEW !== '1'
    ? { notFound: true as const }
    : // Null stops the session request, because this page has no user.
      { props: { session: null } };

export default DesignPreview;
