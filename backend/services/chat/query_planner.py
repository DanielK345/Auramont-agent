"""Split a question that needs two passages into steps, so each step can be searched on its own.

Some questions cannot be answered from one search, because the second passage can only be
looked up once the first has said which project is meant: "dự án có tháp đồng hồ thì vay 70% ân
hạn đến khi nào" has no project name, so a search for the loan terms finds every project's loan
terms. Planned as two steps, step 1 finds the project that has the clock tower and step 2 searches
only that project (`rag_service.retrieve_hops`).

Only a question that names no project is planned: a named project is already a filtered search,
and a comparison is already split per project. The LLM call adds a round trip to the chat path, so
`needs_planning` keeps it off for questions that cannot be multi-step, and any failure means "one
step" — the question is then searched exactly as it would have been without this module.
"""

import logging
import threading
from collections import OrderedDict

from pydantic import BaseModel, Field

from backend.core import tracing
from backend.core.config import get_settings
from backend.core.llm_router import generate_json

logger = logging.getLogger(__name__)

MAX_STEPS = 3
# A question this short has one fact to look up.
_MIN_WORDS = 5
_CACHE_SIZE = 256


class PlanStep(BaseModel):
    query: str
    depends_on_previous: bool = False


class QueryPlan(BaseModel):
    steps: list[PlanStep] = Field(default_factory=list)


PLAN_SYSTEM = (
    "Bạn tách câu hỏi của khách về dự án bất động sản thành các bước tra cứu tài liệu.\n"
    "- Nếu câu hỏi chỉ cần một lần tra cứu, trả về đúng 1 bước và giữ nguyên câu hỏi.\n"
    "- Chỉ tách khi cần thông tin ở hai nơi khác nhau, nhất là khi bước sau chỉ tra được sau khi biết dự án "
    "nào được nói ở bước trước.\n"
    "- Bước phụ thuộc: đặt depends_on_previous=true và viết câu hỏi của bước đó KHÔNG nêu tên dự án, vì hệ "
    "thống sẽ gắn dự án tìm được ở bước trước.\n"
    "- Câu hỏi theo ngân sách, theo diện tích hoặc liệt kê các dự án thỏa một điều kiện là MỘT bước.\n"
    "- Mỗi bước là một câu tra cứu ngắn, tự đủ nghĩa. Tối đa 3 bước. Không bịa tên dự án.\n"
    "Ví dụ:\n"
    "Câu: 'Dự án nào có sân tennis, và căn 1 phòng ngủ ở đó giá bao nhiêu?' -> 2 bước: "
    "'Dự án nào có sân tennis' ; 'Căn 1 phòng ngủ giá bao nhiêu' (phụ thuộc).\n"
    "Câu: 'Khu nào có công viên ven sông thì chủ đầu tư là ai?' -> 2 bước: "
    "'Khu nào có công viên ven sông' ; 'Chủ đầu tư là ai' (phụ thuộc).\n"
    "Câu: 'Căn hộ 2 phòng ngủ dưới 5 tỷ có những dự án nào?' -> 1 bước, giữ nguyên.\n"
    "Câu: 'Phí bảo trì mỗi tháng là bao nhiêu?' -> 1 bước, giữ nguyên."
)

# Words that join two requests in one sentence. Without one the question is almost always a
# single lookup, so the LLM is not asked. A comma is deliberately not one: it is the decimal
# mark in "2,5 tỷ" and the pause in "Mình có khoảng 5 tỷ, mua được căn nào?", so a budget or
# price-range question would pass the gate and cost an LLM call to learn it is a single lookup.
_JOINERS = (" thì ", " và ", " rồi ", " sau đó", " đồng thời")

_cache: "OrderedDict[str, tuple[PlanStep, ...]]" = OrderedDict()
_cache_lock = threading.Lock()


def needs_planning(query: str) -> bool:
    """Whether `query` is worth an LLM call: long enough and joining two requests."""
    text = f" {query.strip().lower()} "
    if len(text.split()) < _MIN_WORDS:
        return False
    return any(joiner in text for joiner in _JOINERS)


def plan_query(query: str, *, force: bool = False) -> list[PlanStep]:
    """The steps to search for `query`; a single step means "search it as is".

    `force` skips the `needs_planning` gate (for measuring the planner on every question).
    Never raises: a missing provider, a quota error or an unparseable answer all return the
    question as one step.
    """
    single = [PlanStep(query=query)]
    settings = get_settings()
    if not query.strip() or not (force or needs_planning(query)):
        return single

    with _cache_lock:
        cached = _cache.get(query)
        if cached is not None:
            _cache.move_to_end(query)
            return [step.model_copy() for step in cached]

    try:
        plan = generate_json(
            query,
            QueryPlan,
            PLAN_SYSTEM,
            temperature=0.0,
            low_latency=True,
            timeout_seconds=settings.query_decomposition_timeout_seconds,
        )
    except Exception:
        logger.warning(
            "Query planning failed; searching the question as one step.",
            exc_info=True,
            extra={"event": "query_planner.failed"},
        )
        tracing.step("query_plan", ok=False)
        return single

    steps = [step for step in (plan.steps if plan else []) if step.query.strip()][:MAX_STEPS]
    if len(steps) < 2:
        steps = single

    with _cache_lock:
        _cache[query] = tuple(steps)
        while len(_cache) > _CACHE_SIZE:
            _cache.popitem(last=False)
    tracing.step("query_plan", ok=True, steps=len(steps), dependent=any(s.depends_on_previous for s in steps))
    return [step.model_copy() for step in steps]


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
