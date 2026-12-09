"""
The words of the /admin page are simple Chinese (docs/00_requirements.md). The code and its logs stay in English, so the messages
that reach /admin are turned into Chinese here, at the edge: the routes of the admin page use `AdminRoute`, and errors of paths
under /api/admin go through `localize_error`. A message that is not in the list below is shown as it is, and the test of this
file fails when a route message of /admin is not covered.

Only the text of messages is changed. Names and numbers inside a message are kept.
"""

import json
import re

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException as StarletteHTTPException

# Keys whose text values are sentences for a person. Everything else in a response is data and is left alone.
TEXT_KEYS = {"detail", "reason", "error", "error_reason", "problems", "issues", "write_blocked", "failure_reason", "note", "schema_note", "message", "notes"}

EXACT = {
    # the admin token
    "This is not turned on.": "这个功能还没有打开。",
    "The admin token is wrong.": "口令不对。",
    "Please sign in.": "请先登录。",
    "This page is only for the geora team.": "这个页面只有团队可以用。",
    "This request does not come from our page.": "这个请求不是从我们的页面发出的。",
    # workspaces, tasks, drafts
    "We could not find this workspace.": "找不到这家公司。",
    "We could not find this task.": "找不到这个任务。",
    "We could not find this diagnosis.": "找不到这次诊断。",
    "We could not find this fact.": "找不到这条事实。",
    "We could not find this category.": "找不到这个行业。",
    "We could not find this customer.": "找不到这个客户。",
    "We could not find this round.": "找不到这一轮。",
    "This workspace has no brand voice yet.": "这家公司还没有存说话语气。",
    "Please choose a state from the list.": "请从列表里选一个状态。",
    "We cannot write this kind of task yet.": "这种任务现在还不能写稿。",
    "This task already has a draft or has ended.": "这个任务已经有稿子，或者已经结束了。",
    "This task has not failed, so there is nothing to try again.": "这个任务没有失败，所以没什么可重试的。",
    "This task cannot be tried again. Make a new task instead.": "这个任务不能重试。请重新生成任务。",
    "Please change at least one part of the draft.": "稿子至少要改一处。",
    "This draft can no longer be changed.": "这份稿子不能再改了。",
    "This draft can no longer be checked.": "这份稿子不能再核对了。",
    "The facts of this draft have not been checked since it was changed. Check them again first.": "稿子改过以后还没有重新核对事实。请先重新核对。",
    "The customer asked for changes. Answer the request before this draft is decided.": "客户要求修改，还没有处理。请先处理再批准或退回。",
    "Change the draft first. The customer asked for changes.": "客户要求修改，请先改稿，再重新核对。",
    "No WordPress site is connected.": "还没有连上 WordPress 网站。",
    "Only an approved draft can be published.": "只有批准过的稿子才能发布。",
    "Connect a WordPress site to this company first.": "请先给这家公司连上 WordPress 网站。",
    "This task already has the other decision.": "这个任务已经做过相反的决定了。",
    "This task is not waiting for a decision.": "这个任务现在不用做决定。",
    "Please say why you reject this draft.": "请说一下为什么退回这份稿子。",
    "Someone saved a newer copy of this draft. Please reload the page and look again.": "有人存了更新的一份稿子。请刷新页面再看。",
    "This task has no draft yet.": "这个任务还没有稿子。",
    "Fill in or remove every missing fact before approving.": "批准以前，请把缺的事实补上，或者把标记删掉。",
    "This draft still has claims with no fact behind them. Please confirm that you checked every one.": "稿子里还有没有事实支持的说法。请确认你每一条都看过了。",
    "Add at least 5 facts about the product before writing a draft.": "写稿以前，请先添加至少 5 条产品事实。",
    # facts
    "This workspace has used its monthly spending limit.": "这家公司这个月的花费已到上限。",
    "A service we need is not available right now.": "需要用的服务现在用不了。",
    "A service we need is not available right now. Please try again later.": "需要用的服务现在用不了。请稍后再试。",
    "The service is busy right now. Please try again in a minute.": "服务现在很忙。请过一分钟再试。",
    # WordPress
    "The post can be saved as a draft or published at once.": "文章可以存成草稿，或者马上发布。",
    "Please give the site address and the user name.": "请填写网站地址和用户名。",
    "Please give the application password.": "请填写应用密码。",
    "The site address must start with https.": "网站地址要以 https 开头。",
    "Please give the plain address of the site, like https://example.com.": "请只写网站的地址，比如 https://example.com。",
    "This site address is not allowed.": "这个网站地址不能用。",
    "The site did not accept the user name or the application password.": "网站不接受这个用户名或应用密码。",
    "We could not find the WordPress api at this address.": "在这个地址找不到 WordPress 的接口。",
    "The site sends visitors to another address. Use the final address of the site.": "这个网站会把访客转到别的地址。请用最终的地址。",
    "The site did not answer like WordPress. Check the address.": "这个网站的回答不像 WordPress。请检查地址。",
    "There is no approved draft to publish.": "没有可发布的、批准过的稿子。",
    "SECRETS_KEY is not set, so no secret can be stored or used.": "还没有设置存密码用的密钥，所以不能存也不能用密码。",
    "SECRETS_KEY is not a valid key.": "存密码用的密钥不对。",
    # question sets and competitors
    "The list of competitors has not been reviewed yet. Please review it first.": "竞品名单还没保存过。请先保存。",
    "Someone changed this draft. Please reload the page and look again.": "有人改过这份草稿。请刷新页面再看。",
    "This category has no draft.": "这个行业还没有草稿。",
    "This category already has a draft. Approve it or throw it away first.": "这个行业已经有一份草稿。请先批准它，或者不要它。",
    "The checks did not pass.": "检查没有通过。",
    "Please find the competitors first.": "请先找出竞品。",
    "Confirm the competitors of this customer first.": "请先保存这个客户的竞品名单。",
    "The limit of brand checks for today is reached. Please try again tomorrow.": "今天的品牌体检次数用完了。请明天再试。",
    "The brand check could not be finished after several tries. Please try again later.": "试了好几次，品牌体检还是没做完。请稍后再试。",
    "The engine gave an empty answer. Please try again later.": "AI 引擎给了空的回答。请稍后再试。",
    "This brand check already made as many calls as one check may make. Please try again later.": "这次品牌体检已经用满了一次体检可以用的调用次数。请稍后再试。",
    "Write the customer profile in the fact library first.": "先在事实库里写上客户画像。",
    "This kind of product has no category words yet. Write them on the question sets page first.": "这个行业还没有品类词。请先到问题集页面填上。",
    "Please write the question.": "请写下这道题。",
    "This question is too long.": "这道题太长了。",
    "There is no such question.": "没有这道题。",
    "Tier 2 needs 2 questions that ask how to do something.": "第二档需要 2 道“怎么做”的题。",
    "No usable question came out. Please try again.": "没有生成出能用的题。请再试一次。",
    "Please write at least one word.": "请至少写一个品类词。",
    "There are too many words.": "品类词太多了。",
    "One of the words is too long.": "有一个词太长了。",
    "This kind of product has no category words yet. Write them first.": "这个行业还没有品类词，请先填。",
    "Only the 15 questions about this customer can be changed. The first 15 come from the kind of product.": "只有为这个客户写的 15 道题可以改。前 15 道取自这个行业。",
    "The questions could not be made after several tries. Please try again later.": "试了好几次，还是没能生成题目。请稍后再试。",
    "No question passed the checks. Please try again.": "没有一道题通过检查。请再试一次。",
    # prospects
    "Some lines are not correct. Please check the list first.": "清单里有几行不对。请先检查清单。",
    "Please paste at least one website.": "请至少贴一个网址。",
    "Please paste at most 50 websites at a time.": "一次最多贴 50 个网址。",
    "The cost changed. Please look at it again before you start.": "费用变了。开始以前请再看一眼。",
    "The limit for these reports for today is reached. Please try again tomorrow.": "今天这类报告的花费已到上限。请明天再试。",
    "We could not find this report.": "找不到这份报告。",
    # tracking
    "There is no draft.": "还没有草稿。",
    "There is a draft already. Approve it or throw it away first.": "已经有一份草稿。请先批准它，或者不要它。",
    "The baseline is locked and cannot change.": "基线已经锁定，不能再改。",
    "Please make the list of competitors first.": "请先生成竞品名单。",
    "Only a round that failed can be tried again.": "只有没做成的一轮才能重试。",
    "Run the free check for this website first, so we know its kind of product.": "请先给这个网站做一次免费诊断，这样才知道它属于哪个行业。",
    "The kind of product of this website has no approved set of 15 questions in three groups yet.": "这个网站所在的行业，还没有批准过分成三档的 15 道题。",
    "Approve the tracking questions first.": "请先批准追踪的题目。",
    "The first round failed. Try it again.": "第一轮没做成。请再试一次。",
    "The first round used another AI tool. A baseline needs the same AI tool in both rounds.": "第一轮用的是另一个 AI 工具。基线要求两轮用同一个 AI 工具。",
    "The two rounds used different AI tools, so they cannot make a baseline.": "两轮用的 AI 工具不一样，所以不能做成基线。",
    "Start the weekly tracking first.": "请先开始每周追踪。",
    "The weekly tracking starts when the baseline is locked.": "基线锁定以后才能开始每周追踪。",
    "The first round has not finished yet.": "第一轮还没做完。",
    "Both rounds were started.": "两轮都已经开始了。",
    "The baseline is locked.": "基线已经锁定。",
    "Pick a day of the week.": "请选星期几。",
    "Pick an hour between 0 and 23.": "请选 0 点到 23 点之间的一个钟点。",
    "We do not know this time zone.": "不认识这个时区。",
    "This customer is at the monthly limit for calls, so this week was not run.": "这个客户这个月的调用已到上限，所以这周没做。",
    "The AI tool is not the one the baseline used, so this week was not run.": "现在的 AI 工具和基线用的不一样，所以这周没做。",
    "There is no baseline for these questions yet.": "这套题还没有基线。",
    "This round would make more calls than one round may make.": "这一轮要调用的次数超过了一轮的上限。",
    # workers
    "The round did not finish after several tries. Please try again later.": "这一轮试了好几次都没做完。请稍后再试。",
    "A service we need refused our request, so the round stopped. Please check the settings.": "需要用的服务拒绝了请求，所以这一轮停了。请检查设置。",
    "This customer has used the monthly limit for calls. The round stopped.": "这个客户这个月的调用已到上限。这一轮停了。",
    "The work did not finish after several tries. Please try again later.": "这项工作试了好几次都没做完。请稍后再试。",
    "A fix ticket cannot be edited. You can reject it.": "修复单不能手动改。可以退回。",
    "A fix ticket is not published as a post.": "修复单不能当作文章发布。",
    "We could not open your website. Please check the address and try again.": "打不开这家公司的网站。请检查网址再试。",
    "This company has no website address yet.": "这家公司还没有网址。",
    "This change is not approved.": "这项修改还没有批准。",
    "This task is not a fix ticket.": "这个任务不是修复单。",
    "This change is not marked as made yet.": "客户还没有说这项修改已经做好。",
    "We have checked this change several times. Please ask our team to look at it.": "这项修改已经核验了好几次。请团队自己去看。",
    "This tool has reached its limit for today. Please try again tomorrow.": "这个功能今天的次数用完了。请明天再试。",
    "A service we need refused our request, so the work stopped. Please check the settings.": "需要用的服务拒绝了请求，所以这项工作停了。请检查设置。",
    "The writer gave no draft": "写稿的模型没有给出稿子。",
    "The draft was cut off because it was too long": "稿子太长，被截断了。",
    "The writer gave no draft text": "写稿的模型没有给出正文。",
    "The writer did not answer in the agreed format": "写稿的模型没有按约定的格式回答。",
    "The writer gave no page text": "写稿的模型没有给出页面文字。",
    "The claim list is missing from the reply": "检查的回复里没有说法列表。",
    "There is no text to check": "没有可检查的文字。",
}

# Messages with a name or a number inside.
PATTERNS = [
    (re.compile(r"^(?P<n>.+) is not in the list\.$"), "“{n}”不在名单里。"),
    (re.compile(r"^(?P<n>.+) is in more than one group\.$"), "“{n}”出现在不止一个组里。"),
    (re.compile(r"^(?P<n>.+) is the main name of two groups\.$"), "“{n}”是两个组的主名。"),
    (re.compile(r"^(?P<w>\w+) is needed$"), "请填写 {w}。"),
    (re.compile(r"^Add at least (?P<n>\d+) facts about the product first\.$"), "请先添加至少 {n} 条产品事实。"),
    (re.compile(r"^The second round can start on (?P<m>\w+) (?P<d>\d+)\.$"), "第二轮可以从 {m}{d}日开始。"),
    (re.compile(r"^Tier (?P<t>\d) has (?P<a>\d+) questions and needs (?P<b>\d+)\.$"), "第 {t} 档有 {a} 道题，需要 {b} 道。"),
    (re.compile(r"^The set has the wrong number of questions\.$"), "题目的数量不对。"),
    (re.compile(r"^We need (?P<n>\d+) questions, one on each line\. You wrote (?P<m>\d+)\.$"), "需要 {n} 道题，一行一道。你写了 {m} 道。"),
    (re.compile(r"^Question (?P<i>\d+) repeats a question of the category\.$"), "第 {i} 题和行业里的一道题重复了。"),
    (re.compile(r"^Question (?P<i>\d+) (?:does not say what kind of product it asks about|points at the product with a vague phrase: .+)\.$"), "第 {i} 题没写清楚是什么产品，单独问 AI 时它看不懂。"),
    (re.compile(r"^Question (?P<i>\d+) (?P<rest>.+)\.$"), "第 {i} 题{rest}。"),
    (re.compile(r"^The text is longer than (?P<n>\d+) characters$"), "文字超过了 {n} 个字符。"),
    (re.compile(r"^Unknown draft writer: (?P<n>.+)$"), "不认识这个写稿模型：{n}。"),
    (re.compile(r"^There is no writing skill for the task type (?P<n>.+)$"), "这种任务还不能写稿：{n}。"),
    (re.compile(r"^The Anthropic writer is not built yet\. Set DRAFT_WRITER=vertex_gemini\.$"), "还没有接入 Anthropic 写稿模型。请把 DRAFT_WRITER 设成 vertex_gemini。"),
    (re.compile(r"^We could not reach the site \((?P<n>\w+)\)\. We will try again\.$"), "连不上这个网站（{n}）。我们会再试。"),
    (re.compile(r"^The site had a problem \(code (?P<n>\d+)\)\. We will try again\.$"), "网站出了问题，代码 {n}。我们会再试。"),
    (re.compile(r"^The site refused the post \(code (?P<n>\d+)\)\.$"), "网站拒绝了这篇文章，代码 {n}。"),
    (re.compile(r"^Not a web address: (?P<n>.+)$"), "这不是网址：{n}"),
    (re.compile(r"^The step (?P<s>\w+) did not work after (?P<n>\d+) tries\. Last problem: (?P<r>.+)$"), "“{s}”这一步试了 {n} 次都没成功。最后的问题：{r}"),
]

# What follows "Question N" in a problem, and what the checks of one question say. These come from the question checks.
ISSUE_PATTERNS = [
    (re.compile(r"^is empty$"), "是空的"),
    (re.compile(r"^repeats another question: (?P<q>.+)$"), "和另一道题重复了：{q}"),
    (re.compile(r"^contains the name of a company that uses the set: (?P<n>.+)$"), "里面有客户公司的名字：{n}"),
    (re.compile(r"^contains a website domain$"), "里面有网站域名"),
    (re.compile(r"^contains the product name (?P<n>.+)$"), "里面有产品名：{n}"),
    (re.compile(r"^is not a question about which product to choose$"), "问的不是该选哪个产品"),
    (re.compile(r"^names (?P<n>.+), which is not in the list of competitors$"), "里面有 {n}，它不在竞品名单里"),
    (re.compile(r"^the review failed it: (?P<r>.+)$"), "没通过复查：{r}"),
    (re.compile(r"^(?:does not say what kind of product it asks about|points at the product with a vague phrase: .+)$"), "这道题没写清楚是什么产品，单独问 AI 时它看不懂"),
    (re.compile(r"^contains a year$"), "里面写了年份"),
    (re.compile(r"^sets two products against each other instead of asking for an alternative$"), "把两个产品放在一起比，要改成找一个产品的替代品"),
    (re.compile(r"^does not ask for an alternative$"), "问的不是替代品"),
    (re.compile(r"^names (?P<n>.+), so it is not counted for that company$"), "里面点名了 {n}。这道题对这家公司不计数，对别的公司照常计数"),
    (re.compile(r"^names more than one competitor$"), "里面写了不止一个竞品"),
    (re.compile(r"^does not name a competitor of the list$"), "没有写名单里的竞品"),
    (re.compile(r"^uses a competitor that another question already uses: (?P<n>.+)$"), "用了别的题已经用过的竞品：{n}"),
]


MONTHS = {name: f"{number}月" for number, name in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"], start=1)}


def _from_patterns(text: str, patterns) -> str | None:
    for pattern, template in patterns:
        found = pattern.match(text)
        if found:
            groups = found.groupdict()
            if "m" in groups:
                groups["m"] = MONTHS.get(groups["m"], groups["m"])
            return template.format(**groups)
    return None


def zh(text: str) -> str:
    """The Chinese of one message, or the message itself when it is already Chinese or not known."""
    if not isinstance(text, str) or not text:
        return text
    if text in EXACT:
        return EXACT[text]
    if "; " in text:
        # Several problems of a draft, joined into one sentence by the checks.
        return "".join(zh(part if part.endswith(".") else part + ".") for part in text.split("; "))
    found = _from_patterns(text, PATTERNS)
    if found is not None:
        # "Question 3 contains a website domain." was matched by the general pattern: the rest may need its own words.
        again = re.match(r"^第 (\d+) 题(.+)。$", found)
        if again:
            rest = _from_patterns(again.group(2), ISSUE_PATTERNS)
            if rest is not None:
                return f"第 {again.group(1)} 题{rest}。"
        return found
    return _from_patterns(text, ISSUE_PATTERNS) or text


def localize(value, key: str | None = None):
    """Walk a response. Text under the keys in TEXT_KEYS is turned into Chinese. Lists of texts under those keys too."""
    if isinstance(value, dict):
        return {k: localize(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [localize(v, key) for v in value]
    if isinstance(value, str) and key in TEXT_KEYS:
        return zh(value)
    return value


class AdminRoute(APIRoute):
    """The route class of the admin routers: the text of every JSON answer is localized."""

    def get_route_handler(self):
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            response = await original(request)
            if response.headers.get("content-type", "").startswith("application/json"):
                body = localize(json.loads(response.body))
                headers = {k: v for k, v in response.headers.items() if k.lower() not in {"content-length", "content-type"}}
                return JSONResponse(body, status_code=response.status_code, headers=headers)
            return response

        return handler


def localize_error(request: Request, error: StarletteHTTPException) -> JSONResponse:
    """The handler of HTTP errors: under /api/admin the detail is Chinese."""
    detail = error.detail
    if request.url.path.startswith("/api/admin") and isinstance(detail, str):
        detail = zh(detail)
    return JSONResponse({"detail": detail}, status_code=error.status_code, headers=getattr(error, "headers", None))


__all__ = ["AdminRoute", "localize", "localize_error", "zh", "HTTPException"]
