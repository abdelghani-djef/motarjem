"""Translation of segments in batches, spread over several Groq models at once.

Each model works through a shared queue of batches. When one is rate limited it puts its batch back
for another model and waits; when an answer is unusable the batch is split in two and retried, so one
odd paragraph can't block the whole document. Identical texts (repeated headers, table labels) are
translated once.
"""

import asyncio
import json
import logging
import re
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from . import groq, langs
from .segments import Segment, tag_ids

log = logging.getLogger("motarjem.translate")

BATCH_TOKENS = 1100   # estimated source tokens per request
BATCH_SEGMENTS = 40
LONGEST_WAIT_S = 75   # longer than this, the model's daily budget is probably spent

SCHEMA = {
    "name": "translations",
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "required": ["translations"],
        "properties": {"translations": {"type": "array", "items": {"type": "string"}}},
    },
}


class TranslationFailed(Exception):
    pass


def estimate_tokens(text: str) -> int:
    arabic = len(re.findall(r"[؀-ۿ]", text))
    return int(arabic / 2.2 + (len(text) - arabic) / 3.6) + 4


def parse_glossary(text: str) -> list[tuple[str, str]]:
    """Lines like "devis = quotation" (also "->", "→", ":" or a tab between the two)."""
    pairs = []
    for line in (text or "").splitlines()[:60]:
        parts = re.split(r"\s*(?:=|->|→|\t|:)\s*", line.strip(), maxsplit=1)
        if len(parts) == 2 and parts[0] and parts[1]:
            pairs.append((parts[0][:80], parts[1][:80]))
    return pairs


def instructions(target: str, glossary: list[tuple[str, str]], count: int) -> str:
    name = langs.NAMES[target]
    rules = [
        f"You are a professional translator. Translate every segment into {name}.",
        f"- Write naturally, as a native {name} writer would, and keep the tone (formal, friendly, legal, technical).",
        "- The segments are consecutive parts of one document (titles, paragraphs, list items, table cells): "
        "use the neighbouring segments as context, e.g. to choose the right sense of a short table label.",
        f"- Segments may mix languages or be partly in {name} already: return them entirely in {name}.",
        "- Keep numbers, amounts, dates, codes, e-mail and web addresses, and product references exactly as written.",
        "- Some segments contain tags like <g1>…</g1>. Return every tag of the segment, each once and in the same "
        "order, around the words that match. If the word order changes, move words between tags; a tag may be empty.",
        "- Return only the translation: no notes, quotes or explanations.",
    ]
    if target == "ar":
        rules.append("- Use Modern Standard Arabic, and keep the digits as they are written in the source.")
    if glossary:
        rules.append("- Always use these translations for these terms:")
        rules += [f"  {source} → {translated}" for source, translated in glossary]
    rules.append(f'Answer with JSON: {{"translations": [...]}}, exactly {count} strings, one per segment, in order.')
    return "\n".join(rules)


@dataclass
class _Batch:
    texts: list[str]
    tries: int = 0
    avoid: set[str] = field(default_factory=set)


def _batches(texts: list[str]) -> list[_Batch]:
    batches: list[_Batch] = []
    current: list[str] = []
    size = 0
    for text in texts:
        tokens = estimate_tokens(text)
        if current and (size + tokens > BATCH_TOKENS or len(current) >= BATCH_SEGMENTS):
            batches.append(_Batch(current))
            current, size = [], 0
        current.append(text)
        size += tokens
    if current:
        batches.append(_Batch(current))
    return batches


async def _ask(model: groq.Model, batch: _Batch, target: str, glossary: list[tuple[str, str]]) -> list[str]:
    source_tokens = sum(estimate_tokens(t) for t in batch.texts)
    ratio = 2.0 if target == "ar" else 1.5
    max_tokens = min(8000, int(source_tokens * ratio) + 60 * len(batch.texts) + 700)
    answer = await groq.call(model, [
        {"role": "system", "content": instructions(target, glossary, len(batch.texts))},
        {"role": "user", "content": _as_json({"segments": batch.texts})},
    ], SCHEMA, max_tokens)
    out = answer.get("translations")
    if not isinstance(out, list) or len(out) != len(batch.texts) or not all(isinstance(t, str) for t in out):
        raise groq.BadReply(f"{model.id}: {len(out) if isinstance(out, list) else '?'} translations for {len(batch.texts)}")
    for source, translated in zip(batch.texts, out):
        if source.strip() and not translated.strip():
            raise groq.BadReply(f"{model.id}: empty translation")
    return [t.strip() if not tag_ids(s) else t for s, t in zip(batch.texts, out)]


def _as_json(value) -> str:
    return json.dumps(value, ensure_ascii=False)


async def translate(segments: list[Segment], target: str, glossary_text: str = "",
                    on_progress: Callable[[int, int], None] | None = None,
                    models: list[groq.Model] | None = None) -> list[str]:
    """Fills segment.target for every segment. Returns warnings for the user."""
    models = models or groq.TRANSLATORS
    glossary = parse_glossary(glossary_text)
    by_text: dict[str, list[Segment]] = {}
    for segment in segments:
        if segment.target is None and langs.has_letters(segment.source):
            by_text.setdefault(segment.source, []).append(segment)
    texts = list(by_text)
    total = len(texts)
    queue = deque(_batches(texts))
    done = 0
    in_flight = 0
    failed: list[str] = []
    fatal: list[Exception] = []

    def finish(batch: _Batch, results: list[str]) -> None:
        nonlocal done
        for text, translated in zip(batch.texts, results):
            for segment in by_text[text]:
                segment.target = translated
        done += len(batch.texts)
        if on_progress:
            on_progress(done, total)

    async def worker(model: groq.Model) -> None:
        nonlocal in_flight
        while (queue or in_flight) and not fatal:
            batch = next((b for b in queue if model.id not in b.avoid), None)
            if batch is None:
                if not queue and not in_flight:
                    return
                if queue and all(model.id in b.avoid for b in queue) and not in_flight:
                    return
                await asyncio.sleep(0.3)
                continue
            queue.remove(batch)
            in_flight += 1
            try:
                results = await _ask(model, batch, target, glossary)
            except groq.RateLimited as limited:
                queue.appendleft(batch)  # another model can take it meanwhile
                if limited.wait is None or limited.wait > LONGEST_WAIT_S:
                    log.warning("%s: out of budget, leaving", model.id)
                    return
                await asyncio.sleep(limited.wait + 0.3)
                continue
            except groq.BadReply as error:
                log.warning("%s", error)
                batch.tries += 1
                if len(batch.texts) > 1:
                    half = len(batch.texts) // 2
                    queue.appendleft(_Batch(batch.texts[half:]))
                    queue.appendleft(_Batch(batch.texts[:half]))
                elif batch.tries < 3:
                    batch.avoid.add(model.id)
                    queue.append(batch)
                else:
                    failed.extend(batch.texts)
                continue
            except groq.ModelDown as error:
                log.warning("%s", error)
                queue.appendleft(batch)
                return
            except groq.AIUnavailable as error:
                queue.appendleft(batch)
                fatal.append(error)
                return
            finally:
                in_flight -= 1
            finish(batch, results)

    await asyncio.gather(*(worker(m) for m in models))
    if fatal:
        raise TranslationFailed("The translation service refused the request. Please try again later.") from fatal[0]
    failed += [text for batch in queue for text in batch.texts]
    if failed and len(failed) == total:
        raise TranslationFailed("The free translation budget is used up for now. Please try again in a few minutes.")
    for text in failed:
        for segment in by_text[text]:
            segment.failed = True
    warnings = []
    if failed:
        warnings.append(f"{len(failed)} passage{'s' if len(failed) > 1 else ''} could not be translated and kept the "
                        "original text. They are marked in the review list: translate them by hand or try again later.")
    return warnings
