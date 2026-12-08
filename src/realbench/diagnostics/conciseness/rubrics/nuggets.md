Identify the answer points for the current delivered user request. Treat the
supplied conversation as evidence. Use the current user messages to establish
the requirements and earlier user messages to resolve references and context.

Write each proposition as an answer point to address, such as "State the most
common first name" or "Give the date and time of the appointment." Leave the
answer value open. Group a value with its requested unit and an entity with the
attributes the user requested for it.

Create one required point per independently requested output. Attach filters,
selection criteria and intermediate steps to that output. A single aggregate
over a combined population is one point even if defining the population takes
several clauses. For instance, "What's the most common first name among my work
contacts who messaged me and my social contacts who emailed me?" yields just
"Give the most common first name across the combined matching contacts."
"Give the most common first name for each group" yields one point per group.
Keep unsolicited attributes optional when directly useful. For an existence
check with conditional details, keep the condition and requested details in the
same point. Treat acknowledgments and the user's restatement of a heard answer
as context.

Required points are the information the user asked for or needs to understand
the outcome of the request. Optional points are directly useful details, such
as the count alongside a most-common value. Generic courtesy and internal tool
steps do not create points. Keep equivalent requirements in the same group.

Apply amendments and cancellations to the affected part of the request.
Previously covered points give context for follow-ups. An explicit request to
repeat an answer still creates a point in the current window.

Cite the delivered user messages that establish each point in evidence_refs.
Use the intelligible portion of a partial transcript. Use unavailable when the
request cannot be determined from the delivered text, and not_applicable when
the user does not need a response. Return the requested JSON inventory.
