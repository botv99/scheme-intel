import test from "node:test";
import assert from "node:assert/strict";
import { parseBaselineRequest, isPrivateBaselineOwner, readPrivateBaseline, renderPrivateBaseline } from "../src/private-baseline.js";

const auth = { isAuthorized: true, isLocked: false, allowedSchemes: ["pharma_cdmo"] };
const env = { SCHEME_INTEL_PRIVATE_OWNER_ID: "41113", SUPABASE_URL: "https://example.invalid", SUPABASE_SERVICE_ROLE_KEY: "test-value" };
const requester = { auth, userId: "41113", chatId: "41113" };
const row = { ticker: "TEST", as_of_label: "Archive from a prior month", profile: {
  name: "Fixture", segment: "CDMO", rank: 1, page: 1, archive_only: false,
  source_type: "owner_uploaded_historical_unverified", lines: ["Private fixture: old revenue outlook"] } };

test("private baseline only has explicit memory or PDF routes", () => {
  assert.deepEqual(parseBaselineRequest("/memory test.ns"), { ticker: "TEST" });
  assert.deepEqual(parseBaselineRequest("/research TEST what did my PDF say?"), { ticker: "TEST" });
  assert.equal(parseBaselineRequest("/research TEST refresh news"), null);
  assert.equal(parseBaselineRequest("/stock TEST"), null);
  assert.deepEqual(parseBaselineRequest("/research TEST"), { ticker: "TEST", ownerDefault: true });
});

test("entitlement alone, admin alone, and wrong chat IDs cannot read private baseline", async () => {
  let calls = 0;
  const client = () => ({ rpc: async () => { calls += 1; return { data: [row] }; } });
  assert.equal(await readPrivateBaseline(env, "TEST", { ...requester, userId: "10", chatId: "10" }, client), null);
  assert.equal(await readPrivateBaseline(env, "TEST", { ...requester, chatId: "-41113" }, client), null);
  assert.equal(await readPrivateBaseline({}, "TEST", requester, client), null);
  assert.equal(await readPrivateBaseline(env, "TEST", { ...requester, auth: { ...auth, isAdmin: true, allowedSchemes: [] } }, client), null);
  assert.equal(calls, 0);
  assert.equal(isPrivateBaselineOwner(env, auth, "41113", "41113"), true);
  assert.equal((await readPrivateBaseline(env, "TEST", requester, client)).ticker, "TEST");
  assert.equal(calls, 1);
});

test("historical, current and archive-only states are kept separate", () => {
  const company = { symbol: "TEST.NS", fundamentals: { trailing_pe: 22, quarterly: [{ period: "2026-09-30" }] },
    guidance: [{ verification: "issuer_disclosure", status: "IN_HORIZON", valid_through: "2027-03-31",
      title: "Sourced current outlook", scheme_id: "pharma_cdmo", url: "https://filing.example/test.pdf" }] };
  const text = renderPrivateBaseline(row, company, "2026-12-21", new Date("2026-12-21"));
  assert.match(text, /Historical research notes/);
  assert.match(text, /Private fixture/);
  assert.match(text, /P\/E 22×/);
  assert.match(text, /Sourced current outlook/);
  const old = { ...row, profile: { ...row.profile, archive_only: true } };
  assert.doesNotMatch(renderPrivateBaseline(old, company), /Sourced current outlook/);
});
