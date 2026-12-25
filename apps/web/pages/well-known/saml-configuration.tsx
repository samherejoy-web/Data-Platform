import type { InferGetStaticPropsType } from 'next';
import Link from 'next/link';
import type { ReactElement } from 'react';
import { useTranslation, Trans } from 'next-i18next';
import jackson from '@/lib/jackson';
import { AuthLayout } from '@/components/layouts';
import { InputWithCopyButton } from '@/components/shared';
import { Card } from '@/components/ui/card';
import { serverSideTranslations } from 'next-i18next/serverSideTranslations';
import type { NextPageWithLayout } from 'types';
import env from '@/lib/env';

const SPConfig: NextPageWithLayout<
  InferGetStaticPropsType<typeof getServerSideProps>
> = ({ config }) => {
  const { t } = useTranslation('common');

  const facts = [
    [t('response'), config.response],
    [t('assertion-signature'), config.assertionSignature],
    [t('signature-algorithm'), config.signatureAlgorithm],
  ];

  return (
    <Card>
      <div className="space-y-5">
        <InputWithCopyButton value={config.acsUrl} label={t('sp-acs-url')} />
        <InputWithCopyButton
          value={config.entityId}
          label={t('sp-entity-id')}
        />
        <dl className="space-y-5">
          {facts.map(([term, value]) => (
            <div key={term}>
              <dt className="font-medium">{term}</dt>
              <dd className="mt-1 text-mut">{value}</dd>
            </div>
          ))}
          <div>
            <dt className="font-medium">{t('assertion-encryption')}</dt>
            <dd className="mt-1 text-mut">
              <Trans
                i18nKey="sp-download-our-public-cert"
                t={t}
                components={{
                  downloadLink: (
                    <Link
                      href="/.well-known/saml.cer"
                      className="ui-link"
                      target="_blank"
                    >
                      {t('download')}
                    </Link>
                  ),
                }}
              />
            </dd>
          </div>
        </dl>
      </div>
    </Card>
  );
};

SPConfig.getLayout = function getLayout(page: ReactElement) {
  return (
    <AuthLayout
      wide
      heading="sp-saml-config-title"
      description="sp-saml-config-description"
    >
      {page}
    </AuthLayout>
  );
};

export const getServerSideProps = async ({ locale }) => {
  if (!env.teamFeatures.sso) {
    return { notFound: true };
  }

  const { spConfig } = await jackson();

  return {
    props: {
      ...(await serverSideTranslations(locale, ['common'])),
      config: await spConfig.get(),
    },
  };
};

export default SPConfig;
