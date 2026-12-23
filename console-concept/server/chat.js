// The Leader chat: the sample conversation, plus what the owner types here.
// No Leader is connected, so nothing answers by itself. "Sample reply" adds a made-up reply with a
// proposal card, so the card flow can be tried. Filing a card changes this process's memory only.

export function createChat(data, formatAt) {
  const initial = data.chat.messages;
  let messages = [];
  let cards = {};
  let seq = 0;

  const find = (id) => {
    for (const m of messages) {
      const p = (m.proposals ?? []).find((x) => x.id === id);
      if (p) return p;
    }
    return null;
  };

  const view = () => messages.map((m) => ({
    ...m,
    proposals: (m.proposals ?? []).map((p) => ({
      ...p,
      status: cards[p.id] ?? p.status,
      filedHere: cards[p.id] === "filed",
    })),
  }));

  function reset() {
    messages = structuredClone(initial);
    cards = {};
    seq = 0;
  }

  function post(text) {
    const t = String(text ?? "");
    if (!t.trim()) return { ok: false, error: "The message is empty." };
    if (t.length > 8000) return { ok: false, error: "The message is too long (more than 8000 characters)." };
    messages.push({ id: "m-owner-" + (++seq), role: "owner", at: formatAt(Date.now()), text: t });
    return { ok: true };
  }

  function sampleReply() {
    seq += 1;
    messages.push({
      id: "m-sample-" + seq,
      role: "leader",
      at: formatAt(Date.now()),
      sample: true,
      text: "记下了。运行列表加一个“只看失败”的筛选，下面是草稿，确认后才会提交。",
      proposals: [{
        id: "p-sample-" + seq,
        kind: "order",
        repo: data.home.places[data.home.places.length - 1],
        labels: [],
        title: "运行列表加“只看失败”的筛选",
        body: "做什么：运行列表加一个筛选，只显示没做成的运行。\n\n做完的标准：点一下筛选，列表里只剩失败的运行；再点一次恢复全部。",
        status: "open",
      }],
    });
    return { ok: true };
  }

  function card(id, action) {
    const p = find(id);
    if (!p) return { ok: false, error: "That card is not in this conversation." };
    if (action === "file") {
      if (p.status === "filed") return { ok: false, error: "That card was filed already." };
      cards[id] = "filed";
    } else if (action === "discard") {
      if (p.status === "filed") return { ok: false, error: "A filed card cannot be discarded." };
      cards[id] = "dropped";
    } else if (action === "restore") {
      delete cards[id];
    } else {
      return { ok: false, error: "Not an action a card takes." };
    }
    return { ok: true, card: id, status: cards[id] ?? p.status };
  }

  reset();
  return { view, post, sampleReply, card, reset };
}
