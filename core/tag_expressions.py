# -*- coding: utf-8 -*-
"""
Shared parsing of tag filter expressions.

The same tiny grammar is used by the HTML list views, the REST API and the
saved-view feature, so that a tag containing a comma (or any other special
character) keeps one stable, cancellable identity everywhere instead of being
silently split into several non-existent tags.

Grammar::

    expression := or_group (" OR " or_group)*
    or_group   := and_term ((" " | " AND ") and_term)*
    and_term   := ["-" | "NOT "](quoted | bare)
    quoted     := '"' ... '"' | "'" ... "'"
    bare       := run of characters up to the next separator

A parser error never raises: :func:`parse_tag_expression` returns a
:class:`TagExpression` whose ``errors`` carry the zero-based offset of the
offending character, which callers surface as a correctable 400 response.
"""
import re

from django.utils.translation import gettext as _


class TagExpressionError(Exception):
    """A syntax error located at ``position`` in the raw expression."""

    def __init__(self, message, position):
        super().__init__(message)
        self.message = message
        self.position = position


# OR is only a keyword when it stands alone between word boundaries, so a
# name such as `under_score` or `order` is never split. Whitespace around the
# keyword is consumed so `a OR b` and `aOR b`-adjacent forms behave, while
# quoted occurrences are protected by _split_top_level's quote handling.
_OR_RE = re.compile(r"\s*\bOR\b\s*", re.IGNORECASE)


def _split_top_level(text, separator_re):
    """
    Split ``text`` on ``separator_re`` but never inside quotes.

    Returns ``(parts, separators)`` where ``separators`` holds the absolute
    start/end offsets of every match, which is what error positions need. An
    empty part marks a dangling separator (leading, trailing or repeated OR).
    """
    parts, separators = [], []
    quote = None
    start = 0
    i = 0
    while i < len(text):
        char = text[i]
        if quote:
            if char == quote:
                quote = None
            i += 1
            continue
        if char in ("'", '"'):
            quote = char
            i += 1
            continue
        match = separator_re.match(text, i)
        if match:
            parts.append(text[start : match.start()])
            separators.append((match.start(), match.end()))
            start = match.end()
            i = match.end()
            continue
        i += 1
    parts.append(text[start:])
    return parts, separators


def _parse_term(raw_term, base_offset, negated=False):
    """
    Parse one AND term into ``(negated, name)``.

    ``base_offset`` is the absolute position of the first character of the
    term's *name*; a leading ``-`` negation is reported one position earlier.
    """
    text = raw_term
    offset = base_offset

    if text[:1] == "-":
        negated = True
        text = text[1:]
        offset = base_offset + 1

    stripped = text.lstrip()
    offset += len(text) - len(stripped)
    text = stripped

    if not text:
        raise TagExpressionError(
            _("A tag name is expected after this operator."), offset
        )

    if text[0] in ("'", '"'):
        quote = text[0]
        closing = text.find(quote, 1)
        if closing == -1:
            raise TagExpressionError(
                _("Missing closing quote for the tag name."), offset
            )
        name = text[1:closing]
        end = closing + 1
        # Anything but whitespace after the closing quote is ambiguous, e.g.
        # `"nap"extra` — point at the first offending character.
        if text[end:].strip():
            raise TagExpressionError(
                _("Unexpected characters after the closing quote."),
                offset + end + (len(text[end:]) - len(text[end:].lstrip())),
            )
        if not name:
            raise TagExpressionError(
                _("An empty tag name was given between quotes."), offset + 1
            )
        return negated, name

    name = text.strip()
    if not name:
        raise TagExpressionError(_("A tag name is expected."), offset)
    return negated, name


def _parse_and_group(raw_group, base_offset):
    """
    Parse an AND group into ``[(negated, name), ...]``.

    Single-pass tokenizer: quoted names are protected verbatim, every other
    run of non-whitespace characters is one term, so implicit AND keeps
    working without an explicit keyword. Every reported offset is absolute
    relative to the original expression.
    """
    terms = []
    pos = 0
    length = len(raw_group)
    while pos < length:
        while pos < length and raw_group[pos].isspace():
            pos += 1
        if pos >= length:
            break
        token_start = pos
        quote = None
        while pos < length:
            char = raw_group[pos]
            if quote:
                if char == quote:
                    quote = None
                pos += 1
                continue
            if char in ("'", '"'):
                quote = char
                pos += 1
                continue
            if char.isspace():
                break
            pos += 1
        token = raw_group[token_start:pos]
        # A bare, unquoted AND is only the explicit conjunction; whitespace
        # already supplies the implicit one. A quoted "AND" stays a tag name.
        if token.upper() == "AND" and token not in ('"AND"', "'AND'"):
            continue
        # A bare NOT binds to the following term, e.g. `NOT nap` or
        # `NOT "a, b"`. A dangling NOT (no term after it) is an error at the
        # position right after the keyword.
        if token.upper() == "NOT" and token not in ('"NOT"', "'NOT'"):
            while pos < length and raw_group[pos].isspace():
                pos += 1
            if pos >= length:
                raise TagExpressionError(
                    _("A tag name is expected after NOT."),
                    base_offset + token_start + len(token),
                )
            next_start = pos
            quote = None
            while pos < length:
                char = raw_group[pos]
                if quote:
                    if char == quote:
                        quote = None
                    pos += 1
                    continue
                if char in ("'", '"'):
                    quote = char
                    pos += 1
                    continue
                if char.isspace():
                    break
                pos += 1
            terms.append(
                _parse_term(
                    raw_group[next_start:pos],
                    base_offset + next_start,
                    negated=True,
                )
            )
            continue
        terms.append(_parse_term(token, base_offset + token_start))
    if not terms:
        raise TagExpressionError(_("A tag name is expected."), base_offset)
    return terms


def parse_tag_expression(expression):
    """
    Parse ``expression`` into a :class:`TagExpression`.

    Never raises for user input: syntax problems are reported through
    ``TagExpression.errors`` as ``{"message", "position"}`` dictionaries.
    """
    errors = []
    groups = []
    if expression is None:
        return TagExpression([], errors)

    text = expression.strip()
    if not text:
        return TagExpression([], errors)

    or_parts, or_spans = _split_top_level(text, _OR_RE)
    offset = 0
    # When the whole expression is operators (e.g. "OR"), every part is
    # empty; report each dangling keyword only once.
    reported_positions = set()
    for index, part in enumerate(or_parts):
        if not part.strip():
            # Dangling OR (leading, trailing or repeated), e.g. `tag OR`.
            # Point at the first character after the offending keyword, or
            # at offset 0 for a leading OR where no keyword precedes it.
            if index < len(or_spans):
                position = or_spans[index][1]
            else:
                position = or_spans[index - 1][1]
            position = min(position, len(text))
            if position not in reported_positions:
                reported_positions.add(position)
                errors.append(
                    {
                        "message": _("A tag name is expected after OR."),
                        "position": position,
                    }
                )
        else:
            try:
                groups.append(_parse_and_group(part, offset))
            except TagExpressionError as error:
                errors.append(
                    {"message": error.message, "position": error.position}
                )
        if index < len(or_spans):
            offset = or_spans[index][1]
        else:
            offset += len(part)

    return TagExpression(groups, errors, raw=expression)


class TagExpression:
    """Result of :func:`parse_tag_expression`."""

    def __init__(self, groups, errors, raw=""):
        # groups: [[(negated: bool, name: str), ...], ...] combined with OR.
        self.groups = groups
        self.errors = errors
        self.raw = raw

    @property
    def is_valid(self):
        return not self.errors

    @property
    def tag_names(self):
        """Every referenced tag name, negated names included (stable order)."""
        names = []
        for group in self.groups:
            for _negated, name in group:
                if name not in names:
                    names.append(name)
        return names

    def filter_queryset(self, queryset, tag_model, field_name="tags__name"):
        """
        Apply the expression to an entry queryset.

        Groups are OR-ed together; terms inside a group are AND-ed. Each term
        is an independent ``EXISTS`` subquery on the tag relation. Separate
        subqueries are required for AND: joining the relation once and asking
        one column to equal two different tags can never match. Negation uses
        ``NOT EXISTS`` and a group made only of negations still requires at
        least one tag, so untagged rows are not pulled in.

        ``field_name`` is the lookup path from the entry model to the tag
        name, e.g. ``tags__name``.
        """
        from django.db.models import Exists, OuterRef, Q

        relation = (
            field_name[: -len("__name")]
            if field_name.endswith("__name")
            else field_name
        )
        # The entry's own relation, correlated to the outer row by pk.
        related_entry = "{0}__pk".format(relation)
        model = queryset.model

        tags_by_name = {
            tag.name: tag
            for tag in tag_model.objects.filter(name__in=self.tag_names)
        }

        group_queries = []
        for group in self.groups:
            term_query = Q()
            has_positive = False
            for negated, name in group:
                tag = tags_by_name.get(name)
                if tag is None:
                    # A missing positive tag can never match; a negated
                    # reference to a missing tag excludes nothing.
                    if not negated:
                        has_positive = True
                        term_query &= Q(pk__in=[])
                    continue
                if not negated:
                    has_positive = True
                # Correlated EXISTS over the same entry model, restricted to
                # the outer row, so each term gets its own relation join.
                correlated = model._default_manager.filter(
                    pk=OuterRef("pk"), **{related_entry: tag.pk}
                )
                predicate = Exists(correlated)
                term_query &= ~predicate if negated else predicate
            if not has_positive:
                # A group made only of negations must still require *some*
                # tag, otherwise untagged rows satisfy every NOT EXISTS.
                term_query &= Q(**{"{0}__isnull".format(relation): False})
            group_queries.append(term_query)

        if not group_queries:
            return queryset
        combined = group_queries[0]
        for extra in group_queries[1:]:
            combined |= extra
        return queryset.filter(combined).distinct()

