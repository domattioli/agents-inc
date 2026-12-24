"""Deterministic checks. Never a model. Whitespace-normalized substring match inside the anchored paragraph."""
from __future__ import annotations
import hashlib, re
from dataclasses import dataclass, field

_ANCHOR = re.compile(r"^(?P<src>[^#]+)#p(?P<n>\d+)$")

@dataclass
class Report:
    checked: int
    matched: int
    failures: list[dict] = field(default_factory=list)
    source_hash: str = ""

def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()

def _quote_pattern(quote: str) -> str:
    """Pattern for a normalized quote that is not cut out of a longer word or number.

    \\b matches only at a word/non-word transition, so a quote that starts or ends with punctuation (for
    example "(p3)") would fail to anchor. (?<!\\w) and (?!\\w) require no adjacent word character and work
    for any first or last character of the quote. They do not see a hyphenated word, "can't" or a number
    such as 1,500, where the cut quote ("binding", "can", "500") says something else than the source.
    """
    before, after = r"(?<!\w)", r"(?!\w)"
    if re.match(r"\w", quote[0]):
        before += r"(?<!\w[-‐‑])"  # hyphen-minus, hyphen, non-breaking hyphen
    if re.match(r"(?:t|s|re|ve|ll|d|m)\b", quote):
        before += r"(?<!\w['’])"  # the end of can't, they're
    if quote[0].isdigit():
        before += r"(?<!\d[.,:/–])(?<![-−])(?<! \.)"  # 1,500  1.3  1/2  10–20  -5  .5
    if re.match(r"\w", quote[-1]):
        after += r"(?![-‐‑]\w)(?!['’]t\b)"
    if quote[-1].isdigit():
        after += r"(?![.,:/–]\d)"
    return before + re.escape(quote) + after

def paragraphs(text: str) -> list[str]:
    return [p for p in re.split(r"\n\s*\n", text) if p.strip()]

def verify(source_text: str, source_id: str, claims: list[dict]) -> Report:
    paras = paragraphs(source_text)
    rep = Report(checked=len(claims), matched=0,
                 source_hash=hashlib.sha256(source_text.encode()).hexdigest())
    for i, c in enumerate(claims):
        m = _ANCHOR.match(c.get("anchor", ""))
        if not m or m["src"] != source_id or not (1 <= int(m["n"]) <= len(paras)):
            rep.failures.append({"claim": i, "reason": "bad_anchor", "anchor": c.get("anchor")})
            continue
        quote_norm = _norm(c.get("quote", ""))
        if re.search(r"\w", quote_norm):  # punctuation alone is no evidence
            if re.search(_quote_pattern(quote_norm), _norm(paras[int(m["n"]) - 1])):
                rep.matched += 1
            else:
                rep.failures.append({"claim": i, "reason": "quote_not_in_anchor", "anchor": c["anchor"]})
        else:
            rep.failures.append({"claim": i, "reason": "quote_not_in_anchor", "anchor": c["anchor"]})
    return rep

def passed(report: Report) -> bool:
    return report.checked > 0 and report.checked == report.matched

def check_draft(draft: str, anchored: set[str]) -> dict:
    """Check draft citations against anchored paragraph set.

    Args:
        draft: Draft text with citations like (p3)
        anchored: Set of paragraph numbers that have anchored claims

    Returns:
        Dict with: sentences (int), cited (int), uncited_sentences (list), bad_citations (list)
    """
    # Split before each list item, then on .!? followed by space: an item often has no end punctuation, and would
    # hide behind the citation of the next one. A line ending in ":" stays with the item it leads in: any item for
    # plain text, only a deeper one for a list item.
    blocks: list[str] = []
    for block in re.split(r"\s*\n(?=[ \t]*[-*+•]\s)", draft.strip("\n")):
        items = re.findall(r"^([ \t]*)[-*+•]\s", blocks[-1], re.M) if blocks else []
        indent = len(block) - len(block.lstrip())
        if blocks and blocks[-1].rstrip().endswith(":") and (not items or indent > len(items[-1])):
            blocks[-1] += "\n" + block
        else:
            blocks.append(block)
    sentences = [s.strip() for b in blocks for s in re.split(r"(?<=[.!?])\s+", b) if s.strip()]

    uncited = []
    bad_cites = set()
    cited_count = 0

    for sent in sentences:
        # Find all citations (pN) in this sentence
        cites = re.findall(r"\(p(\d+)\)", sent)
        if not cites:
            uncited.append(sent)
        else:
            cited_count += 1
            # Track bad citations
            for cite_n in cites:
                if cite_n not in anchored:
                    bad_cites.add(cite_n)

    return {
        "sentences": len(sentences),
        "cited": cited_count,
        "uncited_sentences": uncited,
        "bad_citations": sorted(bad_cites)
    }
