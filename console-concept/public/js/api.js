// The service's JSON API. Every call that changes something answers with the service's own view
// of what waits, what can be resumed and what the chat holds (dyn), so the page never guesses.
async function call(url, body) {
  const init = body === undefined
    ? { headers: { Accept: "application/json" } }
    : { method: "POST", headers: { "Content-Type": "application/json", Accept: "application/json" }, body: JSON.stringify(body) };
  const res = await fetch(url, init);
  const out = await res.json().catch(() => ({ ok: false, error: "The service answered with something that is not JSON." }));
  if (!res.ok || out.ok === false) throw new Error(out.error ?? "The service refused that.");
  return out;
}

export const bootstrap = () => call("/api/bootstrap");
export const waiting = (body) => call("/api/waiting", body);
export const undo = (seq) => call("/api/undo", { seq });
export const sendChat = (text) => call("/api/chat", { text });
export const sampleReply = () => call("/api/chat/sample-reply", {});
export const proposal = (id, action) => call("/api/proposals", { id, action });
