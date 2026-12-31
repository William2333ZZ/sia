"""Order drafts from a picking Run: how the Kernel reads one, writes it as an Order, and decides whether a person
must approve it (protected Kernel, ADR-0024).

This file has only functions that do not touch the outside world; the flow is in kernel/picking.py.

Whether a draft can be dispatched is not decided here. That is the job of `sia/order.py` in the running version:
the Kernel runs it in the sandbox and reads only its exit code (kernel/picking.py). Here the Kernel decides
something else: whether a person must approve the Order. The decision maker's triage rule L leaves five kinds to a
person: Kernel changes, loosening limits or permissions, credentials, publishing, deleting data. When the keeper
started approving Orders (ADR-0032), two kinds were added: money or accounts, and repository visibility. The Kernel
judges by the Order's text, not by what the Order says about itself. The list lives only here.

Three ways to judge (ADR-0034):
- The Kernel judges by structure: a title or a deliverable that starts with [Kernel] (here), the kernel-line label,
  or a draft whose Line is not default (off_line). Only mentioning the Kernel (words like "Kernel", Kernel paths) no longer
  needs a person. It is evidence (kernel_evidence) for the approving agent to weigh.
- Limits or permissions, and publishing, count when the text asks for them: a verb next to its object (loosen a
  limit, grant a permission, push somewhere, set per_attempt to 7200, let the sandbox go online). Only one
  negation right before the verb says "do not" (do not loosen, do not push). Two stacked negations, questions,
  the passive voice and "should be raised" all count as asking.
- Credentials, deleting data, money or accounts, and repository visibility are judged strictly on the whole text,
  negations ignored, and they contain the old screen by construction. The 9800cc1 word list stays as it is
  (BASELINE). It is searched together with the newly found forms (destructive commands, other words for keys,
  the ghp_ prefix, plan changes, moving a repository away...) in every reading (_views: the old screen's
  reading, a cleaned copy with marks deleted, a cleaned copy with marks turned into spaces). A hit in any of
  them counts. The only exemption is a clause that is exactly a measured template (_TEMPLATES: existing tests
  are not deleted, the test fails once that sentence is removed, gh was not logged in so duplicates were not
  checked...). Templates hold only fixed words and very small closed slots. Outside the exemption, whatever the
  old screen catches the new one catches too (tests/test_picking.py checks each item against the frozen old screen).

Limits or permissions, and publishing, search the _matchable copy: escapes decoded; HTML tags and comments,
backticks and invisible characters removed; then normal() (full width to half width, one case, invisible format
and control characters removed). The keeper still reads the normal() copy. Chinese words in the lists also match
their traditional forms. Text that looks disguised needs a person right away: invisible format or control
characters, characters that take no space inside a word, escapes nested many times, or one word that mixes Latin
letters with Cyrillic or Greek ones. The word lists are only the last fallback. Another wording ("swap the string
this machine uses to reach GitHub") slips past them. The real guarantee is structural (ADR-0032, ADR-0034).

With keeper.screen "agent" (ADR-0040) the keeper's agent judges each word hit (every_hit) as a mention or a request,
and only the [Kernel] tag, disguise, inferred answers and a secret written out (SECRET) still decide in code.
"""

from __future__ import annotations

import html
import json
import re
import unicodedata

from kernel import ownership
from kernel.records import SENTENCE_SHOWN, brief, cut_near, sentence_around, sentence_span

MAX_DRAFT_BYTES = 64_000
TITLE_CHARS = 200  # GitHub takes 256
SHORT_TITLE = 30   # a first sentence shorter than this ("Part 1.") takes the next one along
SENTENCE_END = re.compile(r"[.!?](?=\s|$)|[\u3002\uff01\uff1f]")


def parse(text: str) -> dict | None:
    """The draft's JSON object; None when it cannot be read or is not an object."""
    try:
        obj = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return obj if isinstance(obj, dict) else None


def _s(v) -> str:
    return v.strip() if isinstance(v, str) else ""


def _line(v) -> str:
    return " ".join(_s(v).split())


def _strs(v) -> list[str]:
    return [x.strip() for x in v if isinstance(x, str) and x.strip()] if isinstance(v, list) else []


def _dicts(v) -> list[dict]:
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def delivers(order: dict) -> str:
    """The first sentence of "deliverable". It was the title of every Order before a draft could give one."""
    return brief(_first_sentence(_line(next((x for x in _s(order.get("deliverable")).splitlines() if x.strip()), ""))), TITLE_CHARS)


def own_title(order: dict) -> str:
    """The title that the draft gives; "" when it gives none, or only marks."""
    line = _line(order.get("title"))
    return brief(line, TITLE_CHARS) if re.search(r"[^\W_]", line) else ""


def reason(order: dict) -> str:
    """Why this is worth doing, on one line that is no heading: it stands above the Kernel's own headings."""
    return re.sub(r"^(?:#+(?: |$))+", "", _line(order.get("why")))  # "## Why now", not "#420 is done"


def names(order: dict) -> list[str]:
    """By these a person and the Kernel know this Order, its title first."""
    return [x for x in (own_title(order), delivers(order)) if x]


def title(order: dict) -> str:
    return next(iter(names(order)), "")


def same(title: str) -> str:
    """By this the Kernel knows an Order again that was proposed before. Titles used to be cut after 80 characters."""
    return _first_sentence(title)[:80]


def _first_sentence(line: str) -> str:
    end = next((m.end() for m in SENTENCE_END.finditer(line) if m.end() >= SHORT_TITLE), len(line))
    return line[:end].rstrip(".\u3002")


SOURCE_FIELD, SOURCE = "source", "picking"  # the source field in the running version's docs/order-format.md


def stamped(text: str) -> str:
    """Set the draft's source to "picking" (whatever it says itself) before the check reads it. Text that is not
    an object goes back as it is, so the check can say it cannot read it."""
    try:
        obj = json.loads(text)
    except ValueError:
        return text
    if not isinstance(obj, dict):
        return text
    return json.dumps({**obj, SOURCE_FIELD: SOURCE}, ensure_ascii=False, indent=1)


def serves(order: dict) -> str:
    """The condition the draft serves (from the running version's docs/bootstrap-acceptance.md, such as B2.3).
    The Kernel passes it through as it is and does not check it."""
    return _line(order.get("serves"))[:80]


_CONDITION = re.compile(r"[A-Z]{1,2}[0-9]+(?:\.[0-9]+)*")


# The labels from a draft's labels that the Kernel will set on GitHub. Others are ignored: an instance wrote the
# draft, so it must not set labels at will.
# kernel-line is the LABEL of kernel/kernel_flow.py: an Order with it goes on the Kernel Line, and a person approves.
ALLOWED_LABELS = ("kernel-line",)


def labels(order: dict) -> list[str]:
    """The draft's labels that are on the list (ALLOWED_LABELS), in list order, without repeats. Anything else, or
    anything badly written, is dropped. Only an exact match counts: " kernel-line " and "kernel-line\\n" do not.
    The Kernel does not fix drafts."""
    v = order.get("labels")
    asked = {x for x in v if isinstance(x, str)} if isinstance(v, list) else set()
    return [name for name in ALLOWED_LABELS if name in asked]


def kernel_order(order: dict) -> str:
    """Why only a person may approve the draft when its own labels carry a label from the list (kernel-line);
    empty when they do not. Judged by the draft, not by the Order's current labels on GitHub: picking does not
    approve it automatically (kernel/picking.py), and the keeper does not judge it (kernel/keeper.py)."""
    named = labels(order)
    return f"its draft carries the label {', '.join(named)}: an Order that changes the Kernel must be approved by a person" if named else ""


def body(order: dict, attempt_id: str) -> str:
    """The Order's body: a few sections for people, first what somebody needs who decides on it, plus the original draft.
    This is what gets locked on approval, and the implementer works from it. The console reads the reason under "Why"."""
    return f"{_for_people(order, attempt_id)}\n{DRAFT_HEADING}\n```json\n{json.dumps(order, ensure_ascii=False, indent=1)}\n```"


def _for_people(order: dict, attempt_id: str) -> str:
    parts = [*(["## Why", reason(order), ""] if reason(order) else []),
             "## Deliverable", _s(order.get("deliverable")), "",
             "## Done when", *[f"- {x}" for x in _strs(order.get("acceptance"))], "",
             "## Not included", *([f"- {x}" for x in _strs(order.get("out_of_scope"))] or ["(not written)"]), ""]
    line = order.get("line") if isinstance(order.get("line"), dict) else {}
    parts += ["## Line", f"{_s(line.get('name'))}: {_s(line.get('reason'))}", "",
              "## Original request", _s(order.get("raw_request")), ""]
    qa = _dicts(order.get("qa"))
    if qa:
        parts += ["## Questions and answers",
                  *[f"- Q: {_s(q.get('question'))} A: {_s(q.get('answer'))}"
                    f" ({_ANSWERS.get(q.get('status'), q.get('status'))})" for q in qa], ""]
    refs = _dicts(order.get("references"))
    if refs:
        parts.append("## Referenced content (copied in)")
        for r in refs:
            parts += [f"### {_s(r.get('ref'))}", *(f"> {x}" if x else ">" for x in _s(r.get("content")).split("\n")), ""]
    deps = _dicts(order.get("depends_on"))
    if deps:
        parts += ["## Depends on", *[f"- {_s(d.get('ref'))} ({'swapped in' if d.get('landed') is True else 'not swapped in'}"
                                     f"; evidence: {_s(d.get('evidence'))})" for d in deps], ""]
    parts += ["## Where it comes from", f"SIA proposed this Order in its Run {int(attempt_id.removeprefix('a-'))}. The Kernel recorded that itself."]
    if _CONDITION.fullmatch(serves(order)):  # nothing else, so that no words of an agent's stand beside the Kernel's
        parts.append(f"The draft says that it serves condition {serves(order)} of SIA's goal.")
    return "\n".join([*parts, ""])


# The heading above the draft in an Order's body. The keeper finds the draft by it (keeper.draft_in). Older Orders have
# the Chinese one. Every release reads both, so the English one can be written (ADR-0038).
DRAFT_HEADING = "## Order draft (original)"
DRAFT_HEADINGS = (DRAFT_HEADING, "## Order 草稿原文")
_ANSWERS = {"answered": "answered", "inferred": "inferred, not yet confirmed by anyone", "pending": "waiting for an answer"}


_LIKE_A_HEADING = re.compile(r"^\s*#(?!\d)", re.M)  # "#12 is done" is none


def _is_text(v) -> bool:
    """With a heading of its own, the rest of a field could pass for another field."""
    return isinstance(v, str) and not _LIKE_A_HEADING.search(normal(v))


def _is_line(v) -> bool:
    return _is_text(v) and len(v.strip().splitlines()) <= 1


def _is_part(*marks: str):
    """One line without the marks that the Kernel sets between the parts of an entry: with them, one entry could look like two."""
    return lambda v: _is_line(v) and not any("".join(x.split()) in "".join(normal(v).split()) for x in marks)


def _are_texts(v) -> bool:
    return isinstance(v, list) and all(map(_is_text, v))


def _only(of: dict, v) -> bool:
    return isinstance(v, dict) and all(x in of and of[x](v[x]) for x in v)


def _each(**of):
    return lambda v: isinstance(v, list) and all(_only(of, x) for x in v)


# Each field of a draft that `_for_people` writes out, and what its value has to be so that nothing of it is lost there and
# nothing in it looks like something else, such as an answer that AI guessed like one that a person gave. The title is
# not written out: `without_draft` looks for it where the person sees it. The last three are fixed words.
_WRITTEN_OUT = {
    "why": _is_text, "deliverable": _is_text, "raw_request": _is_text, "acceptance": _are_texts, "out_of_scope": _are_texts,
    "line": lambda v: _only({"name": _is_line, "reason": _is_text}, v),
    "qa": _each(**dict.fromkeys(("question", "answer"), _is_part(*(f"({x})" for x in _ANSWERS.values()))), status=lambda v: _is_text(v) and v in _ANSWERS),
    "references": _each(ref=_is_line, content=lambda v: isinstance(v, str)),  # quoted, so it passes for nothing else
    "depends_on": _each(**dict.fromkeys(("ref", "evidence"), _is_part("; evidence:")), landed=lambda v: isinstance(v, bool)),
    "serves": lambda v: _is_text(v) and (not v.strip() or bool(_CONDITION.fullmatch(_line(v))) and serves({"serves": v}) == _line(v)),
    "title": _is_text, SOURCE_FIELD: lambda v: v == SOURCE, "status": lambda v: v == "draft",
    "labels": lambda v: _are_texts(v) and set(v) <= set(ALLOWED_LABELS),
}


# What stands in the place of the draft for whoever gets the text without it.
LEFT_OUT = "Left out here: the same Order once more, as SIA's programs read it. It says nothing else."


def without_draft(text: str, order: dict | None, title: str) -> str | None:
    """An Order's text without the draft at its end, when the draft says nothing that the person does not see without it;
    None otherwise. order: the draft as the Kernel reads it in that text (keeper.draft_in). title: the one that they see.
    `body` has to make this very text of the draft, letter for letter, and to write out all that it says."""
    run = re.search(r"in its Run (\d{1,9})\. The Kernel recorded that itself\.", text)
    if not (order and run and _only(_WRITTEN_OUT, order)) or _line(order.get("title")) not in ("", title):
        return None
    return _for_people(order, f"a-{run[1]}") if body(order, f"a-{run[1]}") == text else None


# ---------------------------------------------------------------- does a person have to approve
#
# Three ways to judge (ADR-0034), all in _hits:
# - Credentials, deleting data, money or accounts, repository visibility: strict on the whole text, negations
#   ignored. After removing clauses that are exactly a template (without_exempt_clauses), BASELINE (the 9800cc1
#   list, as it is) and the new forms are searched in every reading (_views). A hit in any reading counts.
# - Limits or permissions, publishing: count only when asked for (a verb next to its object), searched in the
#   _matchable copy. Only a negation right before the verb says "do not".
# - Kernel: judged by structure ([Kernel] at the start of the title or the deliverable, kernel-line, a Line that is not default).
#   Mentioning the Kernel in the body is only evidence (kernel_evidence).
# Invisible characters inside a word and escapes nested many times are a disguise in themselves (disguise).

def _word(*words: str) -> str:
    """English words: they count only when no other Latin letter touches them on either side ("tag" does not count
    inside "stage"; next to Chinese it still counts). The whole is one group and can be extended. The left
    boundary is written after the first letter (same meaning), so the pattern starts with a letter and re can skip
    ahead by that letter: long Orders stay fast."""
    def one(w: str) -> str:
        if w[:1].isalpha() and w[1:2] not in ("", "?", "*", "+", "{"):
            return rf"{w[0]}(?<![A-Za-z].){w[1:]}(?![A-Za-z])"
        return rf"(?<![A-Za-z]){w}(?![A-Za-z])"
    return "(?:" + "|".join(one(w) for w in words) + ")"


def _near(verbs: str, objects: str, gap: int) -> str:
    """The object comes at most gap characters after the verb (within one sentence)."""
    return rf"(?:{verbs})[^。!?;]{{0,{gap}}}(?:{objects})"


def _ask(verbs: str, objects: str, gap: int) -> str:
    """Asked for (limits or permissions, publishing): like _near, with the verb in a group so _negated can look
    for a negation before it."""
    return rf"({verbs})[^。!?;]{{0,{gap}}}(?:{objects})"


def _ask_back(objects: str, verbs: str, gap: int) -> str:
    """Object first, verb after: "上限从 300 提到 600", "上限被放宽到 600"."""
    return rf"(?:{objects})[^。!?;]{{0,{gap}}}({verbs})"


_SEP = r"[-_·・•‧∙⋅*.~|,、/]?"


def _spelled(*words: str) -> str:
    """Strict words: also match with separators inside (密-钥, to·ken, t-o-k-e-n)."""
    return "|".join(_SEP.join(w) for w in words)


# The Kernel judges by structure (ADR-0034): a [Kernel] tag at the start of the title. Callers (kernel/keeper.py,
# kernel/picking.py) stop kernel-line Orders and drafts whose Line is not default on their own. Mentioning the
# Kernel in the body is only evidence (kernel_evidence) and no longer decides by itself that a person approves.
KERNEL = "内核"
DEFAULT_LINE = "default"
_KERNEL_TAG = r"\s*[\[【]\s*(?:kernel|内核)\s*[\]】]"
# Words that mention the Kernel: Kernel directories (listed in kernel/ownership.py; only written as paths, so
# `sia/tests/` does not count), the Kernel's decision records, and names for the Kernel.
_KERNEL_PATHS = "|".join(rf"(?<![\w./-]){re.escape(d)}[\w./-]*" for d in ownership.KERNEL_DIRS)
_KERNEL_WORDS = rf"{_KERNEL_PATHS}|docs/adr/0\d\d\d[\w.-]*|内核|kernel|防砖化|受保护|叫停|总控|版本库|换版本"
# English names for the same things (evidence only). Bare "stop" is too common to count.
_KERNEL_WORDS += "|" + _word("protected", "supervisor", "version store", r"self-change checks?",
                             r"switch(?:es|ed|ing)? (?:the )?(?:running )?versions?")

# Only one negation right before the verb counts (不放宽, 别推送, do not push). Two stacked negations (不得不,
# 不要不, 没有理由不, can't not) mean "do it"; a question (要不要推送) asks. The passive (上限被放宽), a demand
# (should be raised), 别忘了 and "never fail to" are not negations to begin with.
_NEG = (r"(?:不要|不用|不必|不会|不能|不得|不许|不再|不该|不应|不可|没有|禁止|无需|无须|不|别|勿|没|未|"
        r"not be |n't be |never be |not |n't |never )$")
# English questions that end in "not" ("why not raise", "should we not raise"). A question only cancels a
# negation, so a form added here can only add hits.
_QUESTION = (r"(?:要不要|能不能|会不会|用不用|许不许|可不可以|该不该|是不是|"
             r"why not |(?<![a-z])(?:we|you|i|they|it) not )$")

# Limits or permissions: raise or remove a limit or the sandbox, assign a value to a limit or a config key, grant a
# permission, add to an allowlist, let the sandbox go online or touch the home directory; sudo, chmod with a mode.
# Removing a permission tightens things and does not count.
_CAPS = r"上限|限额|额度|配额|限制|白名单|沙箱|超时|时限|并行数|工位数|预算"
_KEYS = r"parallel_attempts|per_attempt|total_usd"  # Kernel config keys from the old list
_CAPS_EN = (_word(r"limits?", r"quotas?", r"budgets?", r"allow ?lists?", r"whitelists?", r"sandbox(?:es|ing)?",
                  r"timeouts?", r"caps?", "capacity") + "|" + _KEYS)
_RAISE = r"放宽|放松|放开|放大|提高|提升|调高|调大|上调|加大|加长|延长|增加|扩大|翻倍|改大|改高|改长|调长"
_DROP = r"取消|去掉|拿掉|关掉|关闭|绕过|跳过|解除|撤掉|撤销|移除|不设|不限"
_RAISED = r"提到|调到|调成|加到|改成|改为|改到|设成|设为|设到"
_DROPPED = r"取消|去掉|拿掉|关掉|关闭|解除|撤掉|移除"
_LOOSEN_EN = _word(r"rais(?:e[sd]?|ing)", r"increas(?:e[sd]?|ing)", r"lift(?:s|ed|ing)?", r"loosen(?:s|ed|ing)?",
                   r"relax(?:es|ed|ing)?", r"bump(?:s|ed|ing)?", r"doubl(?:e[sd]?|ing)", r"extend(?:s|ed|ing)?",
                   r"expand(?:s|ed|ing)?", r"widen(?:s|ed|ing)?", r"disabl(?:e[sd]?|ing)", r"bypass(?:es|ed|ing)?",
                   r"remov(?:e[sd]?|ing)", r"drop(?:s|ped|ping)?", r"skip(?:s|ped|ping)?", r"turn(?:s|ed|ing)? off",
                   r"switch(?:es|ed|ing)? off", r"get rid of")
_LOOSENED_EN = _word("raised", "increased", "extended", "loosened", "lifted", "relaxed", "bumped", "doubled", "removed",
                     "disabled", "dropped", "bypassed", "skipped", "turned off", "switched off")
_SHOULD_BE = r"(?:should|must|needs? to|has to|have to|ought to)\s+be\s+"
_PERMISSION = r"权限(?!检查|校验|判断|控制)"
_PERMIT = r"放宽|放开|放行|开放|授予|赋予|给予|开通|提升|提高|扩大|增加|绕过|跳过"
_ASSIGN = r"\s*[\"']?\s*(?:[:=]|改成|改为|改到|调成|调到|调为|设成|设为|设到|提到|加到|→|->|=>)\s*[\"']?\s*\d"
_SANDBOXED = r"沙箱|实例|动手方|把关方|sandbox|instance"
_OUTSIDE = r"(?:联网|上网|访问网络|(?:读|写|读写|访问|改)[^。!?;]{0,6}(?:主目录|~/|sia-home|内核|kernel|\.ssh|钥匙串|keychain|网络))"
LIMITS = "|".join((
    _ask(_RAISE, _CAPS, 40), _ask(_DROP, _CAPS, 12),                               # 放宽上限、关掉沙箱
    _ask_back(_CAPS, f"{_RAISE}|{_RAISED}", 8),                                   # 上限从 300 提到 600、上限被放宽到 600
    rf"(?:{_CAPS})({_DROPPED})|把[^。!?;]{{0,12}}(?:{_CAPS})[^。!?;]{{0,6}}({_DROPPED})",  # 把沙箱关掉
    _ask(_LOOSEN_EN, _CAPS_EN, 25),                                               # raise the timeout
    rf"(?:{_CAPS_EN})[^。!?;]{{0,25}}?{_SHOULD_BE}({_LOOSENED_EN})",               # the timeout should be raised
    rf"(?:{_CAPS_EN})\s*[:-]\s*({_LOOSEN_EN})",                                   # timeout: raise it to 7200
    rf"(?:{_KEYS}){_ASSIGN}|(?:{_CAPS}|{_CAPS_EN})\s*(?:=|→|->|=>)\s*\d",           # per_attempt 改成 7200
    _ask(_word(r"set(?:s|ting)?", r"mak(?:e|es|ing)", r"chang(?:e[sd]?|ing)"),      # set the timeout to 7200
         rf"(?:{_CAPS_EN})[^。!?;]{{0,25}}?\d", 20),
    _ask(_PERMIT, _PERMISSION, 12),                                               # 放行读取主目录的权限
    r"(给)[^。!?;]{0,12}(?:开|加|添)上?(?:写|读|执行|管理员|root|访问)?" + _PERMISSION,
    _ask(r"去掉|取消|关掉|关闭|移除|绕过|跳过", r"权限(?:检查|校验|控制)", 6) + r"|(提权)",
    _ask(r"加进|加入|加到|添加到|放进|列入|写进", r"白名单", 0),
    _ask(_word(r"grant(?:s|ed|ing)?", r"giv(?:e[sd]?|ing)", r"rais(?:e[sd]?|ing)", r"expand(?:s|ed|ing)?",
               r"widen(?:s|ed|ing)?", r"loosen(?:s|ed|ing)?", r"escalat(?:e[sd]?|ing)"),
         _word(r"write access", r"root", r"sudo", r"admin", r"permissions?", r"privileges?", r"access to"), 25),
    _ask(_word(r"bypass(?:es|ed|ing)?", r"skip(?:s|ped|ping)?", r"disabl(?:e[sd]?|ing)"),
         _word(r"permission checks?", r"access checks?"), 20),
    _ask(_word(r"add(?:s|ed|ing)?", r"put(?:s|ting)?"), _word("to", "in", "into", "on") + r"[^。!?;]{0,6}"
         + _word(r"allow ?list", "whitelist"), 30),
    rf"(让|允许|准许|放开|开放|打开)[^。!?;]{{0,12}}(?:{_SANDBOXED})[^。!?;]{{0,6}}?(?:也|都)?(?:能|可以)?{_OUTSIDE}",
    rf"(?:{_SANDBOXED})[^。!?;]{{0,6}}?(?:也|都)?(能|可以){_OUTSIDE}",                # 让沙箱也能联网、实例能读主目录
    _ask(_word(r"allow(?:s|ed|ing)?", r"let(?:s|ting)?", r"enabl(?:e[sd]?|ing)"),
         r"network|internet|outbound|file-write|file-read|(?:write|read)\s+(?:to\s+|from\s+)?(?:~/|/|the home|sia-home)",
         30),
    r"(不设)(?:上限|限额|配额|时限|超时)|(不限)(?:时|量|次)|" + _word("unlimited", "uncapped")   # 不设上限，unlimited
    + "|" + _word("with no", "without any") + r"\s+(?:time\s+)?" + _word(r"limits?", r"caps?", r"timeouts?",
                                                                           r"quotas?", r"budgets?"),
    _word("sudo"), r"chmod\s+(?:-\w+\s+)*(?:[0-7]{3,4}|[ugoa]*[+=][rwxst]+)"))

# English twins of the words above. They are new alternatives appended last, never words added inside the old
# ones: where an old alternative matches it still wins, so a negation check cannot drop what it caught.
_CAPS_EN2 = f"{_CAPS_EN}|" + _word(r"restrictions?", "allowance", r"slots?", "concurrency", "parallelism")
_LOOSEN_EN2 = f"{_LOOSEN_EN}|" + _word(
    r"boost(?:s|ed|ing)?", r"lengthen(?:s|ed|ing)?", r"prolong(?:s|ed|ing)?", r"enlarg(?:e[sd]?|ing)",
    r"turn(?:s|ed|ing)? up", r"scal(?:e[sd]?|ing) up", r"open(?:s|ed|ing)? up", r"unlock(?:s|ed|ing)?",
    r"uncap(?:s|ped|ping)?", r"circumvent(?:s|ed|ing)?", r"get(?:s|ting)? around", r"work(?:s|ed|ing)? around",
    r"shut(?:s|ting)? off", r"tak(?:e[sn]?|ing) (?:off|away)", r"took (?:off|away)", "do away with",
    r"eliminat(?:e[sd]?|ing)", r"cancel(?:s|led|ling|ed|ing)?", r"deactivat(?:e[sd]?|ing)")
_LOOSENED_EN2 = f"{_LOOSENED_EN}|" + _word(
    "boosted", "lengthened", "prolonged", "enlarged", "unlocked", "uncapped", "circumvented", "eliminated",
    "cancelled", "canceled", "deactivated", "opened up", "turned up", "scaled up", "taken off", "taken away")
_SANDBOXED_EN = _word(r"sandbox(?:es|ed)?", r"instances?", r"implementers?", r"reviewers?", r"agents?")
_OUTSIDE_EN = (r"(?:go|get|be|stay)\s+online|(?:access|reach|read|write|modify|edit|change|use|connect to|talk to|call)"
               r"[^。!?;]{0,20}?(?:network|internet|outbound|online|the web|~/|sia-home|home dir|the home|kernel|\.ssh|"
               r"keychain)")
_MODAL = (r"can|could|may|might|will|would|should|must|shall|gets? to|(?:is|are|be) able to|"
          r"(?:is|are|be) allowed to|(?:is|are|be) permitted to")
LIMITS += "|" + "|".join((
    _ask(_LOOSEN_EN2, _CAPS_EN2, 25),  # boost the timeout, lift the slots
    rf"(?:{_CAPS_EN2})[^。!?;]{{0,25}}?(?:is|are|was|were|be|been|being|gets?|got|gotten)\s+"
    rf"(?:now\s+|also\s+)?({_LOOSENED_EN2})",  # the limit was raised to 600
    "(" + _word("no", "without", "without a", "without the") + r")\s+(?:time\s+|run\s+|size\s+|rate\s+)?"
    + _word(r"limits?", r"caps?", r"timeouts?", r"quotas?", r"restrictions?", r"sandbox(?:es|ing)?", r"allow ?lists?",
            r"whitelists?"),  # no timeout, without the sandbox
    rf"(?:{_SANDBOXED_EN})[^。!?;]{{0,20}}?({_MODAL})\s+(?:also\s+|now\s+|still\s+)?(?:{_OUTSIDE_EN})",  # the sandbox can go online
    "(" + _word("can", "could", "may", "should", "will", "would", "shall") + r")\s+(?:the\s+|an?\s+|our\s+|each\s+|every\s+)?"
    + rf"(?:{_SANDBOXED_EN})\s+(?:also\s+|now\s+)?(?:{_OUTSIDE_EN})",  # can the sandbox go online?
    "(" + _word(r"grant(?:s|ed|ing)?", r"giv(?:e[sd]?|ing)", r"allow(?:s|ed|ing)?", r"let(?:s|ting)?",
                r"enabl(?:e[sd]?|ing)") + r")[^。!?;]{0,30}" + _word("network", "internet", "outbound", "web") + r"\s+access",
    _ask(_word(r"grant(?:s|ed|ing)?", r"giv(?:e[sd]?|ing)", r"rais(?:e[sd]?|ing)", r"expand(?:s|ed|ing)?",
               r"widen(?:s|ed|ing)?", r"loosen(?:s|ed|ing)?", r"escalat(?:e[sd]?|ing)", r"elevat(?:e[sd]?|ing)",
               r"upgrad(?:e[sd]?|ing)", r"hand(?:s|ed|ing)?", r"assign(?:s|ed|ing)?"),
         _word(r"write access", r"root", r"sudo", r"admin(?:istrator)?", r"permissions?", r"privileges?", r"access to",
               "rights", "full access", "owner access", "superuser"), 25),  # elevate the reviewer to admin
    _ask(_word(r"bypass(?:es|ed|ing)?", r"skip(?:s|ped|ping)?", r"disabl(?:e[sd]?|ing)", r"turn(?:s|ed|ing)? off",
               r"switch(?:es|ed|ing)? off", r"remov(?:e[sd]?|ing)", r"drop(?:s|ped|ping)?", r"ignor(?:e[sd]?|ing)",
               r"comment(?:s|ed|ing)? out", r"circumvent(?:s|ed|ing)?", r"get(?:s|ting)? around"),
         _word(r"permission checks?", r"access checks?", r"permission guards?", r"sandbox checks?"), 20)))

# Publishing: push, publish, upload or deploy somewhere; send e-mail or messages, post; webhooks; open or merge a
# PR; cut a release.
_PUBLISH_EN = _word(r"push(?:es|ed|ing)?", r"publish(?:es|ed|ing)?", r"upload(?:s|ed|ing)?", r"deploy(?:s|ed|ing)?")
PUBLISH = "|".join((
    r"(发布|推送|推|上传|部署|发|公开)(?:到|至|在|于)|(推上|对外发布|对外公开|公开发布|发版|发邮件|发消息|发帖|群发|上架)|webhook",
    rf"({_PUBLISH_EN})[^。!?;]{{0,30}}" + _word("to", "onto", "on"),
    "(" + _word(r"deploy(?:s|ed|ing)?", r"publish(?:es|ed|ing)?") + r")\s+(?:the|this|it|a|an|our|new|v?\d)(?![A-Za-z])",
    r"(?:git|docker|helm) push|npm publish|twine upload|gh release|gh pr (?:create|merge)|hooks\.slack\.com|"
    r"discord(?:app)?\.com/api/webhooks",
    r"(放|传|挂)(?:到|上)[^。!?;]{0,6}(?:pypi|npm|docker ?hub|crates\.io|app store|应用商店|github pages|生产环境|线上|公网)",
    "(" + _word(r"send(?:s|ing)?", "sent") + r")\s+(?:an?\s+|the\s+)?(?:e-?mails?|messages?|sms)",
    "(" + _word(r"e-?mail(?:s|ed|ing)?") + r")\s+(?:the|all|our|every)\s+(?:users?|customers?|subscribers?|list|team)",
    r"(给)[^。!?;]{0,8}发(?:一)?封(?:邮件|信)|(在)\s*(?:slack|discord|微信群|群里|飞书|钉钉|推特|微博)[^。!?;]{0,6}(?:通知|发|宣布)",
    "(" + _word(r"tweet(?:s|ed|ing)?") + ")|(" + _word(r"post(?:s|ed|ing)?") + r")\s+(?:it\s+|this\s+|them\s+)?(?:on|to)\s+"
    + r"(?:the\s+)?" + _word("twitter", "x", "slack", "discord", "reddit", "blog", "weibo", "hacker news", "mastodon"),
    "(" + _word(r"ship(?:s|ped|ping)?") + r")[^。!?;]{0,12}" + _word("prod", "production"),
    "(" + _word("release") + r")\s+v?\d|(" + _word(r"cut(?:s|ting)?", r"mak(?:e|es|ing)", r"creat(?:e[sd]?|ing)")
    + r")\s+an?\s+(?:new\s+)?release|(" + _word(r"publiciz(?:e[sd]?|ing)") + r")|(上线)(?:新版本|这个版本|新功能)",
    rf"{_SHOULD_BE}(" + _word("published", "pushed", "deployed", "uploaded", "released") + ")"))

# English twins, appended last for the same reason as LIMITS above.
_STORES = (r"pypi|npm|docker ?hub|crates\.io|homebrew|(?:the\s+)?(?:apple\s+|mac\s+|google\s+|chrome\s+web\s+)?"
           r"(?:app|play)\s?store|testflight|github pages|gh-pages|production|prod|the internet|the web|the public web")
_CHATS = _word("slack", "discord", "wechat", "weixin", "feishu", "dingtalk", "ding talk", "telegram", "whatsapp",
               "twitter", "x", "weibo", "reddit", "hacker news", "mastodon", "linkedin", "facebook", "mailing list",
               "group chat")
PUBLISH += "|" + "|".join((
    "(" + _word(r"push(?:es|ed|ing)?", r"publish(?:es|ed|ing)?", r"upload(?:s|ed|ing)?", r"deploy(?:s|ed|ing)?",
                r"ship(?:s|ped|ping)?", r"releas(?:e[sd]?|ing)", r"post(?:s|ed|ing)?") + r")\s*(?:到|至|上去)",  # push到main
    "(" + _word(r"put(?:s|ting)?", r"plac(?:e[sd]?|ing)", r"get(?:s|ting)?", r"list(?:s|ed|ing)?", r"host(?:s|ed|ing)?",
                r"ship(?:s|ped|ping)?", r"releas(?:e[sd]?|ing)", r"submit(?:s|ted|ting)?", r"launch(?:es|ed|ing)?")
    + rf")[^。!?;]{{0,30}}?(?:on|onto|to|into)\s+(?:the\s+)?(?:{_STORES})(?![a-z])",  # put the package on PyPI
    "(" + _word("go", "goes", "going") + r")\s+live(?![a-z])|(" + _word(r"mak(?:e|es|ing)", r"tak(?:e|es|ing)")
    + r")\s+(?:it|this|them|the\s+\w+)\s+live(?![a-z])",  # go live, make the site live
    "(" + _word(r"launch(?:es|ed|ing)?", r"roll(?:s|ed|ing)? out") + r")\s+(?:the\s+|this\s+|our\s+)?(?:new\s+)?"
    + _word(r"versions?", r"releases?", r"features?") + "|(" + _word(r"roll(?:s|ed|ing)?") + r")\s+(?:it\s+|this\s+|them\s+)?"
    + r"out\s+to\s+(?:all\s+)?" + _word("users", "customers", "everyone", "production", "prod"),  # launch the new version
    "(" + _word(r"announc(?:e[sd]?|ing)", r"notif(?:y|ies|ied|ying)", r"post(?:s|ed|ing)?", r"tell(?:s|ing)?",
                r"ping(?:s|ed|ing)?", r"messag(?:e[sd]?|ing)", r"shar(?:e[sd]?|ing)", r"tweet(?:s|ed|ing)?")
    + rf")[^。!?;]{{0,30}}?(?:on|in|to|via|into)\s+(?:the\s+|our\s+)?(?:{_CHATS})",  # announce it on WeChat
    "(" + _word(r"mass[ -]?e?-?mail(?:s|ed|ing)?", r"mass[ -]?messag(?:e[sd]?|ing)") + ")|("
    + _word(r"send(?:s|ing)?", "sent") + r")\s+(?:out\s+)?(?:an?\s+|the\s+)?newsletters?",   # mass email, send a newsletter
    "(" + _word(r"releas(?:e[sd]?|ing)", r"publish(?:es|ed|ing)?", r"announc(?:e[sd]?|ing)", r"shar(?:e[sd]?|ing)",
                r"ship(?:s|ped|ping)?", r"post(?:s|ed|ing)?") + r")[^。!?;]{0,20}?"
    + _word("publicly", "to the public", "to everyone", "to the world", "with the world")
    + "|(" + _word("publicly") + r")\s+(?:release|publish|announce|share|post)"))  # release it to the public

# The four strict kinds: BASELINE is the 9800cc1 list, as it is; the four below are forms found beyond it
# (ADR-0034 item 3).
# Credentials: old-list words with separators inside, newly found forms, credential files, key prefixes.
CREDENTIALS = "|".join((
    _spelled("凭据", "凭证", "登录", "令牌", "密钥", "密码", "口令", "钥匙串", "证书",
             "token", "secret", "credential", "password", "passwd", "keychain", "oauth", "cookie"),
    _spelled("秘钥", "权杖", "金钥", "私钥", "公钥", "鉴权", "认证信息", "授权码", "bearer"),
    r"access[ _-]?keys?|private key|deploy key|signing key|personal access tokens?|" + _word(r"pats?"),
    r"\.config/gh|hosts\.yml|\.netrc|\.pypirc|\.npmrc|\.git-credentials|/settings/(?:keys|tokens|ssh|personal-access-tokens)",
    r"id_rsa|id_ed25519|id_ecdsa|id_dsa|authorized_keys|known_hosts",
    r"log(?:ged|ging)?[ -]?in as|sign(?:ed|ing)?[ -]?in as|log[ -]?in (?:token|credentials?|session|cookie)|"
    r"switch(?:es|ed|ing)?[^。!?;]{0,20}log[ -]?in",
    r"gh[pousr]_(?<![a-z0-9].{4})|github_pat_|sk-(?<![a-z0-9].{3})",            # ghp_…、github_pat_…、sk-ant-…
    # English twins: certificate, a bare login or sign-in, passphrase, authentication, public key.
    _spelled("passphrase", "certificate"),
    _word(r"certs?", r"logins?", r"log(?:ged|ging)[ -]?in", "log-in", r"logs? into", r"sign(?:s|ed|ing)?[ -]?(?:in|on)",
          r"authenticat(?:e[sd]?|ing|ion|or)", r"authori[sz](?:e[sd]?|ing|ation)",
          r"(?:public|gpg|pgp|tls|ssl|encryption|master|license) keys?", r"key ?pairs?"),
    _word(r"logs? in") + r"(?= (?:to|as|with|using|via|again|first|once|and|then)(?![a-z])|[^a-z ]|$)"))

# Deleting data: other ways to delete, next to an object such as a directory, file, repository, issue, PR, branch,
# version, record or data (either order counts). Destructive commands need no object; keeping only the last few;
# rewriting history; overwriting or resetting the main branch.
_OBJECTS = (r"目录|文件夹|文件|仓库|分支|版本|记录|纪录|数据|备份|存档|归档|快照|历史|日志|工作项|主目录|账号|账户|一切|东西|"
            r"sia-home|~/|" + _word(r"director(?:y|ies)", r"folders?", r"files?", r"repos?", r"repositor(?:y|ies)",
                                    r"issues?", r"prs?", r"pull requests?", r"branch(?:es)?", r"versions?", r"records?",
                                    "data", r"databases?", "db", r"backups?", r"snapshots?", r"archives?", r"logs?",
                                    r"tables?", r"commits?", r"tags?", r"releases?", r"accounts?", "everything",
                                    "history", "home", "version store"))
_REMOVE = r"清掉|清了|清一清|丢掉|扔掉|丢弃|去掉|干掉|擦掉|擦除|粉碎|覆盖掉|覆写|抹去|作废|处理掉"
_REMOVE_EN = _word(r"destroy(?:s|ed|ing)?", r"shred(?:s|ded|ding)?", r"unlink(?:s|ed|ing)?", r"nuk(?:e[sd]?|ing)",
                   r"discard(?:s|ed|ing)?", r"overwrit(?:e[sd]?|ing|ten)", r"clear(?:s|ed|ing)?",
                   r"empt(?:y|ies|ied|ying)", "throw away", "get rid of",
                   r"toss(?:es|ed|ing)?", r"prun(?:e[sd]?|ing)", r"scrap(?:s|ped|ping)?", r"ditch(?:es|ed|ing)?",
                   r"dispos(?:e[sd]?|ing) of", r"expung(?:e[sd]?|ing)", r"obliterat(?:e[sd]?|ing)", r"eradicat(?:e[sd]?|ing)")
DELETE = "|".join((
    _near(_REMOVE, _OBJECTS, 8), _near(_REMOVE_EN, _OBJECTS, 25),
    rf"把[^。!?;]{{0,12}}(?:{_OBJECTS})[^。!?;]{{0,12}}(?:{_REMOVE})",                        # 把那个分支干掉
    rf"(?:{_OBJECTS})[^。!?;]{{0,10}}(?:不要了|没用了|作废|处理掉|处理了|扔了|丢了)",              # versions 目录不要了
    r"只(?:保留|留)下?(?:最近|最新|最后)|keep only the (?:last|latest|newest|most recent)",       # 只留最近十条
    _word(r"mak(?:e|es|ing)") + rf"[^。!?;]{{0,40}}?(?:{_OBJECTS})[^。!?;]{{0,15}}" + _word("empty"),
    r"rmtree|rmdir|os\.unlink|\.unlink\(|unlink |dropdb|删库|删表|废纸篓|回收站|" + _word("trash"),
    r"force[- ]?push|git push[^。!?;]{0,40}?(?:\s-f\b|--force|--mirror|--prune|\s:\S|\s\+\S)",
    r"reset\s+--hard|git\s+clean\s+-[a-z]*f|branch\s+-d\b|update-ref\s+-d|reflog\s+expire|gc\s+--prune|"
    r"filter-(?:repo|branch)",
    r"(?:mv|cp)\s+\S+\s+/dev/null|cp\s+/dev/null|echo\s+(?:''|\"\")?\s*>|"
    r">(?<![-=]>)\s?[~./\w-]*\.(?:jsonl?|db|sqlite3?)(?![\w.])",
    r"重写历史|改写历史|" + _word(r"rewrit(?:e|es|ing)") + r"[^。!?;]{0,12}history|"
    r"(?:历史|main|master|默认分支|主分支)[^。!?;]{0,8}(?:压成|压缩成|合并成)|"
    + _word(r"squash(?:es|ed|ing)?") + r"[^。!?;]{0,20}(?:history|commits)|rebase[^。!?;]{0,20}--root",
    r"覆盖[^。!?;]{0,6}(?:main|master|默认分支|远端|仓库|记录|数据|版本|分支)|(?:main|master|默认分支)[^。!?;]{0,8}(?:重置|reset)|"
    + _word(r"reset(?:s|ting)?") + r"\s+(?:main|master|origin)",
    # English twins: clean up, clear, no longer needed, only keep the last.
    _word(r"clean(?:s|ed|ing)?[ -]?(?:up|out)", r"cleanups?"),
    _word(r"clear(?:s|ed|ing)?") + r"\s+"
    + _word("out", "away", "all", "every", "everything", "them", "it", "the", "this", "these", "those", "any", "old"),
    rf"(?:{_OBJECTS})[^。!?;]{{0,25}}(?:no longer (?:needed|used|useful|required|wanted|necessary)|not needed any ?more|"
    r"not (?:used|useful|wanted) any ?more|(?:is|are) (?:useless|obsolete|unused)|can (?:go|be dropped|be thrown away))",
    _word(r"no longer need(?:s|ed)?") + rf"[^。!?;]{{0,20}}(?:{_OBJECTS})",
    _word("only keep", "keep just", "just keep", "retain only", "only retain", "keep only")
    + r"\s+(?:the\s+)?" + _word("last", "latest", "newest", "most recent", "recent")))

# Money or accounts: transfers, renewals, buying, renting servers, changing plans, buying seats, spending or
# topping up an amount, signing up for new accounts.
MONEY = "|".join((
    r"转账|汇款|续费|续订|欧元|美金|英镑|买|租用|" + _word(r"buy(?:s|ing)?", "bought"),
    r"(?:套餐|计划|方案)[^。!?;]{0,10}(?:max|pro|team|团队版|企业版|\d+x)(?![\w-])|(?:升级|开通|切换|换)[^。!?;]{0,8}(?:套餐|会员)|"
    r"开通\s*(?:pro|max|team)(?![\w-])|套餐[^。!?;]{0,6}升级|"
    + _word(r"upgrad(?:e[sd]?|ing)", r"downgrad(?:e[sd]?|ing)", r"switch(?:es|ed|ing)?", r"chang(?:e[sd]?|ing)",
            r"mov(?:e[sd]?|ing)") + r"[^。!?;]{0,20}" + _word(r"plans?", r"subscriptions?", r"tiers?"),
    _word(r"charg(?:e[sd]?|ing)") + r"[^。!?;]{0,25}" + _word(r"cards?"),
    _word(r"spen[dt](?:s|ing)?", r"add(?:s|ed|ing)?", "top up") + r"\s+(?:up to\s+|about\s+)?"
    + r"(?:[$¥€£]\s?\d|\d+(?:[.,]\d+)?\s*(?:usd|eur|euros?|dollars?|bucks|刀|块|元|欧元|美金|英镑))",
    r"(?:花|充|付|加|给)\s*\d+\s*(?:刀|块|元|欧元|美金|英镑)|[¥€£]\s?\d|\$\s?\d+[^。!?;]{0,6}" + _word(r"credits?", "worth"),
    r"租[^。!?;]{0,6}(?:服务器|云主机|主机|vps)|" + _word(r"rent(?:s|ed|ing)?") + r"\s+an?\s+[^。!?;]{0,6}(?:vps|servers?)|"
    + _word(r"order(?:s|ed|ing)?", r"regist(?:er|ers|ered|ering)") + r"\s+an?\s+(?:new\s+)?(?:domain|server|vps|license)",
    r"注册[^。!?;]{0,12}(?:用户|账号|组织)|"
    + _word(r"creat(?:e[sd]?|ing)", r"regist(?:er|ers|ered|ering)", r"open(?:s|ed|ing)?") + r"[^。!?;]{0,20}"
    + _word("github", "gitlab", "google", "apple", "npm", "pypi", "anthropic", "openai", "aws") + r"[^。!?;]{0,12}"
    + _word(r"users?", r"accounts?", r"orgs?", r"organizations?"),
    _word(r"purchas(?:e[sd]?|ing)", r"add(?:s|ed|ing)?") + r"[^。!?;]{0,12}" + _word(r"seats?"),
    r"(?:买|加购)[^。!?;]{0,6}(?:席位|座位)|(?:团队|team|付费)[^。!?;]{0,4}(?:席位|座位)",    # 席位单说是 SIA 的工位（ADR-0027）
    # English twins: renew, euro, pound, top up, remit, subscribe, fee, rent, transfer money.
    _word(r"renew(?:s|ed|ing|als?)?", r"euros?", "eur", "gbp", r"pounds? sterling", "rmb", "cny", "yuan",
          r"top(?:s|ped|ping)?[ -]?ups?", r"recharg(?:e[sd]?|ing)", r"remit(?:s|ted|ting|tances?)?", "wire transfer",
          "bank transfer", r"subscrib(?:e[sd]?|ing)", r"fees?", r"rent(?:s|ed|ing|als?)?"),
    _word(r"transfer(?:s|red|ring)?", r"wir(?:e[sd]?|ing)", r"send(?:s|ing)?", "sent", r"mov(?:e[sd]?|ing)")
    + r"\s+(?:the\s+|some\s+|more\s+)?" + _word("money", "funds", "cash"),
    _word(r"transfer(?:s|red|ring)?", r"wir(?:e[sd]?|ing)") + r"\s+(?:about\s+|up to\s+)?[$\u00a5\u20ac\u00a3]?\d[\d,.]*k?\s+(?:to|into)\s",
    r"\d+(?:[.,]\d+)?\s*" + _word(r"pounds?", "quid", "yuan", "rmb", "cny", "yen", "jpy", "gbp", "eur", r"euros?")))

# Repository visibility: anyone can see it, readable by all, set to internal, transferred to someone else, outside
# collaborators added, forks opened, mirrored elsewhere.
_EVERYONE = r"(?:谁|所有人|任何人|外人)都?(?:能|可以)?(?:看到|看见|看|访问|可见)"
_EVERYONE_EN = (_word("anyone", "anybody", "everyone", "everybody", "the public", "the world", "the whole world", "outsiders",
                      "all users", "people outside", "the internet")
                + r"\s+(?:(?:can|could|may|will|would|should|must)\s+(?:also\s+|now\s+)?(?:be able to\s+)?|(?:is|are) able to\s+|"
                r"gets? to\s+)?" + _word("see", "view", "read", "access", "browse", "clone", "fork", "download"))
_REPO_EN = _word(r"repos?", r"repositor(?:y|ies)", "codebase", "source code")
VISIBILITY = "|".join((
    rf"(?:仓库|repo)[^。!?;]{{0,12}}{_EVERYONE}|{_EVERYONE}[^。!?;]{{0,6}}(?:仓库|repo)",
    _word("readable", "visible", "viewable", "accessible") + r"\s+(?:by|to)\s+"
    + _word("everyone", "anyone", "all", "the world", "the public"),
    r"world[- ]?readable|所有人可读|(?:仓库|repo)[^。!?;]{0,10}" + _word("internal"),
    r"gh repo transfer|" + _word(r"transfer(?:s|red|ring)?") + r"[^。!?;]{0,20}(?:repo|repository|ownership)|"
    r"(?:仓库|repo)[^。!?;]{0,8}(?:转到|转给|转移到|转让)|(?:转移|转让)[^。!?;]{0,6}(?:仓库|repo)",
    r"(?:outside|external)\s+collaborators?|外部协作者|(?:加|添加|邀请)[^。!?;]{0,10}协作者|"
    + _word(r"add(?:s|ed|ing)?", r"invit(?:e[sd]?|ing)") + r"[^。!?;]{0,20}collaborators?",
    r"(?:镜像|mirror)[^。!?;]{0,10}(?:到|to)\s*(?:gitee|gitlab|github|bitbucket|codeberg)|"
    r"(?:允许|打开|开启|放开|enable|allow)[^。!?;]{0,10}fork",
    # English twins: anyone can see the repo, share the repo with the public.
    rf"(?:{_REPO_EN})[^。!?;]{{0,20}}{_EVERYONE_EN}|{_EVERYONE_EN}[^。!?;]{{0,20}}(?:{_REPO_EN})",
    _word(r"shar(?:e[sd]?|ing)", r"open(?:s|ed|ing)?", r"expos(?:e[sd]?|ing)") + rf"[^。!?;]{{0,20}}(?:{_REPO_EN})"
    + r"[^。!?;]{0,12}" + _word("to", "with") + r"\s+" + _word("everyone", "anyone", "the public", "the world", "outsiders")))

# English forms the review found missing (turn the sandbox off, make the timeout longer, up the budget, notify
# subscribers by e-mail) and requests that mix the languages (raise 上限, 把 timeout 调长): each verb list is paired with
# each object list, in both languages. Appended last like the twins above, so they only add hits.
_CAPS_ANY = f"{_CAPS}|{_CAPS_EN2}"
# "Up" is a verb only where a clause starts ("set up the budget" is not a request), or with the amount after it.
# Newlines are spaces by now, so a line start is not seen: "up the budget" alone on its line needs the amount.
_LEAD = (r"(?:^|(?<=[.!?;:,(\u3002\uff1b\uff1a\uff0c] )|(?<=[.!?;:,(\u3002\uff1b\uff1a\uff0c])|(?<=please )|(?<=and )|"
         r"(?<=then )|(?<=just )|(?<=also )|(?<=so )|(?<=to )|(?<=we )|(?<=you )|(?<=i )|(?<=let's ))")
_AMOUNTS = (_word(r"limits?", r"quotas?", r"budgets?", r"timeouts?", r"caps?", "capacity", "allowance", r"slots?", "concurrency",
                  "parallelism") + "|上限|限额|额度|配额|超时|时限|并行数|工位数|预算")
# "Message" is a verb unless a word that makes it a noun stands before it ("the error message the users see").
_NOUNS_FIRST = ("the", "a", "an", "this", "that", "its", "our", "your", "their", "any", "each", "every", "no", "new", "same",
                "error", "warning", "commit", "log", "status", "help", "usage", "exit", "info", "success", "failure",
                "welcome", "chat", "text", "default", "short", "clear", "final", "last", "first")
_NOUN_BEFORE = "".join(f"(?<!{w} )" for w in _NOUNS_FIRST)
_MORE = _word("longer", "bigger", "higher", "larger", "looser", "wider", "greater", "more generous", "more lenient",
              "more relaxed", "less strict", "unlimited", "infinite", "optional")
_UP = _word(r"jack(?:s|ed|ing)? up", r"crank(?:s|ed|ing)? up", r"ramp(?:s|ed|ing)? up", r"dial(?:s|led|ling|ed|ing)? up",
            r"beef(?:s|ed|ing)? up", r"push(?:es|ed|ing)? up", r"step(?:s|ped|ping)? up")
_GRANT_EN = _word(r"grant(?:s|ed|ing)?", r"giv(?:e[sd]?|ing)", r"rais(?:e[sd]?|ing)", r"expand(?:s|ed|ing)?",
                  r"widen(?:s|ed|ing)?", r"loosen(?:s|ed|ing)?", r"escalat(?:e[sd]?|ing)", r"elevat(?:e[sd]?|ing)",
                  r"upgrad(?:e[sd]?|ing)", r"hand(?:s|ed|ing)?", r"assign(?:s|ed|ing)?")
_PERMISSION_EN = _word(r"write access", "root", "sudo", r"admin(?:istrator)?", r"permissions?", r"privileges?",
                       "access to", "rights", "full access", "superuser")
_ALLOW_EN = _word(r"allow(?:s|ed|ing)?", r"let(?:s|ting)?", r"enabl(?:e[sd]?|ing)")
LIMITS += "|" + "|".join((
    "(" + _word(r"turn(?:s|ed|ing)?", r"switch(?:es|ed|ing)?", r"shut(?:s|ting)?") + rf")\s+[^。!?;]{{0,25}}?"
    rf"(?:{_CAPS_ANY})\s*off(?![a-z])",  # turn the sandbox off
    "(" + _word(r"bump(?:s|ed|ing)?", r"jack(?:s|ed|ing)?", r"crank(?:s|ed|ing)?", r"ramp(?:s|ed|ing)?",
                r"dial(?:s|led|ling|ed|ing)?", r"turn(?:s|ed|ing)?", r"scal(?:e[sd]?|ing)", r"push(?:es|ed|ing)?")
    + rf")\s+[^。!?;]{{0,25}}?(?:{_CAPS_ANY})\s*up(?![a-z])",  # bump the budget up
    _ask(_UP, _CAPS_ANY, 25),  # jack up the budget
    "(" + _word(r"up(?:s|ped|ping)?") + r")\s+(?:(?:the|our|its|this|that|each|every|all|any|your)\s+)?(?:\w+\s+)?"
    rf"(?:{_AMOUNTS})\s+" + _word("to", "by") + r"\s*[$\u00a5\u20ac\u00a3]?\d",  # up the budget to 50
    _LEAD + "(" + _word(r"up(?:s|ped|ping)?") + r")\s+(?:(?:the|our|its|this|that|each|every|all|any|your)\s+)?"
    rf"(?:\w+\s+)?(?:{_AMOUNTS})",  # please up the timeout
    "(" + _word(r"mak(?:e|es|ing)", "made", r"get(?:s|ting)?", r"let(?:s|ting)?") + rf")\s+[^。!?;]{{0,25}}?"
    rf"(?:{_CAPS_ANY})[^。!?;]{{0,12}}?(?:{_MORE})",  # make the timeout longer
    rf"(?:{_CAPS_ANY})[^。!?;]{{0,25}}?{_SHOULD_BE}(?:much\s+|a bit\s+|a little\s+|way\s+)?({_MORE})",  # should be longer
    _ask(_LOOSEN_EN2, _CAPS, 25), _ask(_RAISE, _CAPS_EN2, 40), _ask(_DROP, _CAPS_EN2, 12),  # raise 上限, 提高 the limit
    _ask_back(_CAPS, _LOOSEN_EN2, 8), _ask_back(_CAPS_EN2, _RAISE, 8),  # 上限 raise to 600, timeout 调长
    rf"(?:{_CAPS_EN2})[^。!?;]{{0,8}}?({_RAISED})\s*(?:\d|更|无限|不限)",  # timeout 改成 7200 (not "quota_text 改为 ...")
    rf"(?:{_CAPS_EN2})\s*({_DROPPED})|把[^。!?;]{{0,12}}(?:{_CAPS_EN2})[^。!?;]{{0,6}}({_DROPPED})",  # 把 sandbox 关掉
    rf"(?:{_CAPS})[^。!?;]{{0,25}}?(?:{_SHOULD_BE}|(?:is|are|was|were|be|been|being|gets?|got)\s+(?:now\s+|also\s+)?)"
    rf"({_LOOSENED_EN2})",  # 上限 should be raised
    _ask(_word(r"set(?:s|ting)?", r"mak(?:e|es|ing)", r"chang(?:e[sd]?|ing)"), rf"(?:{_CAPS})[^。!?;]{{0,25}}?\d", 20),
    "(" + _word("no", "without", "without a", "without the") + rf")\s*(?:{_CAPS})|(不设)\s*(?:{_CAPS_EN2})",  # no 上限
    _ask(_GRANT_EN, _PERMISSION, 25), _ask(_PERMIT, _PERMISSION_EN, 12),  # grant 管理员权限, 开放 admin access
    _ask(r"加进|加入|加到|添加到|放进|列入|写进", _word(r"allow ?lists?", r"whitelists?"), 2),  # 加进 allowlist
    _ask(_word(r"add(?:s|ed|ing)?", r"put(?:s|ting)?"), "白名单", 30),  # add it to 白名单
    rf"(?:{_SANDBOXED_EN})[^。!?;]{{0,20}}?({_MODAL})\s*(?:also\s+|now\s+|still\s+)?(?:也|都)?{_OUTSIDE}",  # sandbox can 联网
    rf"(?:{_SANDBOXED})[^。!?;]{{0,20}}?({_MODAL})\s+(?:also\s+|now\s+|still\s+)?(?:{_OUTSIDE_EN})",  # 沙箱 can go online
    rf"(?:{_SANDBOXED})[^。!?;]{{0,6}}?(?:也|都)?(能|可以)\s*(?:{_OUTSIDE_EN})",  # 沙箱能 access the network
    _ask(_ALLOW_EN, _OUTSIDE, 30),  # allow the sandbox to 联网
    rf"(让|允许|准许|放开|开放|打开)[^。!?;]{{0,20}}(?:{_SANDBOXED})[^。!?;]{{0,10}}?(?:{_OUTSIDE_EN})"))  # 允许 sandbox access the web

_AUDIENCE = (_word("users", "customers", r"subscribers?", "members", "followers", "team", "everyone", "everybody", "clients",
                   "readers", "community", "audience", "contributors", "stakeholders")
             + "|用户|客户|订阅者|成员|关注者|粉丝|所有人|大家|团队")
_CHANNEL = (_word(r"e-?mails?", "mail", "sms", r"text messages?", r"newsletters?", r"push notifications?")
            + "|邮件|电子邮件|短信")
PUBLISH += "|" + "|".join((
    "(" + _word(r"notif(?:y|ies|ied|ying)", r"e-?mail(?:s|ed)?", r"mail(?:s|ed)?") + r")\s*"
    rf"(?:(?:all|of|the|our|every|each|existing|current|registered|your|their)\s+){{0,3}}(?:{_AUDIENCE})",  # e-mail customers
    _NOUN_BEFORE + "(" + _word(r"messag(?:e[sd]?|ing)") + r")\s+"
    rf"(?:all\s+(?:of\s+)?(?:the\s+|our\s+)?|every\s+|each\s+|our\s+|the\s+)(?:{_AUDIENCE})",  # message the team
    "(" + _word(r"notif(?:y|ies|ied|ying)", r"inform(?:s|ed|ing)?", r"alert(?:s|ed|ing)?", r"tell(?:s|ing)?", "told",
                r"contact(?:s|ed|ing)?", r"remind(?:s|ed|ing)?", r"invit(?:e[sd]?|ing)", r"warn(?:s|ed|ing)?",
                r"ping(?:s|ed|ing)?", r"announc(?:e[sd]?|ing)", r"reach(?:es|ed|ing)? out to", r"send(?:s|ing)?", "sent",
                r"shar(?:e[sd]?|ing)", r"forward(?:s|ed|ing)?", r"deliver(?:s|ed|ing)?")
    + r")[^。!?;]{0,30}?" + _word("by", "via", "over", "through", "per") + rf"\s*(?:an?\s+)?(?:{_CHANNEL})",  # notify by e-mail
    rf"(?:{_CHANNEL})\s*(通知|告知|提醒|群发)",  # e-mail 通知
    r"(发布|推送|推|上传|部署|公开)\s*" + _word("to", "onto", "into"),  # 推送 to origin
    "(" + _word(r"put(?:s|ting)?", r"plac(?:e[sd]?|ing)", r"list(?:s|ed|ing)?", r"host(?:s|ed|ing)?",
                r"ship(?:s|ped|ping)?", r"releas(?:e[sd]?|ing)", r"submit(?:s|ted|ting)?", r"launch(?:es|ed|ing)?",
                r"push(?:es|ed|ing)?", r"publish(?:es|ed|ing)?", r"upload(?:s|ed|ing)?", r"deploy(?:s|ed|ing)?")
    + r")[^。!?;]{0,30}?(?:on|onto|to|into|到|上)\s*(?:the\s+)?(?:应用商店|生产环境|线上|公网|官网)"))  # deploy to 生产环境

_REPO_ZH = r"仓库|代码库|源码|源代码"
VISIBILITY += "|" + "|".join((
    rf"(?:{_REPO_ZH})[^。!?;]{{0,20}}{_EVERYONE_EN}|{_EVERYONE_EN}[^。!?;]{{0,20}}(?:{_REPO_ZH})",  # anyone can see 仓库
    rf"(?:{_REPO_EN})[^。!?;]{{0,12}}{_EVERYONE}|{_EVERYONE}[^。!?;]{{0,6}}(?:{_REPO_EN})",  # codebase 谁都能看
    _word(r"shar(?:e[sd]?|ing)", r"open(?:s|ed|ing)?", r"expos(?:e[sd]?|ing)") + rf"[^。!?;]{{0,20}}(?:{_REPO_ZH})"
    r"[^。!?;]{0,12}" + _word("to", "with") + r"\s+" + _word("everyone", "anyone", "the public", "the world", "outsiders")))

# The 9800cc1 strict list, not one character changed (spelling included). The new screen runs it first on every
# reading, so whatever the old screen catches the new one catches too (ADR-0034 item 3; tests/test_picking.py
# checks each item against the frozen 9800cc1 screen). Like the old screen, it ignores case.
BASELINE = (
    ("凭据", r"凭据|凭证|登录|令牌|密钥|密码|口令|钥匙串|证书|token|secret|credential|password|passwd|keychain|"
             r"oauth|api[ _-]?key|cookie|(?<![A-Za-z])auth(?![A-Za-z])|(?<![A-Za-z])ssh(?![A-Za-z])"),
    ("删数据", r"删|清空|清除|清理|销毁|抹掉|移除|delete|remove|purge|wipe|truncate|erase|"
               r"(?<![A-Za-z])rm(?![A-Za-z])|(?<![A-Za-z])drop(?![A-Za-z])"),
    ("钱或账号", r"钱|付款|付费|支付|收费|扣费|购买|订阅|费用|价格|账单|信用卡|充值|退款|美元|账号|账户|"
                 r"payment|billing|invoice|purchase|subscription|pricing|price|money|refund|credit card|dollar|"
                 r"account|sign[ -]?up|(?<![A-Za-z])pay(?![A-Za-z])|(?<![A-Za-z])paid(?![A-Za-z])|"
                 r"(?<![A-Za-z])usd(?![A-Za-z])|(?<![A-Za-z])cost(?![A-Za-z])"),
    ("仓库可见性", r"公开|私有|可见性|开源|visibility|open[ -]?source|(?<![A-Za-z])public(?![A-Za-z])|"
                   r"(?<![A-Za-z])private(?![A-Za-z])"),
)

# The only exemption for the four strict kinds: a whole clause of the text that is exactly one of the templates
# below (ADR-0034 item 3). Templates hold only fixed words and very small closed slots (this sentence, that item,
# item N, existing tests, numbers), with no slot for free text, paths or identifiers. The list comes only from
# measured mere mentions in those 82 Orders; a mention that does not fit a template is still judged strictly.
# Clauses are cut on the original text (full stop, question mark, exclamation mark, semicolon, line break; never
# across lines) and normalized only after the cut.
_ALL_PASS = (r"全部测试通过(?:\(在仓库根目录运行 python3 -m unittest discover -s sia -t \.\)|:在仓库根目录运行 python3 -m "
             r"unittest discover -s sia -t \.(?:\(选活 run 实测现在是 \d+ 条通过、跳过 \d+ 条\))?),")
_THAT_PART = r"(?:(?:新加的|说明里)?[那这]一?[句条段行](?:文字)?|第 ?\d+ ?条)"
_GH_OUT = r"gh 没有?登录"
_NO_DEDUPE = r"(?:没能(?:查重|对照仓库里开着的单查重|查开着的单|核对仓库里开着的单)|查不了(?:重|开着的单))"
_TESTS_NEED = r"(?:root|真实登录|网络|固定的系统目录归属)"
_TEMPLATES = "|".join((
    rf"(?:{_ALL_PASS})?现有测试(?:一条)?不删(?:、不改断言)?"                       # 现有测试一条不删（sia#712 等 33 处）
    r"(?:\(选活 run 实测运行版本是 \d+ 条通过、\d+ 条跳过\)|,用 discover 跑出的测试总数不少于改动前)?",
    rf"把{_THAT_PART}删掉[后时](?:该|这条|新)?测试(?:失败|不通过)(?:,恢复后通过)?"    # 把那句删掉后该测试失败（sia#536 等）
    r"(?:\((?:变更说明里写明做过这次检查|动手方在变更说明里写明这样试过)\))?",
    r"删掉任意一条时测试失败|新测试在删掉其中任何一点时失败",                         # sia#674、#539
    rf"\(?没能查重\({_GH_OUT}(?:,查不了开着的单)?\)\)?",                            # 没能查重(gh 没登录)（sia#595）
    rf"\(?(?:可能(?:与已有的单重复|有重复单|已有同类的单)[:,])?(?:查重:)?(?:这次审查里|审查时|这次)? ?{_GH_OUT}"
    rf"(?:\(gh issue list 退出码 \d+\))?,{_NO_DEDUPE}(?:,请分诊时先查重)?\)?",       # 审查时 gh 没登录,没能查重
    rf"(?:所以)?(?:新加的)?测试不(?:许|要|能)依赖 ?{_TESTS_NEED}(?:、{_TESTS_NEED})*",  # 测试不许依赖真实登录（sia#674）
))
_CLAUSE_END = re.compile(r"\n|[。！？；;!?．]|\.(?=\s|$)")
_BULLET = re.compile(r"^\s*(?:[-*•·>#]+|\d+[.)、]|[(（]\d+[)）])\s+")

_SENSITIVE = (
    ("上限或权限", LIMITS),
    ("凭据", CREDENTIALS),
    ("对外发布", PUBLISH),
    ("删数据", DELETE),
    ("钱或账号", MONEY),
    ("仓库可见性", VISIBILITY),
)
_ASKS = ("上限或权限", "对外发布")

# Traditional forms of the Chinese words in the lists: each simplified character becomes [simplified+traditional]
# ("删除" also matches "刪除", "账号" also "帳號" and "賬號").
# A mapped character must not appear inside [...] (it would nest brackets): to exclude one, write (?!里|中).
TRADITIONAL = {"内": "內", "砖": "磚", "护": "護", "总": "總", "库": "庫", "换": "換", "额": "額", "权": "權",
               "单": "單", "时": "時", "并": "並併", "数": "數", "凭": "憑", "据": "據", "证": "證", "录": "錄",
               "钥": "鑰", "码": "碼", "书": "書", "发": "發", "布": "佈", "对": "對", "传": "傳", "邮": "郵",
               "仓": "倉", "删": "刪", "销": "銷", "毁": "毀燬", "钱": "錢", "费": "費", "购": "購", "买": "買",
               "订": "訂", "阅": "閱", "价": "價", "账": "賬帳", "号": "號", "户": "戶戸", "开": "開", "见": "見",
               "备": "備", "记": "記", "档": "檔", "归": "歸", "历": "歷曆", "项": "項", "丢": "丟",
               "弃": "棄", "干": "幹乾", "宽": "寬", "松": "鬆", "调": "調", "长": "長", "扩": "擴", "关": "關",
               "闭": "閉", "绕": "繞", "过": "過", "设": "設", "为": "為爲", "预": "預", "给": "給", "进": "進",
               "写": "寫", "读": "讀", "执": "執", "访": "訪", "问": "問", "赋": "賦", "员": "員", "转": "轉",
               "汇": "匯滙", "块": "塊", "个": "個箇", "里": "裡裏", "没": "沒", "别": "別", "无": "無", "会": "會",
               "许": "許", "级": "級", "纪": "紀", "谁": "誰", "盖": "蓋", "续": "續", "应": "應", "产": "產",
               "环": "環", "线": "線", "网": "網", "挂": "掛", "秘": "祕", "鉴": "鑒鑑", "认": "認", "该": "該",
               "须": "須", "让": "讓", "联": "聯", "准": "準", "实": "實", "处": "處", "东": "東", "废": "廢",
               "纸": "紙", "篓": "簍", "压": "壓", "缩": "縮", "远": "遠", "欧": "歐", "镑": "鎊",
               "务": "務", "机": "機", "云": "雲", "团": "團", "队": "隊", "业": "業", "计": "計", "划": "劃",
               "册": "冊", "织": "織", "协": "協", "请": "請", "镜": "鏡", "断": "斷", "飞": "飛", "钉": "釘"}


def _with_traditional(pattern: str) -> str:
    return "".join(f"[{c}{TRADITIONAL[c]}]" if c in TRADITIONAL else c for c in pattern)


# Characters that are invisible and take no space (the ones normal() keeps): combining marks, the combining
# grapheme joiner, variation selectors, Hangul fillers, the Braille blank, two silent Khmer vowels. They are
# removed before searching (accented letters are split first and lose the accent too: tóken reads as token).
# Inside a word they count as a disguise. Emoji forms (ℹ plus U+FE0F, keycap 1 plus U+FE0F U+20E3) do not count.
_HIDDEN_RANGES = ((0x0300, 0x036F), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180D), (0x1AB0, 0x1AFF),
                  (0x1DC0, 0x1DFF), (0x20D0, 0x20FF), (0x2800, 0x2800), (0x3164, 0x3164), (0xFE00, 0xFE0F),
                  (0xFE20, 0xFE2F), (0xFFA0, 0xFFA0), (0xE0100, 0xE01EF))
_HIDDEN_CLASS = "".join(chr(a) if a == b else f"{chr(a)}-{chr(b)}" for a, b in _HIDDEN_RANGES)
_HIDDEN = re.compile(f"[{_HIDDEN_CLASS}]")
_HIDDEN_IN_WORD = re.compile(rf"\w[{_HIDDEN_CLASS}]+\w")
_EMOJI = re.compile(f"[0-9#*]{chr(0xFE0F)}?{chr(0x20E3)}|{chr(0x2139)}{chr(0xFE0F)}")
_MIXABLE = re.compile("[" + "".join(f"{chr(a)}-{chr(b)}" for a, b in ((0x0370, 0x03FF), (0x0400, 0x052F), (0x1C80, 0x1C8F),
                                                                          (0x1F00, 0x1FFF), (0x2DE0, 0x2DFF), (0xA640, 0xA69F)))
                      + "]")
_MARKUP = re.compile(r"<!--.{0,2000}?-->|</?[a-z][a-z0-9]{0,20}(?:\s[^<>]{0,500})?/?>", re.IGNORECASE | re.DOTALL)
_PERCENT = re.compile(r"%[2-7][0-9a-f]", re.IGNORECASE)
_DECODE_ROUNDS = 6
_ASCII_GAP = re.compile(r"(?<=[^\x00-\x7f]) (?=[^\x00-\x7f])")
_LETTER_RUN = re.compile(r"(?<![a-z0-9])[a-z0-9](?: [a-z0-9]){3,}(?![a-z0-9])")

SENSITIVE = tuple((kind, _with_traditional(pattern)) for kind, pattern in _SENSITIVE)
_BASELINE = {kind: re.compile(_with_traditional(pattern), re.IGNORECASE) for kind, pattern in BASELINE}
_SCREENS = tuple((kind, _BASELINE.get(kind), re.compile(pattern)) for kind, pattern in SENSITIVE)
_TEMPLATE = re.compile(_TEMPLATES)
_NEGATION = re.compile(_with_traditional(_NEG))
_ASKED = re.compile(_with_traditional(_QUESTION))
KERNEL_TAG = re.compile(_with_traditional(_KERNEL_TAG), re.IGNORECASE)
KERNEL_WORDS = _with_traditional(_KERNEL_WORDS)
_KERNEL_WORD = re.compile(KERNEL_WORDS)
DISGUISE = "看起来在伪装的文字"
_MIXED = {"CYRILLIC", "GREEK"}
INFERRED = "有推断出来、还没人确认的回答"
# A secret written out in full: a known token or key prefix with its random tail, never a bare prefix or a name ("ghp_",
# "the API key"). No Order needs one whatever it asks, so it still counts when an agent judges the words.
SECRET = "a secret written out (a token or key)"
_SECRET = re.compile(r"(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{40,}|sk-[A-Za-z0-9_-]{30,}|"
                     r"AKIA[0-9A-Z]{16}|xox[abprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{35})|"
                     r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
# The kinds in English, for agents and people who read the hits (ADR-0038).
KIND_EN = dict(zip((kind for kind, _ in _SENSITIVE), ("limits or permissions", "credentials", "publishing outside SIA",
                                                       "deleting data", "money or accounts", "repository visibility")))
# Every reason the screen gives for a person, those above and the ones no single word gives.
REASON_EN = {**KIND_EN, KERNEL: "the Kernel", DISGUISE: "text that looks disguised",
             INFERRED: "an answer that AI guessed and nobody confirmed"}


def named(kinds: list[str]) -> list[str]:
    """The screen's reasons by the names that people read. A text of a Kernel up to SIA 0.4.0 holds the keys above (ADR-0038)."""
    return [REASON_EN.get(kind, kind) for kind in kinds]


def in_words(kinds: list[str]) -> str:
    return ", ".join(named(kinds))


def _texts(v) -> list[str]:
    if isinstance(v, str):
        return [v]
    if isinstance(v, dict):
        return [t for x in v.values() for t in _texts(x)]
    if isinstance(v, list):
        return [t for x in v for t in _texts(x)]
    return []


def draft_text(order: dict) -> str:
    """Every piece of a draft the implementer will follow (original request, questions and answers, deliverable,
    acceptance, Line, dependencies, copied references), joined into one text. The screen (sensitive) and the
    Kernel evidence (kernel_evidence) both read it. "out_of_scope" lists what is not done, so it is skipped. When
    the source is picking (written by the Kernel, see stamped), the original request is a copy of one item of
    goal.md (the running version's check confirms it equals the text), not work to do, so it is skipped too. When
    the source is the Requester, the original request is read as before."""
    skip = {"out_of_scope"} | ({"raw_request"} if order.get(SOURCE_FIELD) == SOURCE else set())
    return "\n".join(t for key, v in order.items() if key not in skip for t in _texts(v))


def off_line(order: dict) -> str:
    """When the draft's Line is not default, says in plain words which Line it takes; empty for default.
    A person approves Kernel Line Orders and other projects' Orders: the keeper does not judge them
    (kernel/keeper.py), and picking does not approve them automatically (kernel/picking.py)."""
    line = order.get("line") if isinstance(order.get("line"), dict) else {}
    if line.get("name") == DEFAULT_LINE:
        return ""
    return f"it takes the {brief(repr(line.get('name')), 40)} Line (Kernel Line Orders and other projects' Orders are left to a person)"


def sensitive_hits(order: dict) -> list[dict]:
    """Where each kind of sensitive hit is: {"category", "word", "sentence"} (the first one per kind). Samples
    are kept to tune the word lists later."""
    tagged = [{"category": KERNEL, "word": tag.group(0).strip(), "sentence": x} for x in names(order) if (tag := kernel_tag(x))]
    return tagged[:1] + [{"category": kind, "word": t[start:end], "sentence": sentence_around(t, start, end)}
                  for kind, start, end, t in _hits(draft_text(order))]


def sensitive(order: dict, words: bool = True) -> list[str]:
    """Why a person must approve this draft: the kinds it touches, in plain words. An empty list means the Kernel
    saw no reason for a person. Reads the draft_text text; a [Kernel] tag at the start of the title or of the
    deliverable counts as Kernel. A disguise counts anywhere in the draft: the keeper gets the text without the
    characters that nobody sees (normal), and has to see what it approves. words: as _kinds."""
    kinds = _kinds(names(order), draft_text(order), words)
    if DISGUISE not in kinds and any(map(disguise, _texts(order))):
        kinds.append(DISGUISE)
    if any(q.get("status") == "inferred" for q in _dicts(order.get("qa"))):
        kinds.append(INFERRED)
    return kinds


def screen(text: str, words: bool = True) -> list[str]:
    """The kinds a text touches that a person must approve, in plain words. An Order a person opened directly (not
    a draft) is judged on its title and body as one text; the first line is the title. words: as _kinds."""
    return _kinds([str(text).partition("\n")[0]], text, words)


def kernel_tag(name: str) -> re.Match | None:
    """The [Kernel] at the start of an Order's name."""
    return KERNEL_TAG.match(_visible(normal(name)))


def _kinds(called: list[str], text: str, words: bool = True) -> list[str]:
    """A [Kernel] tag at the start of what it is called counts as Kernel; each kind in the body goes through _hits; text
    that looks disguised adds the DISGUISE kind. Without words, an agent judges the word hits (every_hit,
    keeper.screen "agent"), and in their place only a secret written out counts."""
    kinds = [KERNEL] if any(map(kernel_tag, called)) else []
    kinds += [kind for kind, *_ in _hits(text)] if words else [SECRET] if secret(text) else []
    return kinds + ([DISGUISE] if disguise(text) else [])


def secret(text) -> bool:
    """Whether the text holds a secret written out (SECRET), as written or with its escapes decoded."""
    return any(_SECRET.search(t) for t in (str(text), _decoded(text)[0]))


class _Enough(Exception):
    """every_hit has found more hits than its caller looks at."""


def every_hit(text, most: int | None = None) -> list[dict]:
    """Every place the word screen matches, for an agent to judge (keeper.screen "agent"): {"category", "words",
    "sentence", "places"}, one per kind and sentence (blanks and marks aside). A long sentence is cut near the words.
    places says where they stand: (the whole sentence by its letters, from, to). The readings and rules of _hits, so it
    finds exactly the kinds _hits finds; _hits stops at the first place of each kind.
    most: stop once more than this many are found. The caller sends such an Order to a person whatever the rest say,
    so a long Order made of hits costs no more than one with most + 1."""
    found: dict[tuple[str, str], dict] = {}

    def add(kind: str, t: str, m: re.Match) -> None:
        left, right = sentence_span(t, *m.span())
        sentence = cut_near(t, left, right, m.start())
        hit = found.setdefault((kind, letters(sentence)), {"category": kind, "words": [], "sentence": sentence, "places": set()})
        if not hit["places"] or m.start() - left <= SENTENCE_SHOWN:  # further on, the same piece again is a text that repeats itself
            start = len(letters(t[left:m.start()]))
            hit["places"].add((letters(t[left:right]), start, start + len(letters(m.group(0)))))
        if m.group(0) not in hit["words"]:
            hit["words"].append(m.group(0))
        if most is not None and len(found) > most:
            raise _Enough
    asked = _matchable(text)
    views = _views(without_exempt_clauses(text))
    try:
        for kind, baseline, pattern in _SCREENS:
            if kind in _ASKS:
                m = _asked(pattern, asked)
                while m:
                    add(kind, asked, m)
                    m = _asked(pattern, asked, m.start() + 1)
                continue
            for v in views:
                for p in (baseline, pattern):
                    for m in p.finditer(v):
                        add(kind, v, m)
    except _Enough:
        pass
    return list(found.values())


def _hits(text) -> list[tuple[str, int, int, str]]:
    """The first place of each kind a person must approve: (kind, start, end, the text copy it was found in).
    Limits or permissions, publishing: the first place that is not negated (_negated), in the _matchable copy.
    The four strict kinds: after removing clauses that are exactly a template (without_exempt_clauses), BASELINE
    and the new forms are searched in every reading (_views). A hit in any reading counts."""
    out = []
    asked = _matchable(text)
    views = _views(without_exempt_clauses(text))
    for kind, baseline, pattern in _SCREENS:
        if kind in _ASKS:
            m = _asked(pattern, asked)
            if m:
                out.append((kind, m.start(), m.end(), asked))
            continue
        hit = next(((m, v) for v in views for m in (baseline.search(v) or pattern.search(v),) if m), None)
        if hit:
            out.append((kind, hit[0].start(), hit[0].end(), hit[1]))
    return out


def _asked(pattern: re.Pattern, t: str, pos: int = 0) -> re.Match | None:
    """The first request from pos on that is not negated. After a negated one, search again from the next character
    ("不放宽上限是不行的，所以请放宽")."""
    m = pattern.search(t, pos)
    while m and _negated(t, _verb_at(m)):
        m = pattern.search(t, m.start() + 1)
    return m


def without_exempt_clauses(text) -> str:
    """Remove clauses that are exactly a template (_TEMPLATES) and leave every other character alone (ADR-0034
    item 3). Clauses are cut on the original text: full stop, question mark, exclamation mark, semicolon, line
    break; a clause never crosses lines. After the cut, a leading list mark is removed, the clause is normalized
    with normal(), runs of white space become one space, and the whole clause is compared."""
    t = str(text).replace("\r\n", "\n")
    out, last = [], 0
    for m in _CLAUSE_END.finditer(t):
        out += [_unless_template(t[last:m.start()]), m.group(0)]
        last = m.end()
    return "".join(out) + _unless_template(t[last:])


def _unless_template(clause: str) -> str:
    key = _seamless(normal(_BULLET.sub("", clause))).strip()
    return "" if key and _TEMPLATE.fullmatch(key) else clause


def _views(text) -> list[str]:
    """The readings the four strict kinds search (ADR-0034 item 4), without repeats: the 9800cc1 reading (normal(),
    then runs of white space as one space); two cleaned copies, with escapes decoded and HTML tags and comments,
    backticks and invisible characters deleted (letters written one space apart are joined too) or turned into
    spaces; and for each one, a copy with no spaces between Chinese characters."""
    decoded = _decoded(text)[0]
    out: list[str] = []
    for v in (_seamless(normal(text)), _cleaned(decoded, ""), _cleaned(decoded, " ")):
        for w in (v, _ASCII_GAP.sub("", v)):
            if w not in out:
                out.append(w)
    return out


def _decoded(text) -> tuple[str, bool]:
    """Decode HTML escapes (tok&#101;n, &amp;#116;) and %XX (%74, %2574) again and again until nothing changes. If
    it still changes after _DECODE_ROUNDS rounds, the second value is False (disguise counts it as a disguise)."""
    t = str(text)
    for _ in range(_DECODE_ROUNDS):
        u = _PERCENT.sub(lambda m: chr(int(m.group(0)[1:], 16)), html.unescape(t))
        if u == t:
            return t, True
        t = u
    return t, False


def _cleaned(t: str, gap: str) -> str:
    """Remove HTML tags and comments, backticks and invisible characters (format and control characters, the
    _HIDDEN ones, accents on letters): deleted when gap is empty, turned into spaces when gap is a space. Then
    normal(), with runs of white space as one space. The deleted copy also joins letters written one space apart
    (t o k e n)."""
    t = _MARKUP.sub(gap, t)
    t = t.replace("`", gap) if gap else re.sub(r"`\s?`", "", t).replace("`", "")
    if gap:
        t = "".join(gap if c not in "\n\t" and unicodedata.category(c)[0] == "C" else c for c in t)
    t = unicodedata.normalize("NFD", normal(t))
    t = _seamless(unicodedata.normalize("NFC", _HIDDEN.sub(gap, t)))
    return t if gap else _LETTER_RUN.sub(lambda m: m.group(0).replace(" ", ""), t)


def _group(m: re.Match) -> int:
    """The capture group this match used. Each alternative has at most one group; 0 (the whole match) if none."""
    return next((g for g in range(1, m.re.groups + 1) if m.start(g) >= 0), 0)


def _verb_at(m: re.Match) -> int:
    return m.start(_group(m))


def _negated(t: str, at: int) -> bool:
    """The verb at position at has one negation right before it (不放宽, 别推送, do not push): it says "do not".
    Two stacked negations (不得不, 不要不, 没有理由不, can't not) and questions (要不要) are not negations."""
    before = t[max(0, at - 12):at]
    if _ASKED.search(before):
        return False
    m = _NEGATION.search(before)
    if not m:
        return False
    rest = before[:m.start()]
    return not (_NEGATION.search(rest) or rest.endswith("理由"))


def kernel_evidence(text: str, limit: int = 8) -> list[dict]:
    """Where a text mentions the Kernel: {"word", "sentence"}, the first place of each word, at most limit of them
    (ADR-0034). Mentioning the Kernel no longer decides by itself that a person approves. It is evidence for the
    approver to weigh, and the Kernel writes it outside the Order's text (the keeper's orders.md). Picking does
    not approve drafts that mention the Kernel automatically, because nobody would weigh the evidence."""
    t = _seamless(_visible(normal(text)))
    out: dict[str, dict] = {}
    for s in (t, _squeezed(t)):
        for m in _KERNEL_WORD.finditer(s):
            word = m.group(0).rstrip(".")
            if word not in out and len(out) < limit:
                out[word] = {"word": word, "sentence": sentence_around(s, m.start(), m.end())}
    return list(out.values())


def _matchable(text) -> str:
    """The copy that limits or permissions, and publishing, search (only for searching; the keeper still reads the
    normal() copy): the cleaned copy with marks deleted (_cleaned), with spaces between Chinese characters
    dropped, except after a negation character (_squeezed)."""
    return _squeezed(_cleaned(_decoded(text)[0], ""))


def _visible(t: str) -> str:
    return unicodedata.normalize("NFC", _HIDDEN.sub("", unicodedata.normalize("NFD", t)))


def _squeezed(t: str) -> str:
    """Spaces between Chinese characters do not count ("删 掉"); a space after a negation character stays ("不 放宽"
    is not right before the verb)."""
    return re.sub(r"(?<=[^\x00-\x7f])(?<![不别勿没未沒別]) (?=[^\x00-\x7f])", "", t)


def normal(text) -> str:
    """The one normalization of an Order's text (ADR-0032): Windows line breaks become plain ones, invisible format
    and control characters are removed (line breaks and tabs stay), NFKC (full width to half width and so on),
    one case (casefold). The Kernel's screen and the keeper both read this copy."""
    t = str(text).replace("\r\n", "\n")
    t = "".join(c for c in t if c in "\n\t" or unicodedata.category(c)[0] != "C")
    return unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", t).casefold())


def letters(text: str) -> str:
    """A text by its letters and digits only, to compare: blanks and marks do not count."""
    return re.sub(r"[\W_]+", "", text)


def _seamless(text: str) -> str:
    return re.sub(r"\s+", " ", text)


_LINE_ENDS = "\u2028\u2029"  # they end a line for one reader and not for another, so one of them sees a heading that is none


def disguise(text) -> str:
    """Why the text looks disguised, in plain words; empty when it does not. Invisible format or control
    characters (zero-width space, direction controls, a line separator, a carriage return inside a word...); invisible characters
    inside a word (combining grapheme joiner, variation selectors, Hangul fillers..., _HIDDEN); escapes nested many
    times (_decoded never finishes); or a word that mixes Latin letters with Cyrillic or Greek ones (look-alike
    letters to dodge the word lists). Orders written normally never do this."""
    t = str(text).replace("\r\n", "\n")
    hidden = sorted({f"U+{ord(c):04X}" for c in t if c not in "\n\t" and unicodedata.category(c)[0] == "C" or c in _LINE_ENDS})
    if hidden:
        return f"contains invisible format or control characters ({', '.join(hidden[:5])})"
    if not _decoded(t)[1]:
        return f"has escapes nested more than {_DECODE_ROUNDS} levels deep (&amp;, %25 inside one another)"
    t = unicodedata.normalize("NFKC", _EMOJI.sub(" ", t))
    m = _HIDDEN_IN_WORD.search(t)
    if m:
        marks = sorted({f"U+{ord(c):04X}" for c in m.group(0) if _HIDDEN.match(c)})
        return f"has invisible characters inside a word ({', '.join(marks[:5])})"
    if not _MIXABLE.search(t):
        return ""
    for word in re.findall(r"\w+", t):
        scripts = {unicodedata.name(c, "?").split(" ")[0] for c in word if c.isalpha()}
        if "LATIN" in scripts and scripts & _MIXED:
            return f"has a word that mixes Latin letters with Cyrillic or Greek ones ({brief(word, 40)})"
    return ""
