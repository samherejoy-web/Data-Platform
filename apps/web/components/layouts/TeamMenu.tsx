import { ChevronUpDownIcon } from '@heroicons/react/24/outline';
import useTeams from 'hooks/useTeams';
import { useTranslation } from 'next-i18next';
import Link from 'next/link';
import { useRouter } from 'next/router';
import { Button } from '../ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '../ui/dropdown-menu';

const TeamMenu = () => {
  const { t } = useTranslation('common');
  const { query } = useRouter();
  const { teams = [] } = useTeams();
  const current = teams.find(({ slug }) => slug === query.slug);

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" className="max-w-[108px] px-2 sm:max-w-60">
          <span className="truncate">{current?.name ?? t('teams')}</span>
          <ChevronUpDownIcon
            className="size-5 shrink-0 text-mut"
            aria-hidden="true"
          />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent>
        {teams.length > 0 && (
          <>
            <DropdownMenuLabel>{t('teams')}</DropdownMenuLabel>
            {teams.map(({ id, name, slug }) => (
              <DropdownMenuItem key={id} asChild>
                <Link href={`/teams/${slug}/settings`}>
                  <span className="max-w-64 truncate">{name}</span>
                </Link>
              </DropdownMenuItem>
            ))}
            <DropdownMenuSeparator />
          </>
        )}
        <DropdownMenuItem asChild>
          <Link href="/teams">{t('all-teams')}</Link>
        </DropdownMenuItem>
        <DropdownMenuItem asChild>
          <Link href="/teams?newTeam=true">{t('new-team')}</Link>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
};

export default TeamMenu;
