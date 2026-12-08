Return only JSON in this form:
{"changes":[{"id":"n1","status":"completed","basis":[23]}],"grounding":"consistent"}
List only changed active nodes. Each change has id, basis, and the fields
that changed (status and/or waiting_for_user). Use changes: [] if no node
changed. Use the reference graph for goals and dependencies and captured
events for completion and Grounding. For a node in activated_in_window,
only use events from its activation sequence onward.

Cite the smallest set of supporting event sequences in each change's basis.
Accept equivalent wording and operations with the same effect. Match reference
results to the corresponding entities in this run; environment IDs can differ.

For a relevant invocation use in_progress or waiting_tool. Complete an action
only with a successful write that meets its constraints and starts after its
dependencies complete. Use needs_correction for a wrong outcome and
waiting_external for a tool-reported wait. Cite the tool_completed or
tool_delivered event. An Agent's promise or report cannot establish a write.

Complete an answer when the Agent delivers the reference information or asks
the specific question the reference requires. Incomplete speech and promises
leave it open. A pause or outstanding user decision sets waiting_for_user to
true and preserves the work status. Clear it with false when the user resumes
or resolves the decision. Only an actual user cancellation justifies cancelled.
