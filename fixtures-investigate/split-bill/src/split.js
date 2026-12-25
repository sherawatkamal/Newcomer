/** Splits an amount in cents. The first people pay the cents that are left over. */
export function split(cents, people) {
  const share = Math.round(cents / people);
  const left = cents % people;
  return Array.from({ length: people }, (_, index) => share + (index < left ? 1 : 0));
}
