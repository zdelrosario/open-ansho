"""Human-readable descriptions of undo history steps.

A step's entries are the row changes it made, each with the description its
trigger recorded (see "Undo history" in `db.py`). This module reads those
the way a user thinks of the edit — "applied “Theme” to “frustrating” in
“doc.txt”" rather than "inserted segments row 12" — folding away the side
effects an action drags along with it: the codings a deleted code takes with
it, the offsets insert mode shifts, the segment a new region splits.

Plain Python on `db.HistoryStep`/`db.HistoryEntry` values: no SQL, and no Qt
at import — `pdf_extract` (for the region marker) is imported where it's
used, as `text_extract` does, since importing it loads QtPdf.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from openansho import db

SNIPPET_MAX_LENGTH = 40
# Past this many items a list of names becomes a count.
MAX_NAMES_LISTED = 3


@dataclass(frozen=True)
class Change:
    """One row change, as the edit made it (inverted for a redo-stack step)."""

    operation: str  # "insert" | "delete" | "update"
    table: str
    row_id: int
    row: dict
    column: str | None = None
    old: Any = None
    new: Any = None


def changes_for_step(step: db.HistoryStep, entries: list[db.HistoryEntry]) -> list[Change]:
    """The edit's own row changes, in the order it made them.

    A step on the redo stack was recorded while it was being undone, so its
    entries describe the undo: an insert there is a row the edit deleted.
    """
    invert = step.stack == db.HISTORY_REDO
    changes = []
    for entry in entries:
        if entry.detail is None or entry.operation is None:
            continue
        operation = entry.operation
        old, new = entry.detail.get("old"), entry.detail.get("new")
        if invert:
            operation = {"insert": "delete", "delete": "insert"}.get(operation, operation)
            old, new = new, old
        changes.append(
            Change(
                operation=operation,
                table=entry.table_name,
                row_id=entry.row_id,
                row=entry.detail.get("row") or {},
                column=entry.detail.get("column"),
                old=old,
                new=new,
            )
        )
    if invert:
        changes.reverse()
    return changes


def recorded_names(
    entry_lists: list[list[db.HistoryEntry]],
) -> tuple[dict[int, str], dict[int, str]]:
    """Every code and document name the history recorded, by id.

    For naming things that have since been deleted: a step that moved a code
    under a parent deleted later can't name the parent by itself.
    `entry_lists` runs oldest first, so a later name (after a rename) wins.
    """
    code_names: dict[int, str] = {}
    document_names: dict[int, str] = {}
    for entries in entry_lists:
        for entry in entries:
            detail = entry.detail or {}
            row = detail.get("row") or {}
            if entry.table_name == "codes" and row.get("name") is not None:
                code_names[entry.row_id] = row["name"]
            elif entry.table_name == "documents" and row.get("name") is not None:
                document_names[entry.row_id] = row["name"]
            elif entry.table_name == "segments":
                if row.get("code_name") is not None:
                    code_names.setdefault(row.get("code_id"), row["code_name"])
                if row.get("document_name") is not None:
                    document_names.setdefault(row.get("document_id"), row["document_name"])
    return code_names, document_names


def describe_step(
    step: db.HistoryStep,
    entries: list[db.HistoryEntry],
    code_names: dict[int, str] | None = None,
    document_names: dict[int, str] | None = None,
) -> str:
    """One sentence describing what `step` did.

    `code_names`/`document_names` are the project's current names, used for
    anything the step itself didn't record a name for.
    """
    if not any(entry.detail is not None for entry in entries):
        return "No details recorded"
    phrases = describe_changes(
        changes_for_step(step, entries), code_names or {}, document_names or {}
    )
    if not phrases:
        return "No visible change"
    sentence = "; ".join(phrases)
    return sentence[0].upper() + sentence[1:]


def describe_changes(
    changes: list[Change], code_names: dict[int, str], document_names: dict[int, str]
) -> list[str]:
    def of(table: str, operation: str) -> list[Change]:
        return [c for c in changes if c.table == table and c.operation == operation]

    docs_added = of("documents", "insert")
    docs_removed = of("documents", "delete")
    codes_added = of("codes", "insert")
    codes_removed = of("codes", "delete")
    code_updates = of("codes", "update")
    content_edits = [c for c in of("documents", "update") if c.column == "content"]
    regions_added = of("regions", "insert")
    regions_removed = of("regions", "delete")
    segments_added = of("segments", "insert")
    segments_removed = of("segments", "delete")
    recoded = [c for c in of("segments", "update") if c.column == "code_id"]

    # Today's names first; a code or document that no longer exists is only
    # named in the step that deleted it.
    code_name_by_id = dict(code_names)
    for change in [*codes_added, *codes_removed, *code_updates]:
        if change.row_id not in code_names and change.row.get("name") is not None:
            code_name_by_id[change.row_id] = change.row["name"]
    document_name_by_id = dict(document_names)
    for change in [*docs_added, *docs_removed]:
        document_name_by_id[change.row_id] = change.row.get("name") or "?"

    def code_name(code_id, recorded=None) -> str:
        return _quote(recorded or code_name_by_id.get(code_id) or "a deleted code")

    def document_name(document_id, recorded=None) -> str:
        return _quote(recorded or document_name_by_id.get(document_id) or "a deleted document")

    phrases: list[str] = []
    # Segment changes accounted for by a bigger change, by id.
    folded: set[int] = set()

    def fold_segments(candidates: list[Change], predicate) -> int:
        matched = [c for c in candidates if c.row_id not in folded and predicate(c)]
        folded.update(c.row_id for c in matched)
        return len(matched)

    # -- Documents ---------------------------------------------------------
    added_names = {c.row.get("name") for c in docs_added}
    reimported = [c for c in docs_removed if c.row.get("name") in added_names]
    for change in reimported:
        dropped = fold_segments(
            segments_removed, lambda s: s.row.get("document_id") == change.row_id
        )
        phrase = f"re-imported {_quote(change.row.get('name'))}"
        if dropped:
            phrase += f", dropping its {_count(dropped, 'coding')}"
        phrases.append(phrase)
    reimported_names = {c.row.get("name") for c in reimported}
    newly_added = [c for c in docs_added if c.row.get("name") not in reimported_names]
    if newly_added:
        phrases.append(
            "imported " + _listing([_quote(c.row.get("name")) for c in newly_added], "document")
        )
    for change in docs_removed:
        if change in reimported:
            continue
        dropped = fold_segments(
            segments_removed, lambda s: s.row.get("document_id") == change.row_id
        )
        phrase = f"deleted document {_quote(change.row.get('name'))}"
        if dropped:
            phrase += f" and its {_count(dropped, 'coding')}"
        phrases.append(phrase)
    removed_document_ids = {c.row_id for c in docs_removed}

    # -- Codes -------------------------------------------------------------
    merged_away = set()
    for change in codes_removed:
        targets = {r.new for r in recoded if r.old == change.row_id}
        if len(targets) == 1:
            (target,) = targets
            merged_away.add(change.row_id)
            folded.update(r.row_id for r in recoded if r.old == change.row_id)
            fold_segments(segments_removed, lambda s: s.row.get("code_id") == change.row_id)
            phrases.append(
                f"merged {code_name(change.row_id)} into {code_name(target)}"
            )

    if len(codes_added) == 1 and codes_added[0].row.get("parent_id") is not None:
        change = codes_added[0]
        phrases.append(
            f"added code {code_name(change.row_id, change.row.get('name'))} "
            f"under {code_name(change.row['parent_id'])}"
        )
    elif codes_added:
        phrases.append(
            "added "
            + _listing(
                [code_name(c.row_id, c.row.get("name")) for c in codes_added],
                "code",
                prefix_one="code ",
                prefix_many="codes ",
            )
        )

    removed_code_ids = {c.row_id for c in codes_removed}
    for change in codes_removed:
        if change.row_id in merged_away:
            continue
        dropped = fold_segments(
            segments_removed, lambda s: s.row.get("code_id") == change.row_id
        )
        phrase = f"deleted code {code_name(change.row_id, change.row.get('name'))}"
        if dropped:
            phrase += f" and its {_count(dropped, 'coding')}"
        phrases.append(phrase)

    updates_by_code: dict[int, dict[str, Change]] = {}
    for change in code_updates:
        if change.row_id in removed_code_ids:
            continue  # re-parented out of the way just before being deleted
        updates_by_code.setdefault(change.row_id, {})[change.column] = change
    for code_id, columns in updates_by_code.items():
        rename = columns.get("name")
        name = _quote(rename.new) if rename else code_name(code_id)
        if rename:
            phrases.append(f"renamed {_quote(rename.old)} to {_quote(rename.new)}")
        if "parent_id" in columns:
            parent = columns["parent_id"].new
            if parent is None:
                phrases.append(f"moved {name} to the top level")
            else:
                phrases.append(f"moved {name} under {code_name(parent)}")
        if "description" in columns:
            phrases.append(f"edited the description of {name}")
        # A child's color follows its root, so only a root's own change of
        # base color is the user's doing; the rest is the cascade.
        if (
            "color_class" in columns
            and "parent_id" not in columns
            and columns["color_class"].row.get("parent_id") is None
        ):
            phrases.append(f"changed the color of {name}")

    # -- Regions -----------------------------------------------------------
    touched_regions = bool(regions_added or regions_removed)
    if touched_regions:
        # A new region's marker splits any coded span it lands in; that and
        # the offsets it shifts are mechanics, not edits. Taking a region's
        # marker out of the text removes only the codings on the marker, so
        # every coding a region step removes was the region's. (Their text
        # can't say so: it was read after the marker had already gone.)
        marker_codings = fold_segments(segments_removed, lambda s: True)
        folded.update(c.row_id for c in segments_added)
        folded.update(c.row_id for c in segments_removed)
    else:
        marker_codings = 0
    for added, verb in ((regions_added, "drew"), (regions_removed, "deleted")):
        live = [c for c in added if c.row.get("document_id") not in removed_document_ids]
        if not live:
            continue
        if len(live) == 1:
            change = live[0]
            phrase = (
                f"{verb} a region on page {int(change.row.get('page', 0)) + 1} of "
                f"{document_name(change.row.get('document_id'), change.row.get('document_name'))}"
            )
        else:
            phrase = f"{verb} {len(live)} regions"
        if verb == "deleted" and marker_codings:
            phrase += f" and its {_count(marker_codings, 'coding')}"
        phrases.append(phrase)

    # -- Text edits --------------------------------------------------------
    for change in content_edits:
        if touched_regions or change.row_id in removed_document_ids:
            continue
        name = document_name(change.row_id, change.row.get("name"))
        delta = (change.new or 0) - (change.old or 0)
        if delta > 0:
            phrase = f"typed {_count(delta, 'character')} into {name}"
        elif delta < 0:
            phrase = f"deleted {_count(-delta, 'character')} from {name}"
        else:
            phrase = f"edited the text of {name}"
        lost = fold_segments(segments_removed, lambda s: True)
        if lost:
            phrase += f", removing {_count(lost, 'coding')}"
        phrases.append(phrase)

    # -- Codings -----------------------------------------------------------
    for remaining, verb, preposition in (
        ([c for c in segments_added if c.row_id not in folded], "applied", "to"),
        ([c for c in segments_removed if c.row_id not in folded], "removed", "from"),
    ):
        if not remaining:
            continue
        by_code: dict[int, list[Change]] = {}
        for change in remaining:
            by_code.setdefault(change.row.get("code_id"), []).append(change)
        if len(by_code) > MAX_NAMES_LISTED:
            noun = "coding"
            phrases.append(
                f"{'added' if verb == 'applied' else 'removed'} {_count(len(remaining), noun)}"
            )
            continue
        for code_id, group in by_code.items():
            name = code_name(code_id, group[0].row.get("code_name"))
            if len(group) == 1:
                change = group[0]
                where = document_name(
                    change.row.get("document_id"), change.row.get("document_name")
                )
                phrases.append(
                    f"{verb} {name} {preposition} {_snippet(change.row.get('text'))} in {where}"
                )
            else:
                phrases.append(f"{verb} {name} {preposition} {len(group)} passages")

    return phrases


def _quote(name) -> str:
    return f"“{name}”"


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _listing(names: list[str], noun: str, prefix_one: str = "", prefix_many: str = "") -> str:
    if len(names) > MAX_NAMES_LISTED:
        return _count(len(names), noun)
    if len(names) == 1:
        return prefix_one + names[0]
    return prefix_many + ", ".join(names[:-1]) + " and " + names[-1]


def _snippet(text: str | None) -> str:
    from openansho.pdf_extract import REGION_MARKER

    if not text:
        return "some text"
    if text == REGION_MARKER:
        return "a region"
    flat = " ".join(text.replace(REGION_MARKER, " ").split())
    if len(flat) > SNIPPET_MAX_LENGTH:
        flat = flat[:SNIPPET_MAX_LENGTH].rstrip() + "…"
    return _quote(flat)
