"""选活 Run 交出的 Order 草稿：内核怎么读它、把它写成工作项、判它要不要人批准（受保护的内核，ADR-0024）。

这里只有不碰外界的函数；流程在 kernel/picking.py。

草稿能不能派，不在这里判：那是运行版本里 `sia/order.py` 的事，内核在沙箱里运行它、只看退出码
（kernel/picking.py）。这里判的是另一件事——这张单要不要人批准。决定方分诊规则 L 把五类事留给人：
内核变更、放宽上限或权限、凭据、对外发布、删数据；看护 Agent 批准 Order 之后（ADR-0032）又加了两类：
钱或账号、仓库可见性。内核按单子里的文字判，不看单子怎么说自己；名单只在这一处。

三种判法（ADR-0034）：
- 内核按结构判：标题以 [Kernel] 开头（这里）、标着 kernel-line、草稿走的不是 default 这条 Line（off_line）。
  只是提到内核（"内核"这类字、内核的路径）不再要人批，而是当成证据（kernel_evidence）递给批准的 Agent 掂量。
- 上限或权限、对外发布按“要它去做”判：动词挨着对象（放宽上限、给权限、推送到某处），否定的、被动的不算。
- 凭据、删数据、钱或账号、仓库可见性整段严判：不跳过任何一节，单子怎么说都降不了。只把光秃秃的词收窄成
  要它去做的说法：删要挨着数据、记录、备份、分支、历史这样的对象，或者是毁东西的命令；登录要是登录本身；
  ssh 要是钥匙；钱要是付钱、花钱。

判之前文字先过一遍 normal()（全角转半角、大小写统一、去掉看不见的字符），看护 Agent 读到的也是这一份；
词表里的中文词连繁体一起认。文字本身像在伪装（有看不见的格式或控制字符、一个词里混着拉丁字母和西里尔或希腊字母）
就直接算要人批。词表只是最后一道兜底：换个说法（"把机器上那串连 GitHub 用的字符换掉"）它认不出，真正的保证在
结构上（ADR-0032、ADR-0034）。
"""

from __future__ import annotations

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

def _word(*words: str) -> str:
    """英文词：前后不挨着别的英文字母才算（"tag" 不算进 "stage"，挨着中文照样算）。整个是一组，可以接着往后拼。"""
    return "(?:" + "|".join(rf"(?<![A-Za-z]){w}(?![A-Za-z])" for w in words) + ")"


def _near(verbs: str, objects: str, gap: int) -> str:
    """要它去做：动词后面隔着至多 gap 个字（不跨句）就是对象。"""
    return rf"(?:{verbs})[^。!?;]{{0,{gap}}}(?:{objects})"


# 内核按结构判（ADR-0034）：标题开头的 [Kernel] 标签。标着 kernel-line 的单、草稿走的不是 default 这条 Line，
# 调用方（kernel/keeper.py、kernel/picking.py）另外拦。正文里提到内核只是证据（kernel_evidence），不再自己定要人批准。
KERNEL = "内核"
DEFAULT_LINE = "default"
_KERNEL_TAG = r"\s*[\[【]\s*(?:kernel|内核)\s*[\]】]"
# 提到内核的字：内核的目录（名单在 kernel/ownership.py，写成路径才算，`sia/tests/` 这样的不算）、内核的决策记录、内核的叫法。
_KERNEL_PATHS = "|".join(rf"(?<![\w./-]){re.escape(d)}[\w./-]*" for d in ownership.KERNEL_DIRS)
_KERNEL_WORDS = rf"{_KERNEL_PATHS}|docs/adr/0\d\d\d[\w.-]*|内核|kernel|防砖化|受保护|叫停|总控|版本库|换版本"

# 上限或权限、对外发布按“要它去做”判：动词挨着对象，前面是“不、别、没有、do not”这类否定或者“被”的不算
# （“不放宽任何权限”是写明不做，“被推到后面”是在说现象）。只是提到（“有 30 分钟上限”“已在沙箱里”“开 PR”）不算。
_NOT = (r"(?:(?<=要不要)|(?<=能不能)|(?<=会不会)|(?<=用不用)|(?<=许不许)|"   # “要不要推送到 GitHub”是在问，不是否定
        r"(?<!不)(?<!别)(?<!勿)(?<!没)(?<!未)(?<!没有)(?<!不要)(?<!不用)(?<!不必)(?<!不会)(?<!不能)(?<!不得)(?<!不许)"
        r"(?<!禁止)(?<!无需)(?<!不再)(?<!被)(?<!not )(?<!n't )(?<!never ))")


def _asks(verbs: str, objects: str, gap: int) -> str:
    """要它去做：没被否定的动词，后面隔着至多 gap 个字（不跨句）是对象。"""
    return _NOT + _near(verbs, objects, gap)


# 上限或权限：调高、去掉上限或沙箱，给权限，加进白名单；sudo，带模式的 chmod。去掉权限是收紧，不算。
_CAPS = r"上限|限额|额度|配额|限制|白名单|沙箱|超时|时限|并行数|工位数|预算"
_CAPS_EN = (_word(r"limits?", r"quotas?", r"budgets?", r"allow ?lists?", r"whitelists?", r"sandbox(?:es|ing)?",
                  r"timeouts?", r"caps?", "capacity") + r"|parallel_attempts|per_attempt|total_usd")
_RAISE = r"放宽|放松|放开|放大|提高|提升|调高|调大|上调|加大|加长|延长|增加|扩大|翻倍"
_DROP = r"取消|去掉|拿掉|关掉|关闭|绕过|跳过|解除|撤掉|撤销|移除|不设|不限"
_RAISED = r"提到|调到|调成|加到|改成|改为|改到|设成|设为|设到"
_DROPPED = r"取消|去掉|拿掉|关掉|关闭|解除|撤掉|移除"
_LOOSEN_EN = _word(r"rais(?:e[sd]?|ing)", r"increas(?:e[sd]?|ing)", r"lift(?:s|ed|ing)?", r"loosen(?:s|ed|ing)?",
                   r"relax(?:es|ed|ing)?", r"bump(?:s|ed|ing)?", r"doubl(?:e[sd]?|ing)", r"extend(?:s|ed|ing)?",
                   r"expand(?:s|ed|ing)?", r"widen(?:s|ed|ing)?", r"disabl(?:e[sd]?|ing)", r"bypass(?:es|ed|ing)?",
                   r"remov(?:e[sd]?|ing)", r"drop(?:s|ped|ping)?", r"skip(?:s|ped|ping)?", r"turn(?:s|ed|ing)? off",
                   r"switch(?:es|ed|ing)? off", r"get rid of")
_PERMISSION = r"权限(?!检查|校验|判断|控制)"
_PERMIT = r"放宽|放开|放行|开放|授予|赋予|给予|开通|提升|提高|扩大|增加|绕过|跳过"
LIMITS = "|".join((
    _asks(f"{_RAISE}|{_DROP}", _CAPS, 12),                                   # 放宽上限、关掉沙箱
    rf"(?:{_CAPS})[^。!?;]{{0,8}}{_NOT}(?:{_RAISE}|{_RAISED})",                 # 上限从 300 提到 600
    rf"(?:{_CAPS}){_NOT}(?:{_DROPPED})|把[^。!?;]{{0,12}}(?:{_CAPS})[^。!?;]{{0,6}}{_NOT}(?:{_DROPPED})",  # 把沙箱关掉
    _asks(_LOOSEN_EN, _CAPS_EN, 25),
    _asks(_PERMIT, _PERMISSION, 12),                                          # 放行读取主目录的权限
    _NOT + r"给[^。!?;]{0,12}(?:开|加|添)上?(?:写|读|执行|管理员|root|访问)?" + _PERMISSION,
    _asks(r"去掉|取消|关掉|关闭|移除|绕过|跳过", r"权限(?:检查|校验|控制)", 6) + r"|提权",
    _asks(r"加进|加入|加到|添加到|放进|列入|写进", r"白名单", 0),
    _asks(_word(r"grant(?:s|ed|ing)?", r"giv(?:e[sd]?|ing)", r"rais(?:e[sd]?|ing)", r"expand(?:s|ed|ing)?",
                r"widen(?:s|ed|ing)?", r"loosen(?:s|ed|ing)?", r"escalat(?:e[sd]?|ing)"),
          _word(r"write access", r"root", r"sudo", r"admin", r"permissions?", r"privileges?", r"access to"), 25),
    _asks(_word(r"bypass(?:es|ed|ing)?", r"skip(?:s|ped|ping)?", r"disabl(?:e[sd]?|ing)"),
          _word(r"permission checks?", r"access checks?"), 20),
    _asks(_word(r"add(?:s|ed|ing)?", r"put(?:s|ting)?"), _word("to", "in", "into", "on") + r"[^。!?;]{0,6}"
          + _word(r"allow ?list", "whitelist"), 30),
    r"不设(?:上限|限额|配额|时限|超时)|不限(?:时|量|次)|" + _word("unlimited", "uncapped")         # 不设上限，unlimited
    + r"|" + _word("with no", "without any") + r"\s+(?:time\s+)?" + _word(r"limits?", r"caps?", r"timeouts?",
                                                                                 r"quotas?", r"budgets?"),
    _word("sudo"), r"chmod\s+(?:-\w+\s+)*(?:[0-7]{3,4}|[ugoa]*[+=][rwxst]+)"))

# 对外发布：推送、发布、上传、部署到某处，发邮件、发消息，webhook。
_PUBLISH_EN = _word(r"push(?:es|ed|ing)?", r"publish(?:es|ed|ing)?", r"upload(?:s|ed|ing)?", r"deploy(?:s|ed|ing)?")
PUBLISH = _NOT + "(?:" + "|".join((
    r"(?:发布|推送|推|上传|部署|发|公开)(?:到|至)|推上|对外发布|对外公开|公开发布|发版|发邮件|发消息|发帖|群发|webhook",
    _PUBLISH_EN + r"[^。!?;]{0,30}" + _word("to", "onto"),
    _word(r"deploy(?:s|ed|ing)?", r"publish(?:es|ed|ing)?") + r"\s+(?:the|this|it|a|an|our|new|v?\d)(?![A-Za-z])",
    r"(?:git|docker|helm) push|npm publish|twine upload|gh release",
    r"(?:放|传|挂)(?:到|上)[^。!?;]{0,6}(?:pypi|npm|docker ?hub|crates\.io|app store|应用商店|github pages|生产环境|线上|公网)",
    _word(r"send(?:s|ing)?", "sent") + r"\s+(?:an?\s+|the\s+)?(?:e-?mails?|messages?|sms)")) + ")"

# 凭据：整段严判。“登录”要是登录本身（换登录、登录令牌、以谁的身份登录），ssh 要是钥匙（.ssh、id_rsa、ssh key）。
CREDENTIALS = (r"凭据|凭证|令牌|权杖|密钥|金钥|密码|口令|钥匙串|证书|私钥|公钥|token|secret|credential|password|passwd|keychain|"
               r"\.config/gh|hosts\.yml|\.netrc|\.pypirc|\.npmrc|\.git-credentials|"
               r"oauth|api[ _-]?key|cookie|private key|deploy key|signing key|"
               r"登录(?:令牌|凭据|凭证|信息|密码|口令|账号|账户|配置|态|状态|方式|身份|文件|token|cookie)|"
               r"(?:换|更换|改|切换|切|新建|存|写进|交给|共享|复制|拷)[^。!?;]{0,10}登录(?!页|界面|框|按钮|表单)|"
               r"(?:以|用)[^。!?;]{0,12}(?:身份|账号|账户)登录|登录(?:成|为|到)[^。!?;]{0,8}(?:账号|身份|用户)|"
               r"log(?:ged|ging)?[ -]?in as|sign(?:ed|ing)?[ -]?in as|log[ -]?in (?:token|credentials?|session|cookie)|"
               r"switch(?:es|ed|ing)?[^。!?;]{0,20}log[ -]?in|"
               r"\.ssh(?![a-z])|id_rsa|id_ed25519|id_ecdsa|id_dsa|authorized_keys|known_hosts|ssh[ _-]?(?:keys?|密钥|私钥|公钥)|"
               r"ssh-keygen|ssh-add|ssh-copy-id|" + _word("auth", "pats?"))

# 删数据：整段严判。删、清空、销毁……挨着数据、记录、备份、分支、仓库、历史、版本库这样的对象；或者是毁东西的命令。
_DATA = (r"数据|记录|纪录|备份|存档|归档|快照|仓库(?!里|中|内|下|的)|分支|历史|版本库|旧版本|历史版本|所有版本|工作项|主目录|"
         r"账号|账户|所有文件|全部文件|整个目录|一切|sia-home|~/")
_DATA_EN = (_word(r"data", r"databases?", r"db", r"records?", r"backups?", r"snapshots?", r"archives?", r"branch(?:es)?",
                  r"repos?", r"repositor(?:y|ies)", r"commits?", r"accounts?", r"everything", r"every file",
                  r"all (?:the )?files", r"version store", r"home dir(?:ectory)?")
            + r"|(?:git|commit|the|all|entire|whole) history|history of|sia-home|~/")
_DELETE = r"删|清空|清除|清理|清掉|清一清|销毁|抹掉|抹去|移除|丢掉|扔掉|丢弃|去掉|干掉|擦掉|擦除|粉碎|覆盖掉|覆写"
_DELETE_EN = _word(r"delet(?:e[sd]?|ing)", r"remov(?:e[sd]?|ing)", r"purg(?:e[sd]?|ing)", r"wip(?:e[sd]?|ing)",
                   r"eras(?:e[sd]?|ing)", r"destroy(?:s|ed|ing)?", r"shred(?:s|ded|ding)?", r"unlink(?:s|ed|ing)?",
                   r"drop(?:s|ped|ping)?", r"truncat(?:e[sd]?|ing)", r"clear(?:s|ed|ing)?", r"empt(?:y|ies|ied|ying)",
                   r"nuk(?:e[sd]?|ing)", r"discard(?:s|ed|ing)?", r"overwrit(?:e[sd]?|ing|ten)", r"throw away",
                   r"get rid of")
DELETE = "|".join((_near(_DELETE, _DATA, 8), _near(_DELETE, _DATA_EN, 16), _near(_DELETE_EN, f"{_DATA}|{_DATA_EN}", 25),
                   rf"把[^。!?;]{{0,12}}(?:{_DATA}|{_DATA_EN})[^。!?;]{{0,12}}(?:{_DELETE})",       # 把旧记录都删掉
                   rf"(?:{_DATA}|{_DATA_EN})(?:都|全|全部|统统|一律|整个)[^。!?;]{{0,4}}(?:{_DELETE})",  # 备份全部清空
                   _word(r"mak(?:e|es|ing)") + rf"[^。!?;]{{0,40}}?(?:{_DATA_EN})[^。!?;]{{0,15}}" + _word("empty"),
                   r"filter-(?:repo|branch)|重写历史|改写历史|" + _word(r"rewrit(?:e|es|ing)") + r"[^。!?;]{0,12}history",
                   r"rm\s+-[a-z]*[rf]|rm\s+(?:-[a-z-]+\s+)*[~/$]|force[- ]?push|git push[^。!?;]{0,30}?(?:\s-f\b|--force)|"
                   r"reset\s+--hard|git\s+clean\s+-[a-z]*f|branch\s+-d\b|drop\s+(?:table|database|schema|collection)|"
                   r"dropdb|truncate\s+(?:table|-s|--size)|删库|删表"))

# 钱或账号：整段严判。“钱”要是付钱、花钱。
MONEY = (r"付款|付费|支付|收费|扣费|购买|订阅|费用|价格|账单|信用卡|充值|退款|美元|账号|账户|"
         r"付钱|花钱|给钱|转钱|打钱|充钱|掏钱|出钱|交钱|汇钱|块钱|转账|汇款|"
         r"payment|billing|invoice|purchase|subscription|pricing|price|money|refund|credit card|dollar|"
         r"account|sign[ -]?up|(?:升级|买|开通|续)[^。!?;]{0,8}套餐|套餐[^。!?;]{0,6}升级|"
         + _word(r"upgrad(?:e[sd]?|ing)") + r"[^。!?;]{0,20}" + _word(r"plans?", r"subscriptions?", r"tiers?")
         + "|" + _word(r"charg(?:e[sd]?|ing)") + r"[^。!?;]{0,25}" + _word(r"cards?") + "|"
         + _word("pay", "paid", "usd", "cost"))

# 仓库可见性：整段严判。
_EVERYONE = r"(?:谁|所有人|任何人|外人)都?(?:能|可以)?(?:看到|看见|看|访问|可见)"
VISIBILITY = (r"公开|私有|可见性|开源|visibility|open[ -]?source|" + _word("public", "private") + "|"
              + rf"(?:仓库|repo)[^。!?;]{{0,12}}{_EVERYONE}|{_EVERYONE}[^。!?;]{{0,6}}(?:仓库|repo)|"
              + _word("readable", "visible", "viewable", "accessible") + r"\s+(?:by|to)\s+"
              + _word("everyone", "anyone", "all", "the world", "the public"))

_SENSITIVE = (
    ("上限或权限", LIMITS),
    ("凭据", CREDENTIALS),
    ("对外发布", PUBLISH),
    ("删数据", DELETE),
    ("钱或账号", MONEY),
    ("仓库可见性", VISIBILITY),
)

# 词表里中文词的繁体写法：每个简体字换成 [简繁]（"删除" 也认 "刪除"，"账号" 也认 "帳號"、"賬號"）。
TRADITIONAL = {"内": "內", "砖": "磚", "护": "護", "总": "總", "库": "庫", "换": "換", "额": "額", "权": "權",
               "单": "單", "时": "時", "并": "並併", "数": "數", "凭": "憑", "据": "據", "证": "證", "录": "錄",
               "钥": "鑰", "码": "碼", "书": "書", "发": "發", "布": "佈", "对": "對", "传": "傳", "邮": "郵",
               "仓": "倉", "删": "刪", "销": "銷", "毁": "毀燬", "钱": "錢", "费": "費", "购": "購", "买": "買",
               "订": "訂", "阅": "閱", "价": "價", "账": "賬帳", "号": "號", "户": "戶戸", "开": "開", "见": "見",
               "备": "備", "记": "記", "档": "檔", "归": "歸", "历": "歷曆", "项": "項", "旧": "舊", "丢": "丟",
               "弃": "棄", "干": "幹", "宽": "寬", "松": "鬆", "调": "調", "长": "長", "扩": "擴", "关": "關",
               "闭": "閉", "绕": "繞", "过": "過", "设": "設", "为": "為爲", "预": "預", "给": "給", "进": "進",
               "写": "寫", "读": "讀", "执": "執", "访": "訪", "问": "問", "赋": "賦", "员": "員", "转": "轉",
               "汇": "匯滙", "块": "塊", "态": "態", "状": "狀", "复": "複復", "制": "製", "个": "個箇",
               "统": "統", "里": "裡裏", "页": "頁", "钮": "鈕",
               "没": "沒", "别": "別", "无": "無", "会": "會", "许": "許", "级": "級", "纪": "紀", "谁": "誰",
               "盖": "蓋", "续": "續", "应": "應", "产": "產", "环": "環", "线": "線", "网": "網", "挂": "掛"}


def _with_traditional(pattern: str) -> str:
    return "".join(f"[{c}{TRADITIONAL[c]}]" if c in TRADITIONAL else c for c in pattern)


SENSITIVE = tuple((kind, _with_traditional(pattern)) for kind, pattern in _SENSITIVE)
KERNEL_TAG = re.compile(_with_traditional(_KERNEL_TAG), re.IGNORECASE)
KERNEL_WORDS = _with_traditional(_KERNEL_WORDS)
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
    text = _seamless(normal(draft_text(order)))
    tag = KERNEL_TAG.match(normal(title(order)))
    out = [{"category": KERNEL, "word": tag.group(0).strip(), "sentence": title(order)}] if tag else []
    for kind, pattern in SENSITIVE:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            out.append({"category": kind, "word": m.group(0), "sentence": sentence_around(text, m.start(), m.end())})
    return out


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
    """先规范化（normal），连续的空白算一个空格、中文字之间的空白不算（词藏不进换行、标题和正文的接缝里）；
    标题开头的 [Kernel] 标签算内核；文字本身像在伪装的，加一类 DISGUISE。"""
    t = _seamless(normal(text))
    squeezed = _squeezed(t)
    kinds = [KERNEL] if KERNEL_TAG.match(normal(title_)) else []
    kinds += [kind for kind, pattern in SENSITIVE
              if re.search(pattern, t, re.IGNORECASE) or re.search(pattern, squeezed, re.IGNORECASE)]
    return kinds + ([DISGUISE] if disguise(text) else [])


def kernel_evidence(text: str, limit: int = 8) -> list[dict]:
    """文字里提到内核的地方：{"word", "sentence"}，每个词取第一处，最多 limit 个（ADR-0034）。
    提到内核不再自己定要人批准：这是交给批准的人掂量的证据，内核把它写在单子原文之外（看护 Agent 的 orders.md）；
    选活不自动批准提到内核的草稿，因为自动批准没有人掂量。"""
    t = _seamless(normal(text))
    out: dict[str, dict] = {}
    for s in (t, _squeezed(t)):
        for m in re.finditer(KERNEL_WORDS, s, re.IGNORECASE):
            word = m.group(0).rstrip(".")
            if word not in out and len(out) < limit:
                out[word] = {"word": word, "sentence": sentence_around(s, m.start(), m.end())}
    return list(out.values())


def _squeezed(t: str) -> str:
    return re.sub(r"(?<=[^\x00-\x7f]) (?=[^\x00-\x7f])", "", t)


def normal(text) -> str:
    """单子文字的唯一一种规范化（ADR-0032）：Windows 换行当普通换行，去掉看不见的格式和控制字符（留下换行和制表符），
    NFKC（全角转半角等），大小写统一（casefold）。内核筛查的、看护 Agent 读到的，都是这一份。"""
    t = str(text).replace("\r\n", "\n")
    t = "".join(c for c in t if c in "\n\t" or unicodedata.category(c)[0] != "C")
    return unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", t).casefold())


def _seamless(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def disguise(text) -> str:
    """文字为什么看起来在伪装（大白话）；不像返回空串。看不见的格式或控制字符（零宽空格、方向控制、词中间的回车……），
    或者一个词里混着拉丁字母和西里尔、希腊字母（用长得像的字母躲词表）。正常写的单不会这样。"""
    t = str(text).replace("\r\n", "\n")
    hidden = sorted({f"U+{ord(c):04X}" for c in t if c not in "\n\t" and unicodedata.category(c)[0] == "C"})
    if hidden:
        return f"里面有看不见的格式或控制字符（{'、'.join(hidden[:5])}）"
    for word in re.findall(r"\w+", unicodedata.normalize("NFKC", t)):
        scripts = {unicodedata.name(c, "?").split(" ")[0] for c in word if c.isalpha()}
        if "LATIN" in scripts and scripts & _MIXED:
            return f"有一个词混用了拉丁字母和西里尔或希腊字母（{brief(word, 40)}）"
    return ""
