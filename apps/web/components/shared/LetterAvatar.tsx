/** The first letter of a name. The name itself is next to it, so a screen reader ignores this. */
const LetterAvatar = ({ name }: { name: string }) => (
  <span
    aria-hidden="true"
    className="inline-flex size-7 shrink-0 items-center justify-center rounded-full border border-ln bg-p2 text-sm font-semibold"
  >
    {name.charAt(0).toUpperCase()}
  </span>
);

export default LetterAvatar;
