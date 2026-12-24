import { util } from '@aws-appsync/utils';

// Resolver for Mutation.announce, on a data source of type NONE: passes the message on, stores nothing.
export function request(ctx) {
  return { payload: { changed: ctx.args.changed, at: util.time.nowISO8601() } };
}

export function response(ctx) {
  return ctx.result;
}
