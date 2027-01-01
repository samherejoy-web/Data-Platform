import { useTranslation } from 'next-i18next';
import {
  CopyToClipboardButton,
  InputWithCopyButton,
  SectionHeader,
} from '@/components/shared';

// The person replaces this text. The page never has a real key after its first view.
const KEY = 'YOUR_API_KEY';
const NAME = 'contacts';

export const signInCommandFor = (address: string) =>
  `claude mcp add --transport http ${NAME} ${address}`;

export const commandFor = (address: string) =>
  `${signInCommandFor(address)} --header "Authorization: Bearer ${KEY}"`;

export const settingsFor = (address: string) =>
  JSON.stringify(
    {
      mcpServers: {
        [NAME]: { url: address, headers: { Authorization: `Bearer ${KEY}` } },
      },
    },
    null,
    2
  );

/** The MCP address of this server, and two examples for the setup of an assistant. */
export const ConnectAssistant = ({ address }: { address: string }) => {
  const { t } = useTranslation('common');
  const settings = settingsFor(address);
  return (
    <section className="grid max-w-3xl grid-cols-1 gap-4 border-t border-ln pt-6">
      <SectionHeader
        title={t('assistant-title')}
        description={t('assistant-description')}
      />
      <InputWithCopyButton label={t('assistant-address')} value={address} />
      <p>{t('assistant-sign-in')}</p>
      <InputWithCopyButton
        label={t('assistant-sign-in-command')}
        value={signInCommandFor(address)}
      />
      <p>{t('assistant-key', { key: KEY })}</p>
      <InputWithCopyButton
        label={t('assistant-command')}
        value={commandFor(address)}
      />
      <div className="grid grid-cols-1 gap-1.5">
        <h3 className="font-medium">{t('assistant-settings')}</h3>
        <div className="flex items-start gap-2">
          {/* The keyboard must reach the text, because it can scroll to the side. */}
          <pre
            tabIndex={0}
            role="region"
            aria-label={t('assistant-settings')}
            className="min-w-0 flex-1 overflow-x-auto rounded-[7px] border border-lc bg-bg p-3 font-mono text-[13px]"
          >
            {settings}
          </pre>
          <CopyToClipboardButton
            value={settings}
            label={t('assistant-settings')}
          />
        </div>
        <p className="text-[13px] text-mut">{t('assistant-settings-hint')}</p>
      </div>
    </section>
  );
};
