import { ChevronDownIcon } from '@heroicons/react/24/outline';
import { useCustomSignOut } from 'hooks/useCustomSignout';
import { useTranslation } from 'next-i18next';
import Link from 'next/link';
import LetterAvatar from '../shared/LetterAvatar';
import { Button } from '../ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '../ui/dropdown-menu';

const UserMenu = ({ name }: { name: string }) => {
  const { t } = useTranslation('common');
  const signOut = useCustomSignOut();

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" className="px-1.5">
          <LetterAvatar name={name} />
          {/* A phone has space only for the letter. */}
          <span className="max-w-48 truncate max-sm:sr-only">{name}</span>
          <ChevronDownIcon
            className="size-4 shrink-0 text-mut max-sm:hidden"
            aria-hidden="true"
          />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent>
        <DropdownMenuItem asChild>
          <Link href="/settings/account">{t('account')}</Link>
        </DropdownMenuItem>
        <DropdownMenuItem onSelect={signOut}>{t('logout')}</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
};

export default UserMenu;
