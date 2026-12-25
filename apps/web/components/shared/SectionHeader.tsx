import type { ReactNode } from 'react';

/** The title above a table, with its main action. */
const SectionHeader = ({
  title,
  description,
  action,
  level: Heading = 'h2',
}: {
  title: string;
  description?: string;
  action?: ReactNode;
  level?: 'h1' | 'h2';
}) => (
  <div className="flex flex-wrap items-center justify-between gap-3">
    <div className="min-w-0">
      <Heading
        className={
          Heading === 'h1'
            ? 'text-[21px] font-semibold'
            : 'text-[17px] font-semibold'
        }
      >
        {title}
      </Heading>
      {description && <p className="mt-0.5 text-mut">{description}</p>}
    </div>
    {action}
  </div>
);

export default SectionHeader;
