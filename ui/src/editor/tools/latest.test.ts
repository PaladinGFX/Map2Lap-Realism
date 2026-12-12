import {expect, test} from "bun:test";
import {Latest} from "./latest";

test("only the newest request is current; drop() makes every earlier one stale", () => {
  const latest = new Latest();
  const first = latest.next(), second = latest.next();
  expect(latest.current(first)).toBe(false);
  expect(latest.current(second)).toBe(true);
  latest.drop();
  expect(latest.current(second)).toBe(false);
  expect(latest.current(latest.next())).toBe(true);
});

test("an older reply cannot clear the next request's progress and a failed request releases it", async () => {
  const messages: (string | null)[] = [];
  const latest = new Latest(message => messages.push(message));
  const first = Promise.withResolvers<void>(), second = Promise.withResolvers<void>();
  const earlier = latest.track(latest.next(), "First", first.promise);
  const later = latest.track(latest.next(), "Second", second.promise);
  first.resolve();
  await earlier;
  expect(messages.at(-1)).toBe("Second");
  second.reject(new Error("Request failed"));
  await expect(later).rejects.toThrow("Request failed");
  expect(messages.at(-1)).toBeNull();
});
