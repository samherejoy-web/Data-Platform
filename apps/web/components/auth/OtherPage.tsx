import Link from 'next/link';

/** A question below a form, with a link to a different page. */
const OtherPage = ({
  question,
  link,
  href,
}: {
  question: string;
  link: string;
  href: string;
}) => (
  <p className="mt-5 text-mut">
    {question}{' '}
    <Link href={href} className="ui-link">
      {link}
    </Link>
  </p>
);

export default OtherPage;
