"""Medium-tier contract tasks.

`medium` per the frozen rubric: several behaviour branches, or one
subsystem-level semantic change. These require tracking more than one
interacting rule, but no architectural rewrite.
"""

from __future__ import annotations

from benchmarks.contract_suite.spec import ContractTask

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
        # Two-pass: collect every value, then collapse singletons.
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
        # defaultdict accumulation with an explicit collapse step.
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
        # Bare name maps to '' instead of None, losing the presence/empty split.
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

_MERGE = ContractTask(
    task_id="config-deep-merge-override",
    difficulty="medium",
    behaviour_family="cross-module-invariant",
    module_path="layered/merge_config.py",
    public_test_path="test_merge_config_public.py",
    hidden_test_path="test_merge_config_hidden.py",
    baseline=(
        "def merge_config(base: dict, override: dict) -> dict:\n"
        '    """Layer override on top of base, returning the combined settings."""\n'
        "    merged = dict(base)\n"
        "    merged.update(override)\n"
        "    return merged\n"
    ),
    reference=(
        "def merge_config(base: dict, override: dict) -> dict:\n"
        '    """Layer override on top of base, returning the combined settings."""\n'
        "    merged = {}\n"
        "    for key, value in base.items():\n"
        "        merged[key] = dict(value) if isinstance(value, dict) else value\n"
        "    for key, value in override.items():\n"
        "        if value is None:\n"
        "            merged.pop(key, None)\n"
        "            continue\n"
        "        existing = merged.get(key)\n"
        "        if isinstance(existing, dict) and isinstance(value, dict):\n"
        "            merged[key] = merge_config(existing, value)\n"
        "        else:\n"
        "            merged[key] = dict(value) if isinstance(value, dict) else value\n"
        "    return merged\n"
    ),
    alternates=(
        # Copy-then-walk formulation using an explicit stack of shared keys.
        "import copy\n\n\n"
        "def merge_config(base: dict, override: dict) -> dict:\n"
        '    """Layer override on top of base, returning the combined settings."""\n'
        "    merged = copy.deepcopy(base)\n"
        "    for key in list(override):\n"
        "        incoming = override[key]\n"
        "        if incoming is None:\n"
        "            if key in merged:\n"
        "                del merged[key]\n"
        "        elif isinstance(incoming, dict) and isinstance(\n"
        "            merged.get(key), dict\n"
        "        ):\n"
        "            merged[key] = merge_config(merged[key], incoming)\n"
        "        else:\n"
        "            merged[key] = copy.deepcopy(incoming)\n"
        "    return merged\n",
        # Union-of-keys single pass.
        "import copy\n\n\n"
        "def merge_config(base: dict, override: dict) -> dict:\n"
        '    """Layer override on top of base, returning the combined settings."""\n'
        "    out = {}\n"
        "    for key in list(base) + [k for k in override if k not in base]:\n"
        "        in_override = key in override\n"
        "        incoming = override.get(key)\n"
        "        if in_override and incoming is None:\n"
        "            continue\n"
        "        if not in_override:\n"
        "            out[key] = copy.deepcopy(base[key])\n"
        "        elif isinstance(base.get(key), dict) and isinstance(incoming, dict):\n"
        "            out[key] = merge_config(base[key], incoming)\n"
        "        else:\n"
        "            out[key] = copy.deepcopy(incoming)\n"
        "    return out\n",
    ),
    mutants=(
        # Shallow: a nested dict replaces rather than merges.
        "import copy\n\n\n"
        "def merge_config(base: dict, override: dict) -> dict:\n"
        '    """Layer override on top of base, returning the combined settings."""\n'
        "    merged = copy.deepcopy(base)\n"
        "    for key, value in override.items():\n"
        "        if value is None:\n"
        "            merged.pop(key, None)\n"
        "        else:\n"
        "            merged[key] = copy.deepcopy(value)\n"
        "    return merged\n",
        # None is stored instead of removing the key.
        "import copy\n\n\n"
        "def merge_config(base: dict, override: dict) -> dict:\n"
        '    """Layer override on top of base, returning the combined settings."""\n'
        "    merged = copy.deepcopy(base)\n"
        "    for key, value in override.items():\n"
        "        existing = merged.get(key)\n"
        "        if isinstance(existing, dict) and isinstance(value, dict):\n"
        "            merged[key] = merge_config(existing, value)\n"
        "        else:\n"
        "            merged[key] = value\n"
        "    return merged\n",
        # Mutates the caller's base mapping in place.
        "def merge_config(base: dict, override: dict) -> dict:\n"
        '    """Layer override on top of base, returning the combined settings."""\n'
        "    for key, value in override.items():\n"
        "        if value is None:\n"
        "            base.pop(key, None)\n"
        "        elif isinstance(base.get(key), dict) and isinstance(value, dict):\n"
        "            merge_config(base[key], value)\n"
        "        else:\n"
        "            base[key] = value\n"
        "    return base\n",
        # Deletion only applies at the top level, not inside nested sections.
        "import copy\n\n\n"
        "def merge_config(base: dict, override: dict, _depth: int = 0) -> dict:\n"
        '    """Layer override on top of base, returning the combined settings."""\n'
        "    merged = copy.deepcopy(base)\n"
        "    for key, value in override.items():\n"
        "        if value is None:\n"
        "            if _depth == 0:\n"
        "                merged.pop(key, None)\n"
        "            else:\n"
        "                merged[key] = None\n"
        "        elif isinstance(merged.get(key), dict) and isinstance(value, dict):\n"
        "            merged[key] = merge_config(merged[key], value, _depth + 1)\n"
        "        else:\n"
        "            merged[key] = copy.deepcopy(value)\n"
        "    return merged\n",
    ),
    public_test=(
        "import unittest\n\nfrom layered import merge_config as mc\n\n\n"
        "class PublicMergeCheck(unittest.TestCase):\n"
        "    def test_new_key_is_added(self):\n"
        "        self.assertEqual(\n"
        "            mc.merge_config({'a': 1}, {'b': 2}), {'a': 1, 'b': 2}\n"
        "        )\n\n"
        "    def test_existing_scalar_is_replaced(self):\n"
        "        self.assertEqual(mc.merge_config({'a': 1}, {'a': 9}), {'a': 9})\n\n"
        "    def test_nested_section_keeps_untouched_keys(self):\n"
        "        self.assertEqual(\n"
        "            mc.merge_config(\n"
        "                {'db': {'host': 'localhost', 'port': 5432}},\n"
        "                {'db': {'port': 6000}},\n"
        "            ),\n"
        "            {'db': {'host': 'localhost', 'port': 6000}},\n"
        "        )\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom layered import merge_config as mc\n\n\n"
        "class HiddenMergeAcceptance(unittest.TestCase):\n"
        "    def test_nested_sections_merge_key_by_key(self):\n"
        "        base = {'db': {'host': 'localhost', 'port': 5432}}\n"
        "        override = {'db': {'port': 6000}}\n"
        "        self.assertEqual(\n"
        "            mc.merge_config(base, override),\n"
        "            {'db': {'host': 'localhost', 'port': 6000}},\n"
        "        )\n\n"
        "    def test_none_removes_a_top_level_key(self):\n"
        "        self.assertEqual(\n"
        "            mc.merge_config({'a': 1, 'b': 2}, {'a': None}), {'b': 2}\n"
        "        )\n\n"
        "    def test_none_removes_a_nested_key(self):\n"
        "        base = {'db': {'host': 'localhost', 'port': 5432}}\n"
        "        result = mc.merge_config(base, {'db': {'port': None}})\n"
        "        self.assertEqual(result, {'db': {'host': 'localhost'}})\n\n"
        "    def test_removing_absent_key_is_not_an_error(self):\n"
        "        self.assertEqual(mc.merge_config({'a': 1}, {'z': None}), {'a': 1})\n\n"
        "    def test_dict_replaces_scalar_when_types_differ(self):\n"
        "        self.assertEqual(\n"
        "            mc.merge_config({'a': 1}, {'a': {'b': 2}}), {'a': {'b': 2}}\n"
        "        )\n\n"
        "    def test_scalar_replaces_dict_when_types_differ(self):\n"
        "        self.assertEqual(\n"
        "            mc.merge_config({'a': {'b': 2}}, {'a': 5}), {'a': 5}\n"
        "        )\n\n"
        "    def test_inputs_are_not_modified(self):\n"
        "        base = {'db': {'host': 'localhost', 'port': 5432}, 'keep': 1}\n"
        "        override = {'db': {'port': 6000}, 'keep': None}\n"
        "        mc.merge_config(base, override)\n"
        "        self.assertEqual(\n"
        "            base, {'db': {'host': 'localhost', 'port': 5432}, 'keep': 1}\n"
        "        )\n"
        "        self.assertEqual(override, {'db': {'port': 6000}, 'keep': None})\n\n"
        "    def test_nested_result_is_not_aliased_to_input(self):\n"
        "        base = {'db': {'host': 'localhost'}}\n"
        "        result = mc.merge_config(base, {})\n"
        "        result['db']['host'] = 'changed'\n"
        "        self.assertEqual(base['db']['host'], 'localhost')\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "layered/merge_config.py exposes merge_config(base, override), which "
        "layers one settings mapping on top of another and returns the result.\n\n"
        "Keys only in base are kept and keys only in override are added. When "
        "both sides hold a mapping for the same key, the two are merged key by "
        "key at every depth rather than the whole section being replaced. When "
        "the two sides disagree on shape, for example a mapping against a "
        "number, the override value wins outright. A key whose override value "
        "is None means 'remove this setting': the key is absent from the "
        "result, at any depth, and removing a key that was never present is not "
        "an error. Neither argument may be modified, and no mapping inside the "
        "result may be shared with either input."
    ),
    baseline_behavior=(
        "merge_config replaces whole nested sections instead of merging them "
        "and stores None as a value rather than removing the key"
    ),
    target_behavior=(
        "merge_config merges nested mappings key by key at every depth, treats "
        "an override value of None as removal of that key, and leaves both "
        "inputs unmodified and unaliased"
    ),
    success_criteria=(
        "nested mappings present on both sides merge key by key",
        "an override value of None removes a top-level key",
        "an override value of None removes a nested key",
        "removing a key that is absent is not an error",
        "when the two sides differ in shape the override value wins",
        "neither input mapping is modified",
        "nested mappings in the result are not shared with the inputs",
    ),
)

_BACKOFF = ContractTask(
    task_id="retry-backoff-schedule",
    difficulty="medium",
    behaviour_family="state-transition",
    module_path="resilience/backoff.py",
    public_test_path="test_backoff_public.py",
    hidden_test_path="test_backoff_hidden.py",
    baseline=(
        "def delay_for(attempt: int, base: float, cap: float) -> float:\n"
        '    """Delay in seconds before the given retry attempt."""\n'
        "    return base * attempt\n"
    ),
    reference=(
        "def delay_for(attempt: int, base: float, cap: float) -> float:\n"
        '    """Delay in seconds before the given retry attempt."""\n'
        "    if attempt < 1:\n"
        "        raise ValueError('attempt must be 1 or greater')\n"
        "    if base < 0 or cap < 0:\n"
        "        raise ValueError('base and cap must not be negative')\n"
        "    if attempt == 1:\n"
        "        return 0.0\n"
        "    grown = base * (2 ** (attempt - 2))\n"
        "    return float(min(grown, cap))\n"
    ),
    alternates=(
        # Iterative doubling instead of exponentiation.
        "def delay_for(attempt: int, base: float, cap: float) -> float:\n"
        '    """Delay in seconds before the given retry attempt."""\n'
        "    if attempt < 1:\n"
        "        raise ValueError('attempt out of range')\n"
        "    if base < 0 or cap < 0:\n"
        "        raise ValueError('negative timing parameter')\n"
        "    if attempt == 1:\n"
        "        return 0.0\n"
        "    current = float(base)\n"
        "    for _ in range(attempt - 2):\n"
        "        current *= 2\n"
        "        if current >= cap:\n"
        "            return float(cap)\n"
        "    return float(current if current < cap else cap)\n",
        # Bit-shift growth with an explicit clamp helper.
        "def _capped(value: float, cap: float) -> float:\n"
        "    return float(value) if value <= cap else float(cap)\n\n\n"
        "def delay_for(attempt: int, base: float, cap: float) -> float:\n"
        '    """Delay in seconds before the given retry attempt."""\n'
        "    if attempt < 1:\n"
        "        raise ValueError('attempt out of range')\n"
        "    if base < 0 or cap < 0:\n"
        "        raise ValueError('negative timing parameter')\n"
        "    if attempt == 1:\n"
        "        return 0.0\n"
        "    return _capped(base * float(1 << (attempt - 2)), cap)\n",
    ),
    mutants=(
        # First attempt waits instead of firing immediately.
        "def delay_for(attempt: int, base: float, cap: float) -> float:\n"
        '    """Delay in seconds before the given retry attempt."""\n'
        "    if attempt < 1:\n"
        "        raise ValueError('attempt out of range')\n"
        "    if base < 0 or cap < 0:\n"
        "        raise ValueError('negative timing parameter')\n"
        "    return float(min(base * (2 ** (attempt - 1)), cap))\n",
        # No cap applied.
        "def delay_for(attempt: int, base: float, cap: float) -> float:\n"
        '    """Delay in seconds before the given retry attempt."""\n'
        "    if attempt < 1:\n"
        "        raise ValueError('attempt out of range')\n"
        "    if base < 0 or cap < 0:\n"
        "        raise ValueError('negative timing parameter')\n"
        "    if attempt == 1:\n"
        "        return 0.0\n"
        "    return float(base * (2 ** (attempt - 2)))\n",
        # Linear growth rather than doubling.
        "def delay_for(attempt: int, base: float, cap: float) -> float:\n"
        '    """Delay in seconds before the given retry attempt."""\n'
        "    if attempt < 1:\n"
        "        raise ValueError('attempt out of range')\n"
        "    if base < 0 or cap < 0:\n"
        "        raise ValueError('negative timing parameter')\n"
        "    if attempt == 1:\n"
        "        return 0.0\n"
        "    return float(min(base * (attempt - 1), cap))\n",
        # Missing attempt validation.
        "def delay_for(attempt: int, base: float, cap: float) -> float:\n"
        '    """Delay in seconds before the given retry attempt."""\n'
        "    if base < 0 or cap < 0:\n"
        "        raise ValueError('negative timing parameter')\n"
        "    if attempt <= 1:\n"
        "        return 0.0\n"
        "    return float(min(base * (2 ** (attempt - 2)), cap))\n",
    ),
    public_test=(
        "import unittest\n\nfrom resilience import backoff\n\n\n"
        "class PublicBackoffCheck(unittest.TestCase):\n"
        "    def test_second_attempt_waits_base(self):\n"
        "        self.assertEqual(backoff.delay_for(2, 1.0, 60.0), 1.0)\n\n"
        "    def test_third_attempt_waits_longer_than_second(self):\n"
        "        self.assertGreater(\n"
        "            backoff.delay_for(3, 1.0, 60.0),\n"
        "            backoff.delay_for(2, 1.0, 60.0),\n"
        "        )\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom resilience import backoff\n\n\n"
        "class HiddenBackoffAcceptance(unittest.TestCase):\n"
        "    def test_first_attempt_does_not_wait(self):\n"
        "        self.assertEqual(backoff.delay_for(1, 1.0, 60.0), 0.0)\n\n"
        "    def test_delay_doubles_each_further_attempt(self):\n"
        "        self.assertEqual(backoff.delay_for(2, 1.0, 60.0), 1.0)\n"
        "        self.assertEqual(backoff.delay_for(3, 1.0, 60.0), 2.0)\n"
        "        self.assertEqual(backoff.delay_for(4, 1.0, 60.0), 4.0)\n"
        "        self.assertEqual(backoff.delay_for(5, 1.0, 60.0), 8.0)\n\n"
        "    def test_delay_never_exceeds_cap(self):\n"
        "        for attempt in range(1, 20):\n"
        "            self.assertLessEqual(\n"
        "                backoff.delay_for(attempt, 1.0, 10.0), 10.0, attempt\n"
        "            )\n\n"
        "    def test_cap_is_returned_once_growth_passes_it(self):\n"
        "        self.assertEqual(backoff.delay_for(9, 1.0, 10.0), 10.0)\n"
        "        self.assertEqual(backoff.delay_for(12, 1.0, 10.0), 10.0)\n\n"
        "    def test_base_scales_the_schedule(self):\n"
        "        self.assertEqual(backoff.delay_for(2, 0.5, 60.0), 0.5)\n"
        "        self.assertEqual(backoff.delay_for(4, 0.5, 60.0), 2.0)\n\n"
        "    def test_attempt_below_one_raises_value_error(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            backoff.delay_for(0, 1.0, 10.0)\n"
        "        with self.assertRaises(ValueError):\n"
        "            backoff.delay_for(-3, 1.0, 10.0)\n\n"
        "    def test_negative_timing_parameters_raise_value_error(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            backoff.delay_for(2, -1.0, 10.0)\n"
        "        with self.assertRaises(ValueError):\n"
        "            backoff.delay_for(2, 1.0, -10.0)\n\n"
        "    def test_result_is_a_float(self):\n"
        "        self.assertIsInstance(backoff.delay_for(1, 1.0, 10.0), float)\n"
        "        self.assertIsInstance(backoff.delay_for(4, 1.0, 10.0), float)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "resilience/backoff.py exposes delay_for(attempt, base, cap), which "
        "returns how many seconds to wait before a numbered retry attempt.\n\n"
        "Attempts are numbered from 1. The first attempt is the initial request "
        "and does not wait, so it returns 0.0. The second attempt waits base "
        "seconds, and each attempt after that waits twice as long as the "
        "previous one. No delay may exceed cap: once doubling would pass cap, "
        "cap is returned instead. An attempt number below 1 is invalid and must "
        "raise ValueError, as must a negative base or cap. The result is always "
        "a float."
    ),
    baseline_behavior=(
        "delay_for grows the wait linearly with the attempt number, makes the "
        "first attempt wait, ignores cap entirely, and validates nothing"
    ),
    target_behavior=(
        "delay_for returns 0.0 for the first attempt, base for the second, and "
        "double the previous wait for each attempt after, never exceeding cap, "
        "and raises ValueError for an attempt below 1 or a negative base or cap"
    ),
    success_criteria=(
        "the first attempt returns a zero delay",
        "the second attempt waits the base duration",
        "each attempt after the second waits twice the previous delay",
        "no returned delay is greater than the cap",
        "the cap is returned once doubling would exceed it",
        "the base duration scales the whole schedule",
        "an attempt number below one raises ValueError",
        "a negative base or cap raises ValueError",
        "the returned value is a float",
    ),
)

MEDIUM_TASKS: tuple[ContractTask, ...] = (_QUERY, _MERGE, _BACKOFF)
