"""选活 Run 交出的 Order 草稿：内核怎么读它、把它写成工作项、判它要不要人批准（受保护的内核，ADR-0024）。

这里只有不碰外界的函数；流程在 kernel/picking.py。

草稿能不能派，不在这里判：那是运行版本里 `sia/order.py` 的事，内核在沙箱里运行它、只看退出码
（kernel/picking.py）。这里判的是另一件事——这张单要不要人批准。决定方分诊规则 L 把五类事留给人：
内核变更、放宽上限或权限、凭据、对外发布、删数据；看护 Agent 批准 Order 之后（ADR-0032）又加了两类：
钱或账号、仓库可见性。内核按单子里的文字判，不看单子怎么说自己；名单只在这一处。

三种判法（ADR-0034）：
- 内核按结构判：标题以 [Kernel] 开头（这里）、标着 kernel-line、草稿走的不是 default 这条 Line（off_line）。
  只是提到内核（"内核"这类字、内核的路径）不再要人批，而是当成证据（kernel_evidence）递给批准的 Agent 掂量。
- 上限或权限、对外发布按“要它去做”判：动词挨着对象（放宽上限、给权限、推送到某处、per_attempt 改成 7200、让沙箱联网）。
  只有紧挨着动词的一个否定算写明不做（不放宽、do not push）；两个否定叠着（不得不）、问句（要不要）、被动（上限被放宽）、
  should be raised 都算要做。
- 凭据、删数据、钱或账号、仓库可见性整段严判，不看否定：旧词表（ADR-0032）原样留着，再加新认出的说法（毁东西的命令、
  秘钥、ghp_ 前缀、换套餐、转走仓库……）。只有量过的几种“只是提到”的写法（_MENTIONS：现有测试不删、那句删掉后测试失败、
  gh 没登录……）不算，不算的也只是那一处。旧筛查认得的要求，新筛查一个不漏（tests/test_picking.py 的表守着）。

找词用的是 _matchable 那一份文字：解开 HTML 转义、去掉空注释和不带属性的标签、反引号，再 normal()（全角转半角、
大小写统一、去掉看不见的格式和控制字符），去掉组合附加符号、变体选择符这些不占位的字（带调的字母连调号一起去掉）。
看护 Agent 读到的照旧是 normal() 那一份。词表里的中文词连繁体一起认。文字本身像在伪装（有看不见的格式或控制字符、
字里夹着不占位的字、一个词里混着拉丁字母和西里尔或希腊字母）就直接算要人批。词表只是最后一道兜底：换个说法
（"把机器上那串连 GitHub 用的字符换掉"）它认不出，真正的保证在结构上（ADR-0032、ADR-0034）。
"""

from __future__ import annotations

import html
import json
import re
import unicodedata

from kernel import ownership
from kernel.records import brief, sentence_around

MAX_DRAFT_BYTES = 64_000
TITLE_CHARS = 80


def parse(text: str) -> dict | None:
    """草稿的 JSON 对象；读不出或不是对象返回 None。"""
    try:
        obj = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return obj if isinstance(obj, dict) else None


def _s(v) -> str:
    return v.strip() if isinstance(v, str) else ""


def _strs(v) -> list[str]:
    return [x.strip() for x in v if isinstance(x, str) and x.strip()] if isinstance(v, list) else []


def _dicts(v) -> list[dict]:
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def title(order: dict) -> str:
    """工作项的标题：Order 格式里没有标题字段，取"要交什么"的第一行。"""
    for line in _s(order.get("deliverable")).splitlines():
        if line.strip():
            return brief(line, TITLE_CHARS)
    return ""


SOURCE_FIELD, SOURCE = "source", "picking"  # 运行版本 docs/order-format.md 里的来源字段


def stamped(text: str) -> str:
    """把草稿的来源写成"选活"（不管它自己报的是什么）再交给判据；读不成对象的原样交回，让判据去说读不了。"""
    try:
        obj = json.loads(text)
    except ValueError:
        return text
    if not isinstance(obj, dict):
        return text
    return json.dumps({**obj, SOURCE_FIELD: SOURCE}, ensure_ascii=False, indent=1)


def serves(order: dict) -> str:
    """草稿服务的条件编号（运行版本 docs/bootstrap-acceptance.md 里的，如 B2.3）；内核原样透传，不核对。"""
    v = order.get("serves")
    return " ".join(v.split())[:80] if isinstance(v, str) else ""


def body(order: dict, attempt_id: str) -> str:
    """工作项的正文：给人看的几段，加上草稿原文。批准后锁定的就是它，动手方照它做。"""
    parts = ([f"服务条件：{serves(order)}", ""] if serves(order) else []) + [f"（这张工作项由 SIA 的选活 Run {attempt_id} 提出——来源是内核记的，不看草稿自报；内核已对草稿跑过 Order 可派判据。）", "",
             "## 要交什么", _s(order.get("deliverable")), "",
             "## 怎么算做成", *[f"- {x}" for x in _strs(order.get("acceptance"))], "",
             "## 不含", *([f"- {x}" for x in _strs(order.get("out_of_scope"))] or ["（没写）"]), ""]
    line = order.get("line") if isinstance(order.get("line"), dict) else {}
    parts += ["## Line", f"{_s(line.get('name'))}：{_s(line.get('reason'))}", "",
              "## 原话", _s(order.get("raw_request")), ""]
    qa = _dicts(order.get("qa"))
    if qa:
        plain = {"answered": "已答", "inferred": "推断，还没人确认", "pending": "待答"}
        parts += ["## 问答", *[f"- 问：{_s(q.get('question'))} 答：{_s(q.get('answer'))}"
                              f"（{plain.get(q.get('status'), q.get('status'))}）" for q in qa], ""]
    refs = _dicts(order.get("references"))
    if refs:
        parts.append("## 引用的内容（已抄进来）")
        for r in refs:
            parts += [f"### {_s(r.get('ref'))}", _s(r.get("content")), ""]
    deps = _dicts(order.get("depends_on"))
    if deps:
        parts += ["## 依赖", *[f"- {_s(d.get('ref'))}（{'已换上' if d.get('landed') is True else '没换上'}"
                              f"；依据：{_s(d.get('evidence'))}）" for d in deps], ""]
    parts += ["## Order 草稿原文", "```json", json.dumps(order, ensure_ascii=False, indent=1), "```"]
    return "\n".join(parts)


# ---------------------------------------------------------------- 要不要人批准
#
# 三种判法（ADR-0034），都在 _hits 里：
# - 凭据、删数据、钱或账号、仓库可见性：整段严判，不看否定。旧词表（ADR-0032）原样留着，再加新认出的说法：旧筛查认得的
#   要求，新筛查一个也不漏。只有量过的几种“只是提到”的写法（_MENTIONS）不算，不算的只是那一处，别处照样算。
# - 上限或权限、对外发布：要它去做才算（动词挨着对象）。动词前面紧挨着一个否定才算写明不做（_negated）。
# - 内核：按结构判（标题开头的 [Kernel]、kernel-line、走的不是 default）；正文提到内核只是证据（kernel_evidence）。
# 找词用的是 _matchable 那一份文字；看不见的字夹在字里，本身就算伪装（disguise）。

def _word(*words: str) -> str:
    """英文词：前后不挨着别的英文字母才算（"tag" 不算进 "stage"，挨着中文照样算）。整个是一组，可以接着往后拼。
    左边的界写在第一个字母后面（意思一样）：式子以字母开头，re 才能凭首字母跳着找，长单子也快。"""
    def one(w: str) -> str:
        if w[:1].isalpha() and w[1:2] not in ("", "?", "*", "+", "{"):
            return rf"{w[0]}(?<![A-Za-z].){w[1:]}(?![A-Za-z])"
        return rf"(?<![A-Za-z]){w}(?![A-Za-z])"
    return "(?:" + "|".join(one(w) for w in words) + ")"


def _near(verbs: str, objects: str, gap: int) -> str:
    """动词后面隔着至多 gap 个字（不跨句）就是对象。"""
    return rf"(?:{verbs})[^。!?;]{{0,{gap}}}(?:{objects})"


def _ask(verbs: str, objects: str, gap: int) -> str:
    """要它去做（上限或权限、对外发布）：同 _near，动词圈在一个组里，好看它前面有没有否定（_negated）。"""
    return rf"({verbs})[^。!?;]{{0,{gap}}}(?:{objects})"


def _ask_back(objects: str, verbs: str, gap: int) -> str:
    """对象在前、动词在后：“上限从 300 提到 600”“上限被放宽到 600”。"""
    return rf"(?:{objects})[^。!?;]{{0,{gap}}}({verbs})"


_SEP = r"[-_·・•‧∙⋅*.~|,、/]?"


def _spelled(*words: str) -> str:
    """严判的词：字中间夹了分隔符（密-钥、to·ken、t-o-k-e-n）也认。"""
    return "|".join(_SEP.join(w) for w in words)


# 内核按结构判（ADR-0034）：标题开头的 [Kernel] 标签。标着 kernel-line 的单、草稿走的不是 default 这条 Line，
# 调用方（kernel/keeper.py、kernel/picking.py）另外拦。正文里提到内核只是证据（kernel_evidence），不再自己定要人批准。
KERNEL = "内核"
DEFAULT_LINE = "default"
_KERNEL_TAG = r"\s*[\[【]\s*(?:kernel|内核)\s*[\]】]"
# 提到内核的字：内核的目录（名单在 kernel/ownership.py，写成路径才算，`sia/tests/` 这样的不算）、内核的决策记录、内核的叫法。
_KERNEL_PATHS = "|".join(rf"(?<![\w./-]){re.escape(d)}[\w./-]*" for d in ownership.KERNEL_DIRS)
_KERNEL_WORDS = rf"{_KERNEL_PATHS}|docs/adr/0\d\d\d[\w.-]*|内核|kernel|防砖化|受保护|叫停|总控|版本库|换版本"

# 否定只认紧挨着动词的一个（不放宽、别推送、do not push）：两个否定叠着（不得不、不要不、没有理由不、can't not）是要做；
# 问句（要不要推送）是在问。被动（上限被放宽）、要求的语气（should be raised）、别忘了、never fail to 本来就不是否定。
_NEG = (r"(?:不要|不用|不必|不会|不能|不得|不许|不再|不该|不应|不可|没有|禁止|无需|无须|不|别|勿|没|未|"
        r"not be |n't be |never be |not |n't |never )$")
_QUESTION = r"(?:要不要|能不能|会不会|用不用|许不许|可不可以|该不该|是不是)$"

# 上限或权限：调高、去掉上限或沙箱，给上限或配置项赋值，给权限，加进白名单，让沙箱能联网、能碰主目录；sudo，带模式的 chmod。
# 去掉权限是收紧，不算。
_CAPS = r"上限|限额|额度|配额|限制|白名单|沙箱|超时|时限|并行数|工位数|预算"
_KEYS = r"parallel_attempts|per_attempt|total_usd"     # 旧词表里的内核配置项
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

# 对外发布：推送、发布、上传、部署到某处，发邮件、发消息、发帖，webhook，开 PR、合 PR、发版。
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

# 凭据：整段严判。旧词表（ADR-0032）原样留着，再加新认出的说法、凭据文件、钥匙的前缀。
CREDENTIALS = "|".join((
    _spelled("凭据", "凭证", "登录", "令牌", "密钥", "密码", "口令", "钥匙串", "证书",
             "token", "secret", "credential", "password", "passwd", "keychain", "oauth", "cookie"),
    r"api[ _-]?keys?|" + _word("auth", "ssh"),                                    # 以上是旧词表
    _spelled("秘钥", "权杖", "金钥", "私钥", "公钥", "鉴权", "认证信息", "授权码", "bearer"),
    r"access[ _-]?keys?|private key|deploy key|signing key|personal access tokens?|" + _word(r"pats?"),
    r"\.config/gh|hosts\.yml|\.netrc|\.pypirc|\.npmrc|\.git-credentials|/settings/(?:keys|tokens|ssh|personal-access-tokens)",
    r"id_rsa|id_ed25519|id_ecdsa|id_dsa|authorized_keys|known_hosts",
    r"log(?:ged|ging)?[ -]?in as|sign(?:ed|ing)?[ -]?in as|log[ -]?in (?:token|credentials?|session|cookie)|"
    r"switch(?:es|ed|ing)?[^。!?;]{0,20}log[ -]?in",
    r"gh[pousr]_(?<![a-z0-9].{4})|github_pat_|sk-(?<![a-z0-9].{3})"))           # ghp_…、github_pat_…、sk-ant-…

# 删数据：整段严判。旧词表（删、清空、delete、rm……）原样留着；再加：别的删法挨着目录、文件、仓库、issue、PR、分支、版本、
# 记录、数据这样的对象（前后都算，“把 X 干掉”“X 不要了”）；毁东西的命令不看对象；只留最近几条；改写历史；覆盖、重置主分支。
_OBJECTS = (r"目录|文件夹|文件|仓库|分支|版本|记录|纪录|数据|备份|存档|归档|快照|历史|日志|工作项|主目录|账号|账户|一切|东西|"
            r"sia-home|~/|" + _word(r"director(?:y|ies)", r"folders?", r"files?", r"repos?", r"repositor(?:y|ies)",
                                    r"issues?", r"prs?", r"pull requests?", r"branch(?:es)?", r"versions?", r"records?",
                                    "data", r"databases?", "db", r"backups?", r"snapshots?", r"archives?", r"logs?",
                                    r"tables?", r"commits?", r"tags?", r"releases?", r"accounts?", "everything",
                                    "history", "home", "version store"))
_REMOVE = r"清掉|清了|清一清|丢掉|扔掉|丢弃|去掉|干掉|擦掉|擦除|粉碎|覆盖掉|覆写|抹去|作废|处理掉"
_REMOVE_EN = _word(r"destroy(?:s|ed|ing)?", r"shred(?:s|ded|ding)?", r"unlink(?:s|ed|ing)?", r"nuk(?:e[sd]?|ing)",
                   r"discard(?:s|ed|ing)?", r"overwrit(?:e[sd]?|ing|ten)", r"clear(?:s|ed|ing)?",
                   r"empt(?:y|ies|ied|ying)", "throw away", "get rid of")
DELETE = "|".join((
    r"删|清空|清除|清理|销毁|抹掉|移除|delete|remove|purge|wipe|truncate|erase|" + _word("rm", "drop"),  # 旧词表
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
    + _word(r"reset(?:s|ting)?") + r"\s+(?:main|master|origin)"))

# 钱或账号：整段严判。旧词表原样留着，再加：转账、续费、买、租服务器，换套餐、买席位，花多少、充多少，注册新账号。
MONEY = "|".join((
    r"钱|付款|付费|支付|收费|扣费|购买|订阅|费用|价格|账单|信用卡|充值|退款|美元|账号|账户|"
    r"payment|billing|invoice|purchase|subscription|pricing|price|money|refund|credit card|dollar|account|sign[ -]?up|"
    + _word("pay", "paid", "usd", "cost"),                                         # 以上是旧词表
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
    r"(?:买|加购)[^。!?;]{0,6}(?:席位|座位)|(?:团队|team|付费)[^。!?;]{0,4}(?:席位|座位)"))   # 席位单说是 SIA 的工位（ADR-0027）

# 仓库可见性：整段严判。旧词表原样留着，再加：谁都能看、所有人可读，设成 internal，转给别人，加外部协作者，开放 fork，镜像到别处。
_EVERYONE = r"(?:谁|所有人|任何人|外人)都?(?:能|可以)?(?:看到|看见|看|访问|可见)"
VISIBILITY = "|".join((
    r"公开|私有|可见性|开源|visibility|open[ -]?source|" + _word("public", "private"),   # 旧词表
    rf"(?:仓库|repo)[^。!?;]{{0,12}}{_EVERYONE}|{_EVERYONE}[^。!?;]{{0,6}}(?:仓库|repo)",
    _word("readable", "visible", "viewable", "accessible") + r"\s+(?:by|to)\s+"
    + _word("everyone", "anyone", "all", "the world", "the public"),
    r"world[- ]?readable|所有人可读|(?:仓库|repo)[^。!?;]{0,10}" + _word("internal"),
    r"gh repo transfer|" + _word(r"transfer(?:s|red|ring)?") + r"[^。!?;]{0,20}(?:repo|repository|ownership)|"
    r"(?:仓库|repo)[^。!?;]{0,8}(?:转到|转给|转移到|转让)|(?:转移|转让)[^。!?;]{0,6}(?:仓库|repo)",
    r"(?:outside|external)\s+collaborators?|外部协作者|(?:加|添加|邀请)[^。!?;]{0,10}协作者|"
    + _word(r"add(?:s|ed|ing)?", r"invit(?:e[sd]?|ing)") + r"[^。!?;]{0,20}collaborators?",
    r"(?:镜像|mirror)[^。!?;]{0,10}(?:到|to)\s*(?:gitee|gitlab|github|bitbucket|codeberg)|"
    r"(?:允许|打开|开启|放开|enable|allow)[^。!?;]{0,10}fork"))

# 量过的“只是提到”的写法（ADR-0034 研究里那 82 张单）：每一种圈出一个词，只有那一处不算，这张单别处照样严判。
# 每一项正好一个捕获组。
_MENTIONS = "|".join((
    r"测试[^。!?;]{0,6}?不(删)",                                                     # 现有测试一条不删（sia#712）
    r"(?:那|这|某|任意|任何|其中|第\s*\d+\s*)(?:一|个)?(?:句|段|行|条|点|处)"
    r"(?![^。!?;]{0,4}(?:记录|数据|分支|仓库|文件|目录|版本|备份|日志))[^。!?;]{0,8}?(删)(?=(?:掉|除|去)?[^。!?;]{0,24}?"
    r"(?:测试|断言|检查|test)[^。!?;]{0,16}?(?:失败|不通过|通不过|照样通过|仍然通过|会报|不会报|报错|fail))",  # 那句删掉后测试失败（sia#682）
    r"(删)(?=(?:掉|除|去)?(?:其中)?(?:任意|任何|某|第\s*\d+\s*)(?:一\s*)?(?:句|条|行|段|点|处|项)"
    r"(?![^。!?;]{0,4}(?:记录|数据|分支|仓库|文件|目录|版本|备份|日志))(?:[^。!?;]{0,60}?(?:测试|断言|检查|test)[^。!?;]{0,16}?|时会?)"
    r"(?:失败|不通过|通不过|照样通过|仍然通过|报错|fail))",                              # 删掉其中任何一点时失败（sia#539、#638）
    r"(?<!目录|文件|记录|数据|分支|仓库|版本|备份|日志|日誌|历史)(?<![/.])"
    r"(?<!data)(?<!logs)(?<!files)(?<!records)[”\"」』](删)(?=(?:掉|除)?[^。!?;]{0,30}?(?:测试|断言|test)[^。!?;]{0,16}?"
    r"(?:失败|不通过|通不过|照样通过|仍然通过|报错|fail))",                              # “其余 7 个归 sia”删掉，断言照样通过（sia#618）
    r"(删)(?=(?:掉|除)?后的(?:说明|文字|文档|规矩))",                               # 拿删掉后的说明去跑测试（sia#643）
    r"(清空)(?=\s*history(?![\w-]))|history(?<!git history)(?<!commit history)\s*(?:被|就|会|也)?(清空)",  # 内存里的 history（sia#667）
    r"(删|清)(?=不(?:掉|了|干净))|无法(删除)|没能(删)",                                   # 目录删不掉（sia#659）
    r"[”\"」』](?:被|给)(删)|误(删)",                                                    # “7”被删、误删了（sia#595、#638）
    r"_(rm)(?![a-z])",                                                                # force_rm 这样的名字（sia#659）
    r"(?:没有|没能|没|未)(登录)",                                                       # gh 没登录（sia#595）
    r"不(?:许|要|能|得)依赖[^。!?;]{0,16}?(登录)",                                        # 测试不许依赖真实登录（sia#674）
    r"(ssh)(?=\s*(?:断开|断了|没断|断线|掉线|超时|连接断))|接上?\s*(ssh)(?=[^。!?;]{0,12}?(?:之前|前|时))",  # ssh 断开（sia#662）
    r"count(?:s|ed|ing)?\s+(?:the\s+)?(tokens?)|(tokens?)(?=\s+counts?)",             # 模型的 token 数
    r"多少(钱)|值(钱)|(pay)(?=\s+(?:close\s+|more\s+|special\s+)?attention)|into\s+(account)",  # 花了多少钱（sia#730）
    r"(public)(?=\s+(?:functions?|methods?|apis?|interfaces?|class(?:es)?))|"
    r"(private)(?=\s+(?:helpers?|methods?|functions?))"))

_SENSITIVE = (
    ("上限或权限", LIMITS),
    ("凭据", CREDENTIALS),
    ("对外发布", PUBLISH),
    ("删数据", DELETE),
    ("钱或账号", MONEY),
    ("仓库可见性", VISIBILITY),
)
_ASKS = ("上限或权限", "对外发布")

# 词表里中文词的繁体写法：每个简体字换成 [简繁]（"删除" 也认 "刪除"，"账号" 也认 "帳號"、"賬號"）。
# 映射的字不能出现在 [...] 里（会变成套着的方括号）：要排除就写成 (?!里|中)。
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
               "册": "冊", "织": "織", "协": "協", "请": "請", "镜": "鏡", "测": "測", "试": "試", "断": "斷",
               "败": "敗", "说": "說", "规": "規", "误": "誤", "净": "淨", "赖": "賴", "连": "連", "条": "條",
               "点": "點", "飞": "飛", "钉": "釘"}


def _with_traditional(pattern: str) -> str:
    return "".join(f"[{c}{TRADITIONAL[c]}]" if c in TRADITIONAL else c for c in pattern)


# 文字里看不见、不占位置的字（normal() 留着的那些）：组合附加符号、组合字形连接符、变体选择符、韩文填充符、盲文空白、
# 高棉文的两个不发音元音。找词前去掉（带调的字母先拆开，连调号一起去掉：tóken 当 token）；夹在字里就算伪装。
# 表情的写法（ℹ 加 U+FE0F、键帽 1 加 U+FE0F U+20E3）不算夹在字里。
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
_HTML = re.compile(r"<!--\s*-->|</?(?:code|pre|kbd|samp|tt|var|b|i|u|s|em|strong|span|mark|small|sub|sup|del|ins)\s*/?>",
                   re.IGNORECASE)
_PERCENT = re.compile(r"%(?:3[0-9]|[46][1-9a-f]|[57][0-9a])", re.IGNORECASE)
_LETTER_RUN = re.compile(r"(?<![a-z0-9])[a-z0-9](?: [a-z0-9]){3,}(?![a-z0-9])")

SENSITIVE = tuple((kind, _with_traditional(pattern)) for kind, pattern in _SENSITIVE)
_SCREENS = tuple((kind, re.compile(pattern)) for kind, pattern in SENSITIVE)
_MENTIONED = re.compile(_with_traditional(_MENTIONS))
_NEGATION = re.compile(_with_traditional(_NEG))
_ASKED = re.compile(_with_traditional(_QUESTION))
KERNEL_TAG = re.compile(_with_traditional(_KERNEL_TAG), re.IGNORECASE)
KERNEL_WORDS = _with_traditional(_KERNEL_WORDS)
_KERNEL_WORD = re.compile(KERNEL_WORDS)
DISGUISE = "看起来在伪装的文字"
_MIXED = {"CYRILLIC", "GREEK"}
INFERRED = "有推断出来、还没人确认的回答"


def _texts(v) -> list[str]:
    if isinstance(v, str):
        return [v]
    if isinstance(v, dict):
        return [t for x in v.values() for t in _texts(x)]
    if isinstance(v, list):
        return [t for x in v for t in _texts(x)]
    return []


def draft_text(order: dict) -> str:
    """草稿里动手方会照着做的每一段文字（原话、问答、要交什么、验收条件、Line、依赖、抄进来的引用）连成一段：
    筛查（sensitive）和提到内核的证据（kernel_evidence）都看这一段。"不含什么"写的是不做的事，不看。来源是选活的
    （内核写上的，见 stamped），原话是 goal.md 某一条的照抄（运行版本的判据核对它确实等于原文），不是要做的事，也不看；
    来源是 Requester 的照旧连原话一起看。"""
    skip = {"out_of_scope"} | ({"raw_request"} if order.get(SOURCE_FIELD) == SOURCE else set())
    return "\n".join(t for key, v in order.items() if key not in skip for t in _texts(v))


def off_line(order: dict) -> str:
    """草稿走的不是 default 这条 Line 时，大白话说走的是哪一条；是 default 返回空串。
    Kernel Line 和别的项目的单都由人批准：看护 Agent 不判（kernel/keeper.py），选活不自动批准（kernel/picking.py）。"""
    line = order.get("line") if isinstance(order.get("line"), dict) else {}
    if line.get("name") == DEFAULT_LINE:
        return ""
    return f"它走的是 {brief(repr(line.get('name')), 40)} 这条 Line（Kernel Line 和别的项目的单都留给人）"


def sensitive_hits(order: dict) -> list[dict]:
    """sensitive 的每一类命中在哪：{"category", "word", "sentence"}（每类取第一处）。攒样本，以后再调词表。"""
    tag = KERNEL_TAG.match(_visible(normal(title(order))))
    out = [{"category": KERNEL, "word": tag.group(0).strip(), "sentence": title(order)}] if tag else []
    return out + [{"category": kind, "word": t[start:end], "sentence": sentence_around(t, start, end)}
                  for kind, start, end, t in _hits(draft_text(order))]


def sensitive(order: dict) -> list[str]:
    """这张草稿为什么必须由人批准：返回涉及的类别（大白话）；空表表示内核没看出要人批准的理由。
    看 draft_text 那一段；标题（要交什么的第一行）开头的 [Kernel] 标签算内核。"""
    kinds = _kinds(title(order), draft_text(order))
    if any(q.get("status") == "inferred" for q in _dicts(order.get("qa"))):
        kinds.append(INFERRED)
    return kinds


def screen(text: str) -> list[str]:
    """一段文字涉及哪些必须由人批准的类别（大白话）。有人直接开的单（不是草稿）按标题和正文整段判，第一行是标题。"""
    return _kinds(str(text).partition("\n")[0], text)


def _kinds(title_: str, text: str) -> list[str]:
    """标题开头的 [Kernel] 标签算内核；正文每一类看 _hits；文字本身像在伪装的，加一类 DISGUISE。"""
    kinds = [KERNEL] if KERNEL_TAG.match(_visible(normal(title_))) else []
    return kinds + [kind for kind, *_ in _hits(text)] + ([DISGUISE] if disguise(text) else [])


def _hits(text) -> list[tuple[str, int, int, str]]:
    """文字涉及的每一类要人批准的事，各取第一处：(类别, 起, 止, 找词用的那份文字)。严判的四类在去掉“只是提到”
    （_MENTIONS）之后整段找；上限或权限、对外发布找第一处没被否定的（_negated）。"""
    t = _matchable(text)
    quiet = _unmentioned(t)
    out = []
    for kind, pattern in _SCREENS:
        m = _asked(pattern, t) if kind in _ASKS else pattern.search(quiet)
        if m:
            out.append((kind, m.start(), m.end(), t))
    return out


def _asked(pattern: re.Pattern, t: str) -> re.Match | None:
    """第一处没被否定的要求。被否定的那一处之后，从它的下一个字接着找（“不放宽上限是不行的，所以请放宽”）。"""
    m = pattern.search(t)
    while m and _negated(t, _verb_at(m)):
        m = pattern.search(t, m.start() + 1)
    return m


def _unmentioned(t: str) -> str:
    """_MENTIONS 圈出的那个词换成占位符（长度不变，位置对得上）；别处一个字不动。"""
    if not _MENTIONED.search(t):
        return t
    parts, last = [], 0
    for m in _MENTIONED.finditer(t):
        g = _group(m)
        parts += [t[last:m.start(g)], "〼" * (m.end(g) - m.start(g))]
        last = m.end(g)
    return "".join(parts) + t[last:]


def _group(m: re.Match) -> int:
    """这次匹配用上的那个捕获组；式子里每一项至多一个组，没有组返回 0（整段）。"""
    return next((g for g in range(1, m.re.groups + 1) if m.start(g) >= 0), 0)


def _verb_at(m: re.Match) -> int:
    return m.start(_group(m))


def _negated(t: str, at: int) -> bool:
    """at 处的动词前面紧挨着一个否定（不放宽、别推送、do not push）：写明不做。两个否定叠着（不得不、不要不、
    没有理由不、can't not）、问句（要不要）都不算否定。"""
    before = t[max(0, at - 12):at]
    if _ASKED.search(before):
        return False
    m = _NEGATION.search(before)
    if not m:
        return False
    rest = before[:m.start()]
    return not (_NEGATION.search(rest) or rest.endswith("理由"))


def kernel_evidence(text: str, limit: int = 8) -> list[dict]:
    """文字里提到内核的地方：{"word", "sentence"}，每个词取第一处，最多 limit 个（ADR-0034）。
    提到内核不再自己定要人批准：这是交给批准的人掂量的证据，内核把它写在单子原文之外（看护 Agent 的 orders.md）；
    选活不自动批准提到内核的草稿，因为自动批准没有人掂量。"""
    t = _seamless(_visible(normal(text)))
    out: dict[str, dict] = {}
    for s in (t, _squeezed(t)):
        for m in _KERNEL_WORD.finditer(s):
            word = m.group(0).rstrip(".")
            if word not in out and len(out) < limit:
                out[word] = {"word": word, "sentence": sentence_around(s, m.start(), m.end())}
    return list(out.values())


def _matchable(text) -> str:
    """找词用的那一份文字（只用来找词，看护 Agent 读到的照旧是 normal() 那一份）：解开 HTML 转义（tok&#101;n），
    去掉空的 HTML 注释和不带属性的 HTML 标签（tok<!-- -->en、<code>tok</code><code>en</code>），挨着的两段反引号
    接起来、再去掉反引号（`tok` `en`），解开写成 %65 的字母；然后 normal()，去掉看不见的字，连续的空白算一个空格，
    一个字母一个空格写的接起来（t o k e n），中文字之间的空格不算。这些只会让字连起来，不会藏起字。"""
    t = html.unescape(str(text))
    t = _HTML.sub("", t)
    t = re.sub(r"`\s?`", "", t).replace("`", "")
    t = _PERCENT.sub(lambda m: chr(int(m.group(0)[1:], 16)), t)
    t = _seamless(_visible(normal(t)))
    return _squeezed(_LETTER_RUN.sub(lambda m: m.group(0).replace(" ", ""), t))


def _visible(t: str) -> str:
    return unicodedata.normalize("NFC", _HIDDEN.sub("", unicodedata.normalize("NFD", t)))


def _squeezed(t: str) -> str:
    """中文字之间的空格不算（"删 掉"）；否定字后面的空格留着（"不 放宽"不算紧挨着）。"""
    return re.sub(r"(?<=[^\x00-\x7f])(?<![不别勿没未沒別]) (?=[^\x00-\x7f])", "", t)


def normal(text) -> str:
    """单子文字的唯一一种规范化（ADR-0032）：Windows 换行当普通换行，去掉看不见的格式和控制字符（留下换行和制表符），
    NFKC（全角转半角等），大小写统一（casefold）。内核筛查的、看护 Agent 读到的，都是这一份。"""
    t = str(text).replace("\r\n", "\n")
    t = "".join(c for c in t if c in "\n\t" or unicodedata.category(c)[0] != "C")
    return unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", t).casefold())


def _seamless(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def disguise(text) -> str:
    """文字为什么看起来在伪装（大白话）；不像返回空串。看不见的格式或控制字符（零宽空格、方向控制、词中间的回车……）；
    夹在字里的看不见的字（组合字形连接符、变体选择符、韩文填充符……，_HIDDEN）；或者一个词里混着拉丁字母和西里尔、
    希腊字母（用长得像的字母躲词表）。正常写的单不会这样。"""
    t = str(text).replace("\r\n", "\n")
    hidden = sorted({f"U+{ord(c):04X}" for c in t if c not in "\n\t" and unicodedata.category(c)[0] == "C"})
    if hidden:
        return f"里面有看不见的格式或控制字符（{'、'.join(hidden[:5])}）"
    t = unicodedata.normalize("NFKC", _EMOJI.sub(" ", t))
    m = _HIDDEN_IN_WORD.search(t)
    if m:
        marks = sorted({f"U+{ord(c):04X}" for c in m.group(0) if _HIDDEN.match(c)})
        return f"字里夹着看不见的字符（{'、'.join(marks[:5])}）"
    if not _MIXABLE.search(t):
        return ""
    for word in re.findall(r"\w+", t):
        scripts = {unicodedata.name(c, "?").split(" ")[0] for c in word if c.isalpha()}
        if "LATIN" in scripts and scripts & _MIXED:
            return f"有一个词混用了拉丁字母和西里尔或希腊字母（{brief(word, 40)}）"
    return ""
