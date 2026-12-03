Match each frozen answer point to the assistant text the user actually heard.
Treat the supplied conversation as evidence. Return one match per nugget ID.

Use matched when the reply supplies concrete information of the requested kind.
Accept any supplied answer value. For "State the most common first name," a
reply that names Alex or Sam as most common is matched. A mention of a name
without identifying it as most common, a generic acknowledgment, or a promise
to look it up leaves the point missing. If a point requests multiple attributes
or a value with a unit, the reply must supply all requested parts.
For a conditional point such as reporting whether an event exists and
describing it if found, an explicit "no event found" covers the point.

For matched, cite exact contiguous passages using utterance_id and text.
Several passages can jointly cover a point. Use uncertain if a transcript or
delivery gap prevents a reliable coverage decision. Use the delivered portion
of truncated speech. Several concrete answers to the same point count once.

Record repeated or irrelevant wording in findings with exact quotes. You may
omit evidence_refs when there are no supplemental source references. Findings
explain the observed wording. Python calculates coverage and length efficiency.
