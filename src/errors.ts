/** A problem the user can act on. Printed without a stack trace. */
export class UserError extends Error {
  override name = "UserError";
}
