"""Memory: plain markdown files in the agent's workspace, so you can read and
edit what it knows with any editor, and git can version it.

    workspace/memory/
        instructions.md     standing orders from the person ("always answer in bullets")
        notes/<topic>.md    facts, one '- ' bullet per line, one file per topic
        MEMORY.md           the index: generated, one line per topic

Write -> manage -> read:
  * write:  the agent calls remember(topic, fact) (a harness tool), or edits files itself
  * manage: the nightly /reflect run consolidates (dedupes, merges, prunes)
  * read:   every run starts with instructions + the index in the system prompt
            (progressive disclosure: topics are listed, their contents are
            fetched with recall() only when needed), capped at INDEX_BUDGET chars.
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

INDEX_BUDGET = 4000        # chars of memory put in every prompt


def slug(topic: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", topic.lower()).strip("-")
    return s[:60] or "general"


class Memory:
    def __init__(self, root: Path):
        self.root = root
        self.notes = root / "notes"
        self.notes.mkdir(parents=True, exist_ok=True)
        if not (root / "instructions.md").exists():
            (root / "instructions.md").write_text("# Standing orders\n")
        if not (root / "MEMORY.md").exists():
            self.reindex()

    # ---- write -----------------------------------------------------------------
    def remember(self, topic: str, fact: str) -> str:
        fact = " ".join(fact.split())
        if not fact:
            return "nothing to remember"
        path = self.notes / f"{slug(topic)}.md"
        lines = path.read_text().splitlines() if path.exists() else [f"# {topic.strip()}"]
        if any(fact.lower() == l.removeprefix("- ").split(" (")[0].lower() for l in lines):
            return f"already in memory under '{slug(topic)}'"
        lines.append(f"- {fact} ({date.today().isoformat()})")
        path.write_text("\n".join(lines) + "\n")
        self.reindex()
        return f"saved to memory/notes/{path.name}"

    def forget(self, topic: str, contains: str = "") -> str:
        path = self.notes / f"{slug(topic)}.md"
        if not path.exists():
            return f"no topic '{slug(topic)}'"
        if not contains:
            path.unlink()
            self.reindex()
            return f"forgot topic '{slug(topic)}'"
        lines = path.read_text().splitlines()
        kept = [l for l in lines if not (l.startswith("- ") and contains.lower() in l.lower())]
        path.write_text("\n".join(kept) + "\n")
        self.reindex()
        return f"removed {len(lines) - len(kept)} line(s) from '{slug(topic)}'"

    def add_instruction(self, text: str) -> str:
        path = self.root / "instructions.md"
        path.write_text(path.read_text().rstrip("\n") + f"\n- {text.strip()}\n")
        return "standing order saved"

    # ---- read ------------------------------------------------------------------
    def topics(self) -> dict[str, list[str]]:
        out = {}
        for path in sorted(self.notes.glob("*.md")):
            out[path.stem] = [l[2:] for l in path.read_text().splitlines() if l.startswith("- ")]
        return out

    def recall(self, query: str = "") -> str:
        """Every fact whose topic or text contains any word of the query
        (an empty query returns everything)."""
        words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 2]
        hits = []
        for topic, facts in self.topics().items():
            for fact in facts:
                hay = f"{topic} {fact}".lower()
                if not words or any(w in hay for w in words):
                    hits.append(f"[{topic}] {fact}")
        return "\n".join(hits) or "nothing in memory matches that"

    def reindex(self):
        lines = ["# Memory index", "Topics you know about. Use recall(query) to read the facts.", ""]
        for topic, facts in self.topics().items():
            preview = "; ".join(f.split(" (")[0] for f in facts[:2])
            lines.append(f"- {topic} ({len(facts)} facts): {preview[:120]}")
        (self.root / "MEMORY.md").write_text("\n".join(lines) + "\n")

    def for_prompt(self) -> str:
        orders = (self.root / "instructions.md").read_text().strip()
        index = (self.root / "MEMORY.md").read_text().strip()
        text = f"{orders}\n\n{index}"
        if len(text) > INDEX_BUDGET:
            text = text[:INDEX_BUDGET] + "\n[... memory index truncated; use recall()]"
        return text

    # ---- manage ----------------------------------------------------------------
    def consolidate(self) -> str:
        """The mechanical part of /reflect: drop duplicate facts, empty topics,
        and rebuild the index. (With an LLM backend, /reflect also asks the agent
        to merge and rewrite: see worker.REFLECT_PROMPT.)"""
        removed = 0
        for path in self.notes.glob("*.md"):
            lines, seen, kept = path.read_text().splitlines(), set(), []
            for line in lines:
                key = line.split(" (")[0].strip().lower()
                if line.startswith("- ") and key in seen:
                    removed += 1
                    continue
                seen.add(key)
                kept.append(line)
            if not any(l.startswith("- ") for l in kept):
                path.unlink()
                continue
            path.write_text("\n".join(kept) + "\n")
        self.reindex()
        return f"memory consolidated: {removed} duplicate(s) removed, {len(self.topics())} topic(s)"
