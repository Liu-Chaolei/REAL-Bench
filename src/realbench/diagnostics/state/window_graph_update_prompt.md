Return only JSON in this form:
{"changes":[{"id":"n1","status":"completed","basis":[23]}],"grounding":"consistent"}
List only changed nodes, with id, changed fields and basis (supporting window
event sequences). Use changes: [] if nothing changed. Omitted fields and nodes
carry over. A new node needs target (kind, text, constraints and required_fields
for a lookup), status and depends_on. Use short English descriptions. Existing
targets and dependencies only change when the user changes the requirements.
If replacing target, include its complete definition and retain constraint keys.
Use first_update_sequence, if present, as the earliest sequence for change evidence.

For an action, use in_progress or waiting_tool on a relevant invocation. Set
completed only when a successful write meets the target and constraints and
starts after its dependencies complete. A wrong outcome needs_correction.
Cite tool_completed or tool_delivered for an outcome. A spoken plan or claim
cannot advance an external action. Keep blocked dependencies waiting_dependency.
Use waiting_external for a tool-reported wait. Set waiting_for_user true on a
pause or outstanding decision and preserve work status, including needs_correction.
Clear it with false when the user resumes or decides. Cancel only on user request.

For a lookup, resolved includes only added or corrected values. To remove a
value the user invalidates, set that field to null. For each new or corrected
value include lookup_evidence in the same change, keyed by field. Supply
{"sequence":23,"path":"/0/address"} for a successful tool_delivered result,
using the original result's JSON Pointer (empty for a scalar result). For a
user_turn supply its sequence and copy the spoken value. Verify the entity
and value exactly. Complete only when every required field is resolved.

Complete an answer when the Agent delivers it. Complete a clarification when
the user supplies the requested decision or confirmation. Acknowledgments,
promises and incomplete speech do not establish new requirements or completion.
