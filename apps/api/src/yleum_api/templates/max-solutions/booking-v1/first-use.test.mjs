import assert from "node:assert/strict";
import { test } from "node:test";
import { exerciseFirstUse } from "../scripts/first-use.mjs";
import { bookingRequest } from "../src/lib/booking-client.mjs";

// Exercise the shipped client against a deterministic runtime fixture. The platform
// integration tests cover the real database, permissions and concurrent requests.
test("the booking client submits the selected slot and reads the receipt after reopening", async () => {
  let slot = null;
  let receipt = null;
  const actor = "booking-test-actor";
  function openVisitor() {
    async function runtime(url, options) {
      const { expectedActor, payload } = JSON.parse(options.body);
      assert.equal(expectedActor, actor);
      assert.equal(options.method, "POST");
      assert.equal(options.credentials, "same-origin");
      if (url === "/api/omnia/integrations/booking-agenda") {
        return Response.json({ slots: slot && !receipt ? [slot] : [], appointments: receipt ? [receipt] : [] });
      }
      assert.equal(url, "/api/omnia/integrations/booking-reserve");
      if (!slot || receipt || payload.slot_id !== slot.id) return Response.json({}, { status: 409 });
      receipt = { id: payload.request_id, slot, service_title: "Стрижка", status: "confirmed" };
      return Response.json(receipt);
    }
    return { call: (operation, payload) => bookingRequest(runtime, actor, operation, payload), close() {} };
  }
  await exerciseFirstUse({
    name: "онлайн-запись", openVisitor,
    ownerSetup: {
      openOwner: () => ({ close() {} }),
      async expectUnavailable(visitor) { assert.deepEqual((await visitor.call("agenda")).slots, []); },
      configure() { slot = { id: "appointment-slot", starts_at: "2031-01-01T09:00:00Z" }; },
    },
    async perform(visitor) {
      const before = await visitor.call("agenda");
      assert.deepEqual(before.slots, [slot]);
      const selected = await visitor.call("reserve", { slot_id: before.slots[0].id, request_id: "one-intent" });
      assert.equal(selected.status, "confirmed");
      return selected;
    },
    async expectResult(visitor, expected) {
      const after = await visitor.call("agenda");
      assert.deepEqual(after.appointments, [expected]);
      assert.deepEqual(after.slots, []);
    },
  });
});
