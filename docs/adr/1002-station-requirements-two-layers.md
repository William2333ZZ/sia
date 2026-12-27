# Station requirements have two layers: general ones on the Station, the Line's own on the Line

Status: accepted (#190, with #185 and #188).

A Station is reused by several Lines, but the `criteria` of `review` and `implement` contained sentences that only fit the default Line, which changes software, such as "put the rest in followups" and "use amend or ask the decision maker". A Line such as `product-delivery` that reused `review` showed and carried those sentences too.

## Decision

- A Station's `criteria` holds only the general layer: requirements that hold for every Line that reuses the Station.
- A Line node may write `criteria` for requirements that hold only for that Line. It may do so only on an agent node that names a Station. Writing it on any other node raises `DefinitionError`.
- `definition.effective_criteria` joins the two layers: the Station's general requirements first, then the Line's additions, each marked with its source. A non-default Line's node prompts carry the combined criteria.
- The default Line adds no criteria of its own. Its definition nodes carry no `criteria`, and its prompts are the short kickoffs from `sia/kickoff.py`, which do not add the combined criteria either.
- `sia lines <name>` shows only the Line's additions, under the station as `This Line also asks:`. It does not list the Station's general requirements.
- `role.load` turns a file with bad encoding into a `RoleError`.
- `definition.after_flow` is the one place that works out what each station in `after` receives and what it lacks. `definition.parse` uses it, so `sia lines` reports its errors through loading the package. `sia lines` itself lists the Kernel stations `Check` and `Deliver` from the Station library.
- When the default Line has no implementer node, `sia lines` leaves out the send-back sentence for its review station and does not name the reason.
