import type { StaffRole } from '@prisma/client';

export type Area = {
  label: string;
  href: string;
  /** The roles that the core service accepts. An empty list means each staff role. */
  roles: StaffRole[];
};

/** The staff pages. The navigation and the guards of the pages use this one list. */
export const areas: Area[] = [
  { label: 'Overview', href: '/admin', roles: [] },
  {
    label: 'Fields',
    href: '/admin/fields',
    roles: ['superadmin', 'operations'],
  },
  {
    label: 'Imports',
    href: '/admin/imports',
    roles: ['superadmin', 'operations'],
  },
  {
    label: 'Companies',
    href: '/admin/companies',
    roles: ['superadmin', 'operations'],
  },
  {
    label: 'Customers',
    href: '/admin/customers',
    roles: ['superadmin', 'finance', 'support'],
  },
  {
    label: 'Suppression',
    href: '/admin/suppression',
    roles: ['superadmin', 'compliance', 'support'],
  },
  {
    label: 'Markets',
    href: '/admin/gates',
    roles: ['superadmin', 'compliance', 'support'],
  },
  { label: 'Jobs', href: '/admin/jobs', roles: ['superadmin', 'operations'] },
  { label: 'Plans', href: '/admin/plans', roles: ['superadmin', 'finance'] },
  { label: 'Rates', href: '/admin/rates', roles: ['superadmin', 'finance'] },
  { label: 'Brand', href: '/admin/brand', roles: ['superadmin'] },
  { label: 'Audit', href: '/admin/audit', roles: ['superadmin', 'compliance'] },
  { label: 'Security', href: '/admin/security', roles: [] },
];

export const areasOf = (role: StaffRole) =>
  areas.filter(({ roles }) => !roles.length || roles.includes(role));

export const rolesOf = (href: string) => {
  const area = areas.find((item) => item.href === href);
  // An unknown address must not open a page for each role.
  if (!area) throw new Error(`No staff page has the address ${href}`);
  return area.roles;
};
