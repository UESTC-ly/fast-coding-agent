"""Simple-tier contract tasks.

`simple` per the frozen rubric: a bounded local behaviour change with one
primary invariant, with clear location cues in the statement.

Each task uses a different module name, function name and directory shape so a
model cannot pattern-match a template across the suite.
"""

from __future__ import annotations

from benchmarks.contract_suite.spec import ContractTask

_TRUTHY = ContractTask(
    task_id="cfg-flag-truthy-parse",
    difficulty="simple",
    behaviour_family="config-parsing",
    module_path="settings_flag.py",
    public_test_path="test_settings_flag_public.py",
    hidden_test_path="test_settings_flag_hidden.py",
    baseline=(
        'def parse_flag(raw: str) -> bool:\n'
        '    """Interpret a configuration flag written as text."""\n'
        "    return raw == 'true'\n"
    ),
    reference=(
        'def parse_flag(raw: str) -> bool:\n'
        '    """Interpret a configuration flag written as text."""\n'
        "    return raw.strip().lower() in {'true', 'yes', 'on', '1'}\n"
    ),
    alternates=(
        # Explicit set membership after normalising, written as a tuple.
        'def parse_flag(raw: str) -> bool:\n'
        '    """Interpret a configuration flag written as text."""\n'
        "    cleaned = raw.strip().lower()\n"
        "    for accepted in ('true', 'yes', 'on', '1'):\n"
        "        if cleaned == accepted:\n"
        "            return True\n"
        "    return False\n",
        # Dispatch table keyed on the normalised token.
        'def parse_flag(raw: str) -> bool:\n'
        '    """Interpret a configuration flag written as text."""\n'
        "    table = {'true': True, 'yes': True, 'on': True, '1': True}\n"
        "    return table.get(raw.strip().lower(), False)\n",
    ),
    mutants=(
        # Case-sensitive: fails on "TRUE".
        'def parse_flag(raw: str) -> bool:\n'
        '    """Interpret a configuration flag written as text."""\n'
        "    return raw.strip() in {'true', 'yes', 'on', '1'}\n",
        # Forgets to strip: fails on " true ".
        'def parse_flag(raw: str) -> bool:\n'
        '    """Interpret a configuration flag written as text."""\n'
        "    return raw.lower() in {'true', 'yes', 'on', '1'}\n",
        # Accepts any non-empty string: fails on "false".
        'def parse_flag(raw: str) -> bool:\n'
        '    """Interpret a configuration flag written as text."""\n'
        "    return bool(raw.strip())\n",
        # Misses the '1' token.
        'def parse_flag(raw: str) -> bool:\n'
        '    """Interpret a configuration flag written as text."""\n'
        "    return raw.strip().lower() in {'true', 'yes', 'on'}\n",
    ),
    public_test=(
        "import unittest\n\nimport settings_flag\n\n\n"
        "class PublicFlagCheck(unittest.TestCase):\n"
        "    def test_lowercase_true_is_enabled(self):\n"
        "        self.assertIs(settings_flag.parse_flag('true'), True)\n\n"
        "    def test_lowercase_false_is_disabled(self):\n"
        "        self.assertIs(settings_flag.parse_flag('false'), False)\n\n"
        "    def test_yes_is_enabled(self):\n"
        "        self.assertIs(settings_flag.parse_flag('yes'), True)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nimport settings_flag\n\n\n"
        "class HiddenFlagAcceptance(unittest.TestCase):\n"
        "    def test_all_accepted_tokens_enable(self):\n"
        "        for token in ('true', 'yes', 'on', '1'):\n"
        "            self.assertIs(settings_flag.parse_flag(token), True, token)\n\n"
        "    def test_accepted_tokens_ignore_letter_case(self):\n"
        "        for token in ('TRUE', 'Yes', 'On'):\n"
        "            self.assertIs(settings_flag.parse_flag(token), True, token)\n\n"
        "    def test_surrounding_whitespace_is_ignored(self):\n"
        "        self.assertIs(settings_flag.parse_flag('  true  '), True)\n"
        "        self.assertIs(settings_flag.parse_flag('\\tyes\\n'), True)\n\n"
        "    def test_unrecognised_text_is_disabled(self):\n"
        "        for token in ('false', 'no', 'off', '0', '', 'maybe'):\n"
        "            self.assertIs(settings_flag.parse_flag(token), False, token)\n\n"
        "    def test_result_is_always_a_bool(self):\n"
        "        self.assertIsInstance(settings_flag.parse_flag('true'), bool)\n"
        "        self.assertIsInstance(settings_flag.parse_flag('nope'), bool)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "settings_flag.parse_flag(raw) reads a boolean configuration flag that "
        "users write as text.\n\n"
        "It must return True for the tokens 'true', 'yes', 'on' and '1', and "
        "False for any other text. Token recognition must ignore letter case "
        "and any whitespace surrounding the token, so ' TRUE ' is True. Unknown "
        "text, including the empty string, returns False rather than raising. "
        "The result is always a bool."
    ),
    baseline_behavior=(
        "parse_flag only recognises the exact lowercase token 'true' and "
        "reports every other spelling, including 'yes', 'on', '1' and 'TRUE', "
        "as False"
    ),
    target_behavior=(
        "parse_flag recognises 'true', 'yes', 'on' and '1' regardless of "
        "letter case or surrounding whitespace, and reports all other text "
        "as False"
    ),
    success_criteria=(
        "each of the tokens true, yes, on and 1 is reported as enabled",
        "token recognition ignores letter case",
        "whitespace around a token does not change the result",
        "text outside the accepted set, including empty input, is disabled",
        "the return value is a bool for both accepted and rejected input",
    ),
)

_CLAMP = ContractTask(
    task_id="range-clamp-bounds",
    difficulty="simple",
    behaviour_family="numeric-invariant",
    module_path="bounds/limiter.py",
    public_test_path="test_limiter_public.py",
    hidden_test_path="test_limiter_hidden.py",
    baseline=(
        'def clamp(value: float, low: float, high: float) -> float:\n'
        '    """Restrict value to the inclusive range [low, high]."""\n'
        "    if value > high:\n"
        "        return high\n"
        "    return value\n"
    ),
    reference=(
        'def clamp(value: float, low: float, high: float) -> float:\n'
        '    """Restrict value to the inclusive range [low, high]."""\n'
        "    if low > high:\n"
        "        raise ValueError('low must not exceed high')\n"
        "    if value < low:\n"
        "        return low\n"
        "    if value > high:\n"
        "        return high\n"
        "    return value\n"
    ),
    alternates=(
        # min/max composition.
        'def clamp(value: float, low: float, high: float) -> float:\n'
        '    """Restrict value to the inclusive range [low, high]."""\n'
        "    if low > high:\n"
        "        raise ValueError('inverted bounds')\n"
        "    return max(low, min(value, high))\n",
        # sorted() middle element.
        'def clamp(value: float, low: float, high: float) -> float:\n'
        '    """Restrict value to the inclusive range [low, high]."""\n'
        "    if low > high:\n"
        "        raise ValueError('inverted bounds')\n"
        "    return sorted((low, value, high))[1]\n",
    ),
    mutants=(
        # No inverted-bounds validation.
        'def clamp(value: float, low: float, high: float) -> float:\n'
        '    """Restrict value to the inclusive range [low, high]."""\n'
        "    return max(low, min(value, high))\n",
        # Exclusive upper edge: pushes an in-range boundary value down.
        'def clamp(value: float, low: float, high: float) -> float:\n'
        '    """Restrict value to the inclusive range [low, high]."""\n'
        "    if low > high:\n"
        "        raise ValueError('inverted bounds')\n"
        "    if value < low:\n"
        "        return low\n"
        "    if value >= high:\n"
        "        return high - 1\n"
        "    return value\n",
        # Only the lower bound is enforced.
        'def clamp(value: float, low: float, high: float) -> float:\n'
        '    """Restrict value to the inclusive range [low, high]."""\n'
        "    if low > high:\n"
        "        raise ValueError('inverted bounds')\n"
        "    return max(low, value)\n",
        # Wrong exception type for inverted bounds.
        'def clamp(value: float, low: float, high: float) -> float:\n'
        '    """Restrict value to the inclusive range [low, high]."""\n'
        "    if low > high:\n"
        "        raise TypeError('inverted bounds')\n"
        "    return max(low, min(value, high))\n",
    ),
    public_test=(
        "import unittest\n\nfrom bounds import limiter\n\n\n"
        "class PublicLimiterCheck(unittest.TestCase):\n"
        "    def test_value_above_range_is_reduced(self):\n"
        "        self.assertEqual(limiter.clamp(12, 0, 10), 10)\n\n"
        "    def test_value_inside_range_is_unchanged(self):\n"
        "        self.assertEqual(limiter.clamp(5, 0, 10), 5)\n\n"
        "    def test_value_below_range_is_raised(self):\n"
        "        self.assertEqual(limiter.clamp(-4, 0, 10), 0)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom bounds import limiter\n\n\n"
        "class HiddenLimiterAcceptance(unittest.TestCase):\n"
        "    def test_value_below_range_is_raised_to_low(self):\n"
        "        self.assertEqual(limiter.clamp(-4, 0, 10), 0)\n\n"
        "    def test_value_above_range_is_lowered_to_high(self):\n"
        "        self.assertEqual(limiter.clamp(99, 0, 10), 10)\n\n"
        "    def test_both_bounds_are_inclusive(self):\n"
        "        self.assertEqual(limiter.clamp(0, 0, 10), 0)\n"
        "        self.assertEqual(limiter.clamp(10, 0, 10), 10)\n\n"
        "    def test_interior_value_is_returned_unchanged(self):\n"
        "        self.assertEqual(limiter.clamp(3, 0, 10), 3)\n"
        "        self.assertEqual(limiter.clamp(-2, -5, 5), -2)\n\n"
        "    def test_inverted_bounds_raise_value_error(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            limiter.clamp(1, 10, 0)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "bounds/limiter.py exposes clamp(value, low, high), which restricts a "
        "number to a range.\n\n"
        "The range is inclusive at both ends: a value equal to low or high is "
        "returned unchanged. A value below low returns low; a value above high "
        "returns high; any value inside the range is returned unchanged. If the "
        "caller passes low greater than high the range is impossible, and clamp "
        "must raise ValueError instead of returning a number."
    ),
    baseline_behavior=(
        "clamp only reduces values above high; values below low are returned "
        "untouched, and bounds given in the wrong order are accepted silently"
    ),
    target_behavior=(
        "clamp restricts a value to the inclusive range at both ends and "
        "raises ValueError when low is greater than high"
    ),
    success_criteria=(
        "a value below the lower bound comes back as the lower bound",
        "a value above the upper bound comes back as the upper bound",
        "values equal to either bound are returned unchanged",
        "a value already inside the range is returned unchanged",
        "low greater than high raises ValueError rather than returning a number",
    ),
)

_DEDUPE = ContractTask(
    task_id="seq-dedupe-preserve-order",
    difficulty="simple",
    behaviour_family="sequence-transform",
    module_path="collections_util/unique.py",
    public_test_path="test_unique_public.py",
    hidden_test_path="test_unique_hidden.py",
    baseline=(
        "def dedupe(items):\n"
        '    """Drop repeated items, keeping the first occurrence of each."""\n'
        "    return list(set(items))\n"
    ),
    reference=(
        "def dedupe(items):\n"
        '    """Drop repeated items, keeping the first occurrence of each."""\n'
        "    seen = set()\n"
        "    result = []\n"
        "    for item in items:\n"
        "        if item not in seen:\n"
        "            seen.add(item)\n"
        "            result.append(item)\n"
        "    return result\n"
    ),
    alternates=(
        # dict keys preserve insertion order.
        "def dedupe(items):\n"
        '    """Drop repeated items, keeping the first occurrence of each."""\n'
        "    return list(dict.fromkeys(items))\n",
        # Index-based check without a helper set.
        "def dedupe(items):\n"
        '    """Drop repeated items, keeping the first occurrence of each."""\n'
        "    result = []\n"
        "    for item in items:\n"
        "        if item not in result:\n"
        "            result.append(item)\n"
        "    return result\n",
    ),
    mutants=(
        # Keeps the last occurrence instead of the first.
        "def dedupe(items):\n"
        '    """Drop repeated items, keeping the first occurrence of each."""\n'
        "    result = []\n"
        "    for item in items:\n"
        "        if item in result:\n"
        "            result.remove(item)\n"
        "        result.append(item)\n"
        "    return result\n",
        # Sorts the output, destroying original order.
        "def dedupe(items):\n"
        '    """Drop repeated items, keeping the first occurrence of each."""\n'
        "    return sorted(set(items))\n",
        # Only collapses runs of adjacent duplicates.
        "def dedupe(items):\n"
        '    """Drop repeated items, keeping the first occurrence of each."""\n'
        "    result = []\n"
        "    for item in items:\n"
        "        if not result or result[-1] != item:\n"
        "            result.append(item)\n"
        "    return result\n",
        # Returns a set, not a list.
        "def dedupe(items):\n"
        '    """Drop repeated items, keeping the first occurrence of each."""\n'
        "    seen = set()\n"
        "    for item in items:\n"
        "        seen.add(item)\n"
        "    return seen\n",
    ),
    public_test=(
        "import unittest\n\nfrom collections_util import unique\n\n\n"
        "class PublicUniqueCheck(unittest.TestCase):\n"
        "    def test_repeated_value_appears_once(self):\n"
        "        self.assertEqual(unique.dedupe(['a', 'a']), ['a'])\n\n"
        # Small ints hash to themselves, so set iteration yields ascending order
        # deterministically. A descending input therefore fails the set-based
        # baseline on every interpreter and hash seed, instead of depending on
        # string hash randomisation.
        "    def test_first_appearance_order_is_kept(self):\n"
        "        self.assertEqual(unique.dedupe([2, 1, 2]), [2, 1])\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom collections_util import unique\n\n\n"
        "class HiddenUniqueAcceptance(unittest.TestCase):\n"
        "    def test_first_occurrence_order_is_preserved(self):\n"
        "        self.assertEqual(\n"
        "            unique.dedupe(['b', 'a', 'b', 'c', 'a']),\n"
        "            ['b', 'a', 'c'],\n"
        "        )\n\n"
        "    def test_non_adjacent_duplicates_are_removed(self):\n"
        "        self.assertEqual(unique.dedupe([1, 2, 1, 3, 1]), [1, 2, 3])\n\n"
        "    def test_already_unique_input_is_unchanged(self):\n"
        "        self.assertEqual(unique.dedupe([3, 1, 2]), [3, 1, 2])\n\n"
        "    def test_empty_input_returns_empty_list(self):\n"
        "        self.assertEqual(unique.dedupe([]), [])\n\n"
        "    def test_result_is_a_list(self):\n"
        "        self.assertIsInstance(unique.dedupe([1, 1]), list)\n\n"
        "    def test_input_is_not_modified(self):\n"
        "        original = ['x', 'y', 'x']\n"
        "        unique.dedupe(original)\n"
        "        self.assertEqual(original, ['x', 'y', 'x'])\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "collections_util/unique.py exposes dedupe(items), which removes "
        "repeated entries from a sequence.\n\n"
        "The returned list keeps each distinct value exactly once, in the order "
        "of its first appearance in the input. Duplicates do not need to be "
        "adjacent to be removed. An empty input returns an empty list. dedupe "
        "returns a list and must not modify the sequence it was given."
    ),
    baseline_behavior=(
        "dedupe returns the distinct values in an arbitrary order determined by "
        "set iteration, so the order of first appearance is lost"
    ),
    target_behavior=(
        "dedupe returns a list holding each distinct value once in order of "
        "first appearance, leaving the input sequence unmodified"
    ),
    success_criteria=(
        "distinct values appear in order of first appearance",
        "duplicates separated by other values are still removed",
        "input that is already unique comes back unchanged",
        "empty input produces an empty list",
        "the returned object is a list",
        "the sequence passed in is not modified",
    ),
)

_TRUNCATE = ContractTask(
    task_id="text-truncate-ellipsis-width",
    difficulty="simple",
    behaviour_family="public-api",
    module_path="render/shorten.py",
    public_test_path="test_shorten_public.py",
    hidden_test_path="test_shorten_hidden.py",
    baseline=(
        "def shorten(text: str, limit: int) -> str:\n"
        '    """Shorten text to at most limit characters, marking loss with an ellipsis."""\n'
        "    if len(text) <= limit:\n"
        "        return text\n"
        "    return text[:limit] + '...'\n"
    ),
    reference=(
        "def shorten(text: str, limit: int) -> str:\n"
        '    """Shorten text to at most limit characters, marking loss with an ellipsis."""\n'
        "    if limit < 0:\n"
        "        raise ValueError('limit must not be negative')\n"
        "    if len(text) <= limit:\n"
        "        return text\n"
        "    if limit <= 3:\n"
        "        return '.' * limit\n"
        "    return text[: limit - 3] + '...'\n"
    ),
    alternates=(
        # Build the marker then slice the body to fit.
        "def shorten(text: str, limit: int) -> str:\n"
        '    """Shorten text to at most limit characters, marking loss with an ellipsis."""\n'
        "    if limit < 0:\n"
        "        raise ValueError('negative limit')\n"
        "    if len(text) <= limit:\n"
        "        return text\n"
        "    marker = '...'\n"
        "    if limit <= len(marker):\n"
        "        return marker[:limit]\n"
        "    body_width = limit - len(marker)\n"
        "    return ''.join((text[:body_width], marker))\n",
        # Slice-and-verify formulation.
        "def shorten(text: str, limit: int) -> str:\n"
        '    """Shorten text to at most limit characters, marking loss with an ellipsis."""\n'
        "    if limit < 0:\n"
        "        raise ValueError('negative limit')\n"
        "    if len(text) <= limit:\n"
        "        return text\n"
        "    candidate = text[:limit]\n"
        "    if limit < 4:\n"
        "        return '.' * limit\n"
        "    return candidate[:-3] + '...'\n",
    ),
    mutants=(
        # Exceeds the limit: appends the marker without shrinking the body.
        "def shorten(text: str, limit: int) -> str:\n"
        '    """Shorten text to at most limit characters, marking loss with an ellipsis."""\n'
        "    if limit < 0:\n"
        "        raise ValueError('negative limit')\n"
        "    if len(text) <= limit:\n"
        "        return text\n"
        "    return text[:limit] + '...'\n",
        # No negative-limit validation.
        "def shorten(text: str, limit: int) -> str:\n"
        '    """Shorten text to at most limit characters, marking loss with an ellipsis."""\n'
        "    if len(text) <= limit:\n"
        "        return text\n"
        "    if limit <= 3:\n"
        "        return '.' * limit\n"
        "    return text[: limit - 3] + '...'\n",
        # Off-by-one: truncates text that already fits exactly.
        "def shorten(text: str, limit: int) -> str:\n"
        '    """Shorten text to at most limit characters, marking loss with an ellipsis."""\n'
        "    if limit < 0:\n"
        "        raise ValueError('negative limit')\n"
        "    if len(text) < limit:\n"
        "        return text\n"
        "    if limit <= 3:\n"
        "        return '.' * limit\n"
        "    return text[: limit - 3] + '...'\n",
        # Tiny limits overflow instead of degrading to dots.
        "def shorten(text: str, limit: int) -> str:\n"
        '    """Shorten text to at most limit characters, marking loss with an ellipsis."""\n'
        "    if limit < 0:\n"
        "        raise ValueError('negative limit')\n"
        "    if len(text) <= limit:\n"
        "        return text\n"
        "    return text[: max(0, limit - 3)] + '...'\n",
    ),
    public_test=(
        "import unittest\n\nfrom render import shorten as shorten_mod\n\n\n"
        "class PublicShortenCheck(unittest.TestCase):\n"
        "    def test_short_text_is_unchanged(self):\n"
        "        self.assertEqual(shorten_mod.shorten('abc', 10), 'abc')\n\n"
        "    def test_long_text_is_marked(self):\n"
        "        self.assertTrue(\n"
        "            shorten_mod.shorten('abcdefghij', 8).endswith('...')\n"
        "        )\n\n"
        "    def test_result_fits_the_limit(self):\n"
        "        self.assertEqual(len(shorten_mod.shorten('abcdefghij', 8)), 8)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom render import shorten as shorten_mod\n\n\n"
        "class HiddenShortenAcceptance(unittest.TestCase):\n"
        "    def test_result_never_exceeds_limit(self):\n"
        "        for limit in range(0, 12):\n"
        "            result = shorten_mod.shorten('abcdefghijklmno', limit)\n"
        "            self.assertLessEqual(len(result), limit, limit)\n\n"
        "    def test_text_that_fits_exactly_is_unchanged(self):\n"
        "        self.assertEqual(shorten_mod.shorten('abcde', 5), 'abcde')\n\n"
        "    def test_shortened_text_ends_with_ellipsis(self):\n"
        "        self.assertEqual(shorten_mod.shorten('abcdefghij', 8), 'abcde...')\n\n"
        "    def test_limit_too_small_for_marker_uses_dots_only(self):\n"
        "        self.assertEqual(shorten_mod.shorten('abcdef', 2), '..')\n"
        "        self.assertEqual(shorten_mod.shorten('abcdef', 0), '')\n\n"
        "    def test_negative_limit_raises_value_error(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            shorten_mod.shorten('abc', -1)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "render/shorten.py exposes shorten(text, limit), which fits text into a "
        "maximum width.\n\n"
        "The returned string must never be longer than limit characters. Text "
        "that already fits, including text exactly limit characters long, is "
        "returned unchanged. Longer text is cut and marked with a trailing "
        "'...' that counts towards the limit, so shorten('abcdefghij', 8) is "
        "'abcde...'. When limit leaves no room for the full marker, return that "
        "many '.' characters instead, so a limit of 2 yields '..' and a limit "
        "of 0 yields the empty string. A negative limit is meaningless and must "
        "raise ValueError."
    ),
    baseline_behavior=(
        "shorten appends '...' after cutting text to limit characters, so the "
        "result is longer than limit, and it accepts a negative limit"
    ),
    target_behavior=(
        "shorten returns text no longer than limit, counting the '...' marker "
        "within the limit, degrading to dots when the marker does not fit, and "
        "raising ValueError for a negative limit"
    ),
    success_criteria=(
        "the returned string is never longer than the requested limit",
        "text whose length equals the limit is returned unchanged",
        "text longer than the limit ends with an ellipsis inside the limit",
        "a limit too small for the marker yields only dots",
        "a negative limit raises ValueError",
    ),
)

SIMPLE_TASKS: tuple[ContractTask, ...] = (_TRUTHY, _CLAMP, _DEDUPE, _TRUNCATE)
