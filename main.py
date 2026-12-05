#!/usr/bin/env python3
"""Reddit demand scout for getaceoffer.com cold-start outreach.

Flow: Reddit archive APIs (Arctic Shift primary, PullPush fallback, public RSS
last resort; no Reddit OAuth needed) -> recency + keyword prefilter -> LLM
intent scoring & reply drafting -> Feishu digest of high-intent posts.

Designed to run as a single GitHub Actions job. All configuration comes from
environment variables; a local .env file is read as a fallback for convenience.
"""

from __future__ import annotations

import json
import os
import random
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from html import unescape
from typing import Any
from urllib.parse import quote, urlencode

import feedparser
import requests
from openai import OpenAI

# --------------------------------------------------------------------------- #
# Configuration                                                               #
# --------------------------------------------------------------------------- #


def _load_env_file(path: str = ".env") -> None:
    """Minimal .env loader (no extra dependency). Real env vars take priority."""
    if not os.path.isfile(path):
        return
    with open(path, encoding="utf-8") as handle:
        for raw in handle:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip().strip('"').strip("'")
            if key and value and not os.getenv(key):
                os.environ[key] = value


_load_env_file()

SUBREDDITS = [
    "cscareerquestions",
    "ExperiencedDevs",
    "dataengineering",
    "interviews",
]

KEYWORDS = [
    "behavioral",
    "star method",
    "rambling",
    "filler",
    "failed interview",
    "mock interview",
    "interview prep",
    "non-native",
    "english",
    "job description",
    "recording",
    "feedback",
]

def _env_int(name: str, default: int) -> int:
    """Read an int env var, tolerating unset/empty/blank values.

    GitHub Actions injects an unset secret as an empty string, not as an
    absent variable, so os.getenv(name, default) alone is not enough.
    """
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        print(f"[warn] {name}={raw!r} is not an integer; using {default}", file=sys.stderr)
        return default


USER_AGENT = (
    os.getenv("USER_AGENT") or "Mozilla/5.0 (compatible; GetAceOfferScout/1.0)"
).strip()
LOOKBACK_HOURS = _env_int("LOOKBACK_HOURS", 12)
SCORE_THRESHOLD = _env_int("SCORE_THRESHOLD", 7)
MAX_CANDIDATES = _env_int("MAX_CANDIDATES", 30)
RSS_LIMIT = _env_int("RSS_LIMIT", 25)

LLM_BASE_URL = (
    os.getenv("LLM_BASE_URL") or "https://api.openai.com/v1"
).strip()
LLM_API_KEY = os.getenv("LLM_API_KEY", "").strip()
LLM_MODEL = (os.getenv("LLM_MODEL") or "gpt-4o-mini").strip()
FEISHU_WEBHOOK_URL = os.getenv("FEISHU_WEBHOOK_URL", "").strip()
# Only these subreddits may carry a one-line "Full disclosure: I built..." in
# the draft. Empty by default: several monitored subs ban promotion outright.
PROMO_ALLOWED_SUBS = {
    s.strip().lower()
    for s in (os.getenv("PROMO_ALLOWED_SUBS") or "").split(",")
    if s.strip()
}
# Optional one-click reply helper page; when set, Feishu cards link here with
# the draft and permalink so the human only has to paste and send.
REPLY_TOOL_URL = os.getenv("REPLY_TOOL_URL", "").strip().rstrip("/")

REQUEST_TIMEOUT = 25

SYSTEM_PROMPT = """You are a senior software engineer who has been on both sides of many behavioral interviews. You help peers prepare in the same plain, direct tone you would use in a Reddit comment — concrete, modest, never salesy.

You will be given a Reddit post. Return a STRICT JSON object with exactly these three keys and no extra text, no markdown fences:

{
  "score": <integer 1-10>,
  "summary_zh": "<exactly 2 Chinese sentences describing the poster's problem>",
  "draft_reply_en": "<English reply, or empty string when score < 7>"
}

SCORING — how strongly does the poster's pain match GetAceOffer?
GetAceOffer is AI interview prep for engineers:
- JD Question Prediction: paste a job description + resume, get a 0-100 match, the gaps, and the likely follow-up questions the interviewer will press on.
- Recording Review: upload a spoken answer recording, get a line-by-line diagnosis and a STAR rewrite (Structure / Substance / Communication / Role fit scored 0-10).
- 12 free credits on signup, no card required; one-time credit packs ($9.90 / $24.90), no monthly subscription.

Score 8-10: explicitly asks about behavioral/STAR answers, rambling, filler words, mock interviews, recording/feedback, non-native English in interviews, or JD-driven question prediction.
Score 5-7: adjacent pain (general interview anxiety, interview prep without specifics, failed interview debrief).
Score 1-4: off-topic (offer negotiation, salary, pure technical trivia, layoffs, visa, etc.).

DRAFT REPLY (only when score >= 7, otherwise empty string):
- Write 120-200 words of English.
- ~80% must be specific, actionable advice for THIS poster's actual problem: name the concrete steps, a reusable structure, or what to practice and how. Generic encouragement is worthless.
- Sound like an experienced engineer colleague, not a coach or a brand. No buzzwords, no exclamation marks, no "great question!".
- Do NOT mention any product, brand, website, URL, or self-disclosure. Several monitored subreddits (notably r/interviews) ban advertising or soliciting services outright, even free ones, and many ban AI-written text. The draft must be pure, usable advice. A human reviewer decides separately whether any disclosure is appropriate for that community.
- Do not fabricate personal anecdotes or specific numbers about the poster.
- If the post asks something you cannot help with, keep the advice honest and lower the score instead of forcing a pitch.

Return ONLY the JSON object."""

# --------------------------------------------------------------------------- #
# Data                                                                        #
# --------------------------------------------------------------------------- #


@dataclass
class Post:
    subreddit: str
    title: str
    link: str
    published: datetime
    body: str
    keywords: list[str] = field(default_factory=list)
    score: int = 0
    summary_zh: str = ""
    draft_reply_en: str = ""

    @property
    def preview(self) -> str:
        return f"r/{self.subreddit} · {self.title[:80]}"


# --------------------------------------------------------------------------- #
# Fetch & prefilter                                                           #
# --------------------------------------------------------------------------- #


def _strip_html(raw: str) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    return re.sub(r"\s+", " ", unescape(text)).strip()


def _published_dt(entry: Any) -> datetime | None:
    parts = getattr(entry, "published_parsed", None) or getattr(
        entry, "updated_parsed", None
    )
    if not parts:
        return None
    try:
        return datetime(*parts[:6], tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _post_from_api(sub: str, item: dict) -> Post | None:
    """Convert a Reddit submission JSON object into a Post."""
    created = item.get("created_utc")
    if created is None:
        return None
    try:
        published = datetime.fromtimestamp(float(created), tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return None
    title = item.get("title") or ""
    permalink = item.get("permalink") or ""
    if not title or not permalink:
        return None
    # Archived posts include removed/deleted ones that can no longer be
    # replied to. Skip them at the source so the Feishu feed stays actionable.
    removed_by = item.get("removed_by_category")
    raw_selftext = (item.get("selftext") or "").strip()
    if removed_by or raw_selftext in ("[removed]", "[deleted]"):
        return None
    link = f"https://www.reddit.com{permalink}" if permalink.startswith("/") else permalink
    body = _strip_html(raw_selftext)
    return Post(sub, title, link, published, body)


def _fetch_pullpush(sub: str) -> list[Post]:
    """Primary source: PullPush Reddit archive (works from datacenter IPs)."""
    url = "https://api.pullpush.io/reddit/search/submission/"
    response = requests.get(
        url,
        params={
            "subreddit": sub,
            "size": RSS_LIMIT,
            "sort": "desc",
            "sort_type": "created_utc",
        },
        headers={"User-Agent": USER_AGENT},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    items = (response.json() or {}).get("data") or []
    return [p for p in (_post_from_api(sub, item) for item in items) if p]


def _fetch_arcticshift(sub: str) -> list[Post]:
    """Primary source: Arctic Shift Reddit archive (near-real-time index)."""
    url = "https://arctic-shift.photon-reddit.com/api/posts/search"
    last_error: Exception | None = None
    for attempt in range(2):  # transient 422/5xx happens occasionally
        try:
            response = requests.get(
                url,
                params={"subreddit": sub, "limit": RSS_LIMIT, "sort": "desc"},
                headers={"User-Agent": USER_AGENT},
                timeout=REQUEST_TIMEOUT,
            )
            response.raise_for_status()
            items = (response.json() or {}).get("data") or []
            return [p for p in (_post_from_api(sub, item) for item in items) if p]
        except Exception as exc:
            last_error = exc
            if attempt == 0:
                time.sleep(2)
    raise last_error if last_error else RuntimeError("Arctic Shift failed")


def _fetch_rss(sub: str) -> list[Post]:
    """Last resort: Reddit's own public Atom feed (often blocked on CI IPs)."""
    response = requests.get(
        f"https://www.reddit.com/r/{sub}/new.rss",
        params={"limit": RSS_LIMIT},
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/atom+xml, application/xml, text/xml, */*",
        },
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    feed = feedparser.parse(response.text)
    posts: list[Post] = []
    for entry in feed.entries:
        published = _published_dt(entry)
        if published is None:
            continue
        title = getattr(entry, "title", "") or ""
        link = getattr(entry, "link", "") or ""
        if not title or not link:
            continue
        content = getattr(entry, "content", None)
        body = (
            _strip_html(content[0].get("value", ""))
            if content
            else _strip_html(getattr(entry, "summary", "") or "")
        )
        posts.append(Post(sub, title, link, published, body))
    return posts


def fetch_subreddit(sub: str) -> list[Post]:
    """Fetch one subreddit, trying sources in order until one succeeds.

    Arctic Shift goes first because its index is near-real-time; PullPush's
    index lags by weeks, so its posts get filtered out by the time window.
    """
    for name, fetcher in (
        ("ArcticShift", _fetch_arcticshift),
        ("PullPush", _fetch_pullpush),
        ("RSS", _fetch_rss),
    ):
        try:
            posts = fetcher(sub)
            if posts:
                if name != "ArcticShift":
                    print(f"[info] r/{sub}: using fallback source {name}")
                return posts
        except Exception as exc:
            print(f"[warn] r/{sub} via {name} failed: {exc}", file=sys.stderr)
    return []


def prefilter(posts: list[Post], now: datetime) -> list[Post]:
    """Keep only recent posts mentioning at least one intent keyword."""
    cutoff = now - timedelta(hours=LOOKBACK_HOURS)
    seen: set[str] = set()
    kept: list[Post] = []

    for post in posts:
        # +5min tolerance for clock skew / feeds reporting future timestamps.
        if not (cutoff <= post.published <= now + timedelta(minutes=5)):
            continue
        if post.link in seen:
            continue
        haystack = f"{post.title} {post.body}".lower()
        matched = [kw for kw in KEYWORDS if kw in haystack]
        if not matched:
            continue
        seen.add(post.link)
        post.keywords = matched
        kept.append(post)

    kept.sort(key=lambda p: p.published, reverse=True)
    return kept[:MAX_CANDIDATES]


# --------------------------------------------------------------------------- #
# LLM scoring & drafting                                                      #
# --------------------------------------------------------------------------- #


def _parse_json_object(text: str) -> dict | None:
    """Parse a JSON object, tolerating markdown fences or surrounding prose."""
    text = (text or "").strip()
    if not text:
        return None
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        pass
    fenced = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text, re.IGNORECASE)
    if fenced:
        try:
            obj = json.loads(fenced.group(1))
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            pass
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        try:
            obj = json.loads(text[start : end + 1])
            return obj if isinstance(obj, dict) else None
        except json.JSONDecodeError:
            pass
    return None


def _coerce_score(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        return max(1, min(10, int(value)))
    except (TypeError, ValueError):
        match = re.search(r"\d+", str(value))
        return max(1, min(10, int(match.group()))) if match else 0


def analyze_post(post: Post, client: OpenAI) -> dict | None:
    """Ask the LLM to score intent and draft a reply. Returns parsed fields."""
    user_prompt = (
        "Reddit post:\n"
        f"Subreddit: r/{post.subreddit}\n"
        f"Title: {post.title}\n"
        f"Body: {post.body[:3000]}\n"
        f"Matched keywords: {', '.join(post.keywords)}\n\n"
        + (
            "This community permits transparent self-disclosure: end the draft "
            "with at most one short sentence starting 'Full disclosure: I built' "
            "that names getaceoffer.com and the 12 free credits. Never claim it "
            "guarantees an offer.\n\n"
            if post.subreddit.lower() in PROMO_ALLOWED_SUBS
            else "This community does NOT permit promotion. The draft must not "
            "mention getaceoffer.com, any product, or any link.\n\n"
        )
        + "Return the strict JSON object now."
    )
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]
    kwargs = {
        "model": LLM_MODEL,
        "messages": messages,
        "temperature": 0.4,
        "max_tokens": 900,
    }
    # JSON mode is broadly supported, but some compatible endpoints/models
    # reject it — fall back to prompt-only JSON in that case.
    try:
        response = client.chat.completions.create(
            response_format={"type": "json_object"}, **kwargs
        )
    except Exception:
        response = client.chat.completions.create(**kwargs)

    content = response.choices[0].message.content or ""
    data = _parse_json_object(content)
    if data is None:
        return None

    score = _coerce_score(data.get("score"))
    if score < 1:
        return None
    summary_zh = str(data.get("summary_zh") or "").strip()
    draft = str(data.get("draft_reply_en") or "").strip() if score >= SCORE_THRESHOLD else ""
    if not summary_zh:
        return None
    return {"score": score, "summary_zh": summary_zh, "draft_reply_en": draft}


# --------------------------------------------------------------------------- #
# Feishu notification                                                         #
# --------------------------------------------------------------------------- #


def _text(value: str, style: str | None = None) -> dict:
    item: dict[str, Any] = {"tag": "text", "text": value}
    if style:
        item["style"] = style
    return item


def build_feishu_payload(hits: list[Post]) -> dict:
    """Build a Feishu 'post' (rich text) message, highest score first."""
    hits = sorted(hits, key=lambda p: p.score, reverse=True)
    today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    content: list[list[dict]] = [
        [
            _text(
                f"GetAceOffer · Reddit 高意向线索 {today} · 命中 {len(hits)} 条",
                "bold",
            )
        ],
        [_text("────────────────────")],
    ]
    for post in hits:
        content.append(
            [_text(f"[{post.score}/10] r/{post.subreddit} — {post.title}", "bold")]
        )
        content.append([{"tag": "a", "text": "原帖链接", "href": post.link}])
        content.append([_text(f"中文摘要：{post.summary_zh}")])
        if post.draft_reply_en:
            content.append([_text("英文回复草稿（可直接复制）：", "bold")])
            content.append([_text(post.draft_reply_en)])
            if REPLY_TOOL_URL:
                tool_url = (
                    f"{REPLY_TOOL_URL}/reply.html"
                    f"?d={quote(post.draft_reply_en, safe='')}"
                    f"&u={quote(post.link, safe='')}"
                    f"&s={quote(post.subreddit, safe='')}"
                )
                content.append(
                    [{"tag": "a", "text": "一键复制草稿并打开原帖 →", "href": tool_url}]
                )
        content.append([_text("────────────────────")])

    return {
        "msg_type": "post",
        "content": {
            "post": {
                "zh_cn": {
                    "title": f"Reddit 高意向线索 · {today}",
                    "content": content,
                }
            }
        },
    }


def push_feishu(payload: dict) -> None:
    response = requests.post(
        FEISHU_WEBHOOK_URL, json=payload, timeout=REQUEST_TIMEOUT
    )
    response.raise_for_status()
    try:
        result = response.json()
    except ValueError:
        return  # non-JSON 200 response; assume delivered
    code = result.get("code", result.get("StatusCode", 0))
    if code not in (0, "0", None):
        raise RuntimeError(f"Feishu rejected the message: {result}")


# --------------------------------------------------------------------------- #
# Orchestration                                                               #
# --------------------------------------------------------------------------- #


def main() -> int:
    now = datetime.now(timezone.utc)

    if not LLM_API_KEY:
        print("[fatal] LLM_API_KEY is not set", file=sys.stderr)
        return 1
    if not FEISHU_WEBHOOK_URL:
        print("[fatal] FEISHU_WEBHOOK_URL is not set", file=sys.stderr)
        return 1

    # 1. Fetch from all subreddits, with a delay between each.
    all_posts: list[Post] = []
    for index, sub in enumerate(SUBREDDITS):
        if index:
            time.sleep(2 + random.uniform(0, 1))
        try:
            posts = fetch_subreddit(sub)
            print(f"[info] r/{sub}: fetched {len(posts)} posts")
            all_posts.extend(posts)
        except Exception as exc:
            # One bad subreddit must not kill the whole run.
            print(f"[warn] r/{sub} fetch failed: {exc}", file=sys.stderr)

    # 2. Recency + keyword prefilter.
    candidates = prefilter(all_posts, now)
    print(f"[info] after time-window + keyword filter: {len(candidates)} candidates")
    if not candidates:
        print("[info] no candidates, exiting quietly")
        return 0

    # 3. LLM scoring & drafting.
    client = OpenAI(base_url=LLM_BASE_URL, api_key=LLM_API_KEY, timeout=REQUEST_TIMEOUT)
    hits: list[Post] = []
    for post in candidates:
        try:
            result = analyze_post(post, client)
        except Exception as exc:
            print(f"[warn] LLM failed for {post.preview}: {exc}", file=sys.stderr)
            continue
        if not result or result["score"] < SCORE_THRESHOLD:
            continue
        post.score = result["score"]
        post.summary_zh = result["summary_zh"]
        post.draft_reply_en = result["draft_reply_en"]
        hits.append(post)

    # 4. Silent exit when nothing scored high enough.
    if not hits:
        print("[info] no posts scored >= threshold, exiting quietly")
        return 0

    hits.sort(key=lambda p: p.score, reverse=True)
    print(f"[info] pushing {len(hits)} high-intent posts to Feishu")
    push_feishu(build_feishu_payload(hits))
    print("[info] done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
