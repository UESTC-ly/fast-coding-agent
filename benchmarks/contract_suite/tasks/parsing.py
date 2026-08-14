"""Config and input parsing tasks."""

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
        'def parse_flag(raw: str) -> bool:\n'
        '    """Interpret a configuration flag written as text."""\n'
        "    cleaned = raw.strip().lower()\n"
        "    for accepted in ('true', 'yes', 'on', '1'):\n"
        "        if cleaned == accepted:\n"
        "            return True\n"
        "    return False\n",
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

_DURATION = ContractTask(
    task_id="duration-suffix-to-seconds",
    difficulty="simple",
    behaviour_family="config-parsing",
    module_path="timing/spans.py",
    public_test_path="test_spans_public.py",
    hidden_test_path="test_spans_hidden.py",
    baseline=(
        "def to_seconds(text: str) -> int:\n"
        '    """Convert a duration written with an optional unit suffix."""\n'
        "    return int(text)\n"
    ),
    reference=(
        "_UNITS = {'s': 1, 'm': 60, 'h': 3600}\n\n\n"
        "def to_seconds(text: str) -> int:\n"
        '    """Convert a duration written with an optional unit suffix."""\n'
        "    cleaned = text.strip()\n"
        "    if not cleaned:\n"
        "        raise ValueError('empty duration')\n"
        "    suffix = cleaned[-1]\n"
        "    if suffix in _UNITS:\n"
        "        amount, factor = cleaned[:-1], _UNITS[suffix]\n"
        "    else:\n"
        "        amount, factor = cleaned, 1\n"
        "    if not amount.isdigit():\n"
        "        raise ValueError(f'bad duration: {text!r}')\n"
        "    return int(amount) * factor\n"
    ),
    alternates=(
        "def to_seconds(text: str) -> int:\n"
        '    """Convert a duration written with an optional unit suffix."""\n'
        "    cleaned = text.strip()\n"
        "    if cleaned.endswith('s'):\n"
        "        body, factor = cleaned[:-1], 1\n"
        "    elif cleaned.endswith('m'):\n"
        "        body, factor = cleaned[:-1], 60\n"
        "    elif cleaned.endswith('h'):\n"
        "        body, factor = cleaned[:-1], 3600\n"
        "    else:\n"
        "        body, factor = cleaned, 1\n"
        "    if body == '' or not body.isdigit():\n"
        "        raise ValueError('bad duration')\n"
        "    return int(body) * factor\n",
        r"import re" "\n\n"
        r"_PATTERN = re.compile(r'\A(\d+)([smh]?)\Z')" "\n"
        r"_SCALE = {'': 1, 's': 1, 'm': 60, 'h': 3600}" "\n\n\n"
        r"def to_seconds(text: str) -> int:" "\n"
        r'    """Convert a duration written with an optional unit suffix."""' "\n"
        r"    match = _PATTERN.match(text.strip())" "\n"
        r"    if match is None:" "\n"
        r"        raise ValueError('bad duration')" "\n"
        r"    return int(match.group(1)) * _SCALE[match.group(2)]" "\n",
    ),
    mutants=(
        # Minutes scaled wrongly.
        "_UNITS = {'s': 1, 'm': 100, 'h': 3600}\n\n\n"
        "def to_seconds(text: str) -> int:\n"
        '    """Convert a duration written with an optional unit suffix."""\n'
        "    cleaned = text.strip()\n"
        "    if not cleaned:\n"
        "        raise ValueError('empty duration')\n"
        "    if cleaned[-1] in _UNITS:\n"
        "        return int(cleaned[:-1]) * _UNITS[cleaned[-1]]\n"
        "    return int(cleaned)\n",
        # Unknown suffix silently treated as seconds.
        "_UNITS = {'s': 1, 'm': 60, 'h': 3600}\n\n\n"
        "def to_seconds(text: str) -> int:\n"
        '    """Convert a duration written with an optional unit suffix."""\n'
        "    cleaned = text.strip()\n"
        "    if not cleaned:\n"
        "        raise ValueError('empty duration')\n"
        "    if cleaned[-1].isdigit():\n"
        "        return int(cleaned)\n"
        "    body = cleaned[:-1]\n"
        "    if not body.isdigit():\n"
        "        raise ValueError('bad duration')\n"
        "    return int(body) * _UNITS.get(cleaned[-1], 1)\n",
        # Bare number rejected instead of defaulting to seconds.
        "_UNITS = {'s': 1, 'm': 60, 'h': 3600}\n\n\n"
        "def to_seconds(text: str) -> int:\n"
        '    """Convert a duration written with an optional unit suffix."""\n'
        "    cleaned = text.strip()\n"
        "    if not cleaned or cleaned[-1] not in _UNITS:\n"
        "        raise ValueError('bad duration')\n"
        "    body = cleaned[:-1]\n"
        "    if not body.isdigit():\n"
        "        raise ValueError('bad duration')\n"
        "    return int(body) * _UNITS[cleaned[-1]]\n",
        # No whitespace tolerance.
        "_UNITS = {'s': 1, 'm': 60, 'h': 3600}\n\n\n"
        "def to_seconds(text: str) -> int:\n"
        '    """Convert a duration written with an optional unit suffix."""\n'
        "    if not text:\n"
        "        raise ValueError('empty duration')\n"
        "    if text[-1] in _UNITS:\n"
        "        body = text[:-1]\n"
        "        if not body.isdigit():\n"
        "            raise ValueError('bad duration')\n"
        "        return int(body) * _UNITS[text[-1]]\n"
        "    if not text.isdigit():\n"
        "        raise ValueError('bad duration')\n"
        "    return int(text)\n",
    ),
    public_test=(
        "import unittest\n\nfrom timing import spans\n\n\n"
        "class PublicSpanCheck(unittest.TestCase):\n"
        "    def test_bare_number_is_seconds(self):\n"
        "        self.assertEqual(spans.to_seconds('45'), 45)\n\n"
        "    def test_minute_suffix_scales(self):\n"
        "        self.assertEqual(spans.to_seconds('5m'), 300)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom timing import spans\n\n\n"
        "class HiddenSpanAcceptance(unittest.TestCase):\n"
        "    def test_bare_number_is_seconds(self):\n"
        "        self.assertEqual(spans.to_seconds('45'), 45)\n"
        "        self.assertEqual(spans.to_seconds('0'), 0)\n\n"
        "    def test_each_suffix_scales_correctly(self):\n"
        "        self.assertEqual(spans.to_seconds('30s'), 30)\n"
        "        self.assertEqual(spans.to_seconds('5m'), 300)\n"
        "        self.assertEqual(spans.to_seconds('2h'), 7200)\n\n"
        "    def test_surrounding_whitespace_is_ignored(self):\n"
        "        self.assertEqual(spans.to_seconds('  90  '), 90)\n"
        "        self.assertEqual(spans.to_seconds(' 3m '), 180)\n\n"
        "    def test_unknown_suffix_is_rejected(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            spans.to_seconds('7d')\n\n"
        "    def test_empty_and_non_numeric_are_rejected(self):\n"
        "        for bad in ('', '   ', 'abc', 'm', '1.5'):\n"
        "            with self.assertRaises(ValueError):\n"
        "                spans.to_seconds(bad)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "timing/spans.py exposes to_seconds(text), which reads a duration a user "
        "wrote as text and returns whole seconds.\n\n"
        "A bare number has no unit and means seconds, so '45' is 45. A trailing "
        "'s', 'm' or 'h' scales the number by seconds, minutes or hours, so "
        "'30s' is 30, '5m' is 300 and '2h' is 7200. Whitespace around the whole "
        "value is ignored. Anything else is invalid and must raise ValueError: "
        "an unrecognised unit such as '7d', an empty or blank string, a value "
        "with no digits such as 'm', and a non-integer amount such as '1.5'."
    ),
    baseline_behavior=(
        "to_seconds only accepts a bare integer and raises for any value "
        "carrying a unit suffix, so '5m' cannot be read at all"
    ),
    target_behavior=(
        "to_seconds reads a bare integer as seconds and scales the 's', 'm' and "
        "'h' suffixes, rejecting unknown units, blank input and non-integer "
        "amounts with ValueError"
    ),
    success_criteria=(
        "a number with no unit is read as seconds",
        "the second, minute and hour units each scale the amount correctly",
        "whitespace around the value does not change the result",
        "an unrecognised unit raises ValueError",
        "blank input and input without a valid integer amount raise ValueError",
    ),
)

_QUERY = ContractTask(
    task_id="querystring-repeat-and-empty",
    difficulty="medium",
    behaviour_family="config-parsing",
    module_path="wire/query.py",
    public_test_path="test_query_public.py",
    hidden_test_path="test_query_hidden.py",
    baseline=(
        "def parse_query(raw: str) -> dict:\n"
        '    """Parse a URL query string into a mapping of names to values."""\n'
        "    result = {}\n"
        "    for pair in raw.split('&'):\n"
        "        name, _, value = pair.partition('=')\n"
        "        result[name] = value\n"
        "    return result\n"
    ),
    reference=(
        "def parse_query(raw: str) -> dict:\n"
        '    """Parse a URL query string into a mapping of names to values."""\n'
        "    result = {}\n"
        "    if not raw:\n"
        "        return result\n"
        "    for pair in raw.split('&'):\n"
        "        if not pair:\n"
        "            continue\n"
        "        name, sep, value = pair.partition('=')\n"
        "        if not name:\n"
        "            continue\n"
        "        parsed = value if sep else None\n"
        "        if name in result:\n"
        "            existing = result[name]\n"
        "            if isinstance(existing, list):\n"
        "                existing.append(parsed)\n"
        "            else:\n"
        "                result[name] = [existing, parsed]\n"
        "        else:\n"
        "            result[name] = parsed\n"
        "    return result\n"
    ),
    alternates=(
        "def parse_query(raw: str) -> dict:\n"
        '    """Parse a URL query string into a mapping of names to values."""\n'
        "    collected = {}\n"
        "    order = []\n"
        "    for pair in (raw.split('&') if raw else []):\n"
        "        if not pair:\n"
        "            continue\n"
        "        name, sep, value = pair.partition('=')\n"
        "        if not name:\n"
        "            continue\n"
        "        if name not in collected:\n"
        "            collected[name] = []\n"
        "            order.append(name)\n"
        "        collected[name].append(value if sep else None)\n"
        "    return {\n"
        "        name: (\n"
        "            collected[name][0]\n"
        "            if len(collected[name]) == 1\n"
        "            else collected[name]\n"
        "        )\n"
        "        for name in order\n"
        "    }\n",
        "from collections import defaultdict\n\n\n"
        "def parse_query(raw: str) -> dict:\n"
        '    """Parse a URL query string into a mapping of names to values."""\n'
        "    buckets = defaultdict(list)\n"
        "    for pair in filter(None, (raw or '').split('&')):\n"
        "        name, sep, value = pair.partition('=')\n"
        "        if name == '':\n"
        "            continue\n"
        "        buckets[name].append(value if sep != '' else None)\n"
        "    out = {}\n"
        "    for name, values in buckets.items():\n"
        "        out[name] = values[0] if len(values) == 1 else list(values)\n"
        "    return out\n",
    ),
    mutants=(
        # Last value wins; repeats are not collected into a list.
        "def parse_query(raw: str) -> dict:\n"
        '    """Parse a URL query string into a mapping of names to values."""\n'
        "    result = {}\n"
        "    for pair in filter(None, (raw or '').split('&')):\n"
        "        name, sep, value = pair.partition('=')\n"
        "        if not name:\n"
        "            continue\n"
        "        result[name] = value if sep else None\n"
        "    return result\n",
        # Bare name maps to '' instead of None.
        "def parse_query(raw: str) -> dict:\n"
        '    """Parse a URL query string into a mapping of names to values."""\n'
        "    result = {}\n"
        "    for pair in filter(None, (raw or '').split('&')):\n"
        "        name, _, value = pair.partition('=')\n"
        "        if not name:\n"
        "            continue\n"
        "        if name in result:\n"
        "            existing = result[name]\n"
        "            if isinstance(existing, list):\n"
        "                existing.append(value)\n"
        "            else:\n"
        "                result[name] = [existing, value]\n"
        "        else:\n"
        "            result[name] = value\n"
        "    return result\n",
        # Always wraps in a list, even for a single value.
        "def parse_query(raw: str) -> dict:\n"
        '    """Parse a URL query string into a mapping of names to values."""\n'
        "    result = {}\n"
        "    for pair in filter(None, (raw or '').split('&')):\n"
        "        name, sep, value = pair.partition('=')\n"
        "        if not name:\n"
        "            continue\n"
        "        result.setdefault(name, []).append(value if sep else None)\n"
        "    return result\n",
        # Keeps empty segments, producing a spurious '' key.
        "def parse_query(raw: str) -> dict:\n"
        '    """Parse a URL query string into a mapping of names to values."""\n'
        "    result = {}\n"
        "    for pair in (raw or '').split('&'):\n"
        "        name, sep, value = pair.partition('=')\n"
        "        parsed = value if sep else None\n"
        "        if name in result:\n"
        "            existing = result[name]\n"
        "            if isinstance(existing, list):\n"
        "                existing.append(parsed)\n"
        "            else:\n"
        "                result[name] = [existing, parsed]\n"
        "        else:\n"
        "            result[name] = parsed\n"
        "    return result\n",
    ),
    public_test=(
        "import unittest\n\nfrom wire import query\n\n\n"
        "class PublicQueryCheck(unittest.TestCase):\n"
        "    def test_single_pair(self):\n"
        "        self.assertEqual(query.parse_query('a=1'), {'a': '1'})\n\n"
        "    def test_two_pairs(self):\n"
        "        self.assertEqual(\n"
        "            query.parse_query('a=1&b=2'), {'a': '1', 'b': '2'}\n"
        "        )\n\n"
        "    def test_repeated_name_keeps_both_values(self):\n"
        "        self.assertEqual(\n"
        "            query.parse_query('tag=a&tag=b'), {'tag': ['a', 'b']}\n"
        "        )\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom wire import query\n\n\n"
        "class HiddenQueryAcceptance(unittest.TestCase):\n"
        "    def test_repeated_name_collects_values_in_order(self):\n"
        "        self.assertEqual(\n"
        "            query.parse_query('tag=a&tag=b&tag=c'),\n"
        "            {'tag': ['a', 'b', 'c']},\n"
        "        )\n\n"
        "    def test_single_occurrence_is_not_wrapped_in_a_list(self):\n"
        "        self.assertEqual(query.parse_query('tag=a'), {'tag': 'a'})\n\n"
        "    def test_name_without_equals_maps_to_none(self):\n"
        "        self.assertEqual(query.parse_query('debug'), {'debug': None})\n\n"
        "    def test_name_with_empty_value_maps_to_empty_string(self):\n"
        "        self.assertEqual(query.parse_query('debug='), {'debug': ''})\n\n"
        "    def test_empty_input_returns_empty_mapping(self):\n"
        "        self.assertEqual(query.parse_query(''), {})\n\n"
        "    def test_empty_segments_are_skipped(self):\n"
        "        self.assertEqual(\n"
        "            query.parse_query('a=1&&b=2'), {'a': '1', 'b': '2'}\n"
        "        )\n"
        "        self.assertEqual(query.parse_query('&'), {})\n\n"
        "    def test_segment_without_a_name_is_skipped(self):\n"
        "        self.assertEqual(query.parse_query('=orphan&a=1'), {'a': '1'})\n\n"
        "    def test_mixed_repeat_and_single(self):\n"
        "        self.assertEqual(\n"
        "            query.parse_query('x=1&y=2&x=3'),\n"
        "            {'x': ['1', '3'], 'y': '2'},\n"
        "        )\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "wire/query.py exposes parse_query(raw), which turns a URL query string "
        "into a mapping.\n\n"
        "A name that appears once maps to its value as a string. A name that "
        "appears more than once maps to a list of all its values, in the order "
        "they appeared; a name appearing once is never wrapped in a list. A "
        "name given without '=' is present but has no value and maps to None, "
        "while a name written with '=' and nothing after it maps to the empty "
        "string. Empty segments, such as those produced by '&&' or a trailing "
        "'&', are skipped, as is any segment with no name before the '='. An "
        "empty query string yields an empty mapping."
    ),
    baseline_behavior=(
        "parse_query keeps only the last value for a repeated name, maps a "
        "name written without '=' to the empty string, and emits a spurious "
        "entry with an empty name for empty segments"
    ),
    target_behavior=(
        "parse_query collects repeated names into ordered lists, distinguishes "
        "a valueless name (None) from an explicitly empty value (''), and skips "
        "empty or nameless segments"
    ),
    success_criteria=(
        "a repeated name yields a list of its values in order of appearance",
        "a name appearing once maps directly to its value, not to a list",
        "a name written without an equals sign maps to None",
        "a name written with an equals sign and no value maps to the empty string",
        "empty segments between separators are ignored",
        "a segment with no name before the equals sign is ignored",
        "an empty query string produces an empty mapping",
    ),
)

PARSING_TASKS: tuple[ContractTask, ...] = (_TRUTHY, _DURATION, _QUERY)
