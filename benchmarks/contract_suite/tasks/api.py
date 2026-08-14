"""Public API surface tasks: formatting, comparison and presentation."""

from __future__ import annotations

from benchmarks.contract_suite.spec import ContractTask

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

_BYTESIZE = ContractTask(
    task_id="bytes-human-readable-unit",
    difficulty="simple",
    behaviour_family="public-api",
    module_path="display/sizes.py",
    public_test_path="test_sizes_public.py",
    hidden_test_path="test_sizes_hidden.py",
    baseline=(
        "def human_size(count: int) -> str:\n"
        '    """Describe a byte count using the largest unit that keeps it readable."""\n'
        "    return f'{count} B'\n"
    ),
    reference=(
        "_UNITS = ('B', 'KB', 'MB', 'GB')\n\n\n"
        "def human_size(count: int) -> str:\n"
        '    """Describe a byte count using the largest unit that keeps it readable."""\n'
        "    if count < 0:\n"
        "        raise ValueError('count must not be negative')\n"
        "    if count < 1024:\n"
        "        return f'{count} B'\n"
        "    value = float(count)\n"
        "    for unit in _UNITS[1:]:\n"
        "        value /= 1024\n"
        "        if value < 1024 or unit == _UNITS[-1]:\n"
        "            return f'{value:.1f} {unit}'\n"
        "    raise AssertionError('unreachable')\n"
    ),
    alternates=(
        "def human_size(count: int) -> str:\n"
        '    """Describe a byte count using the largest unit that keeps it readable."""\n'
        "    if count < 0:\n"
        "        raise ValueError('negative byte count')\n"
        "    if count < 1024:\n"
        "        return str(count) + ' B'\n"
        "    kb = count / 1024\n"
        "    if kb < 1024:\n"
        "        return '%.1f KB' % kb\n"
        "    mb = kb / 1024\n"
        "    if mb < 1024:\n"
        "        return '%.1f MB' % mb\n"
        "    return '%.1f GB' % (mb / 1024)\n",
        "def human_size(count: int) -> str:\n"
        '    """Describe a byte count using the largest unit that keeps it readable."""\n'
        "    if count < 0:\n"
        "        raise ValueError('negative byte count')\n"
        "    steps = [('GB', 1024 ** 3), ('MB', 1024 ** 2), ('KB', 1024)]\n"
        "    for unit, scale in steps:\n"
        "        if count >= scale:\n"
        "            return '{:.1f} {}'.format(count / scale, unit)\n"
        "    return '{} B'.format(count)\n",
    ),
    mutants=(
        # Uses 1000 rather than 1024 as the step.
        "def human_size(count: int) -> str:\n"
        '    """Describe a byte count using the largest unit that keeps it readable."""\n'
        "    if count < 0:\n"
        "        raise ValueError('negative byte count')\n"
        "    if count < 1000:\n"
        "        return f'{count} B'\n"
        "    for unit, scale in (('GB', 1000 ** 3), ('MB', 1000 ** 2), ('KB', 1000)):\n"
        "        if count >= scale:\n"
        "            return f'{count / scale:.1f} {unit}'\n"
        "    return f'{count} B'\n",
        # Bytes are formatted with a decimal place too.
        "def human_size(count: int) -> str:\n"
        '    """Describe a byte count using the largest unit that keeps it readable."""\n'
        "    if count < 0:\n"
        "        raise ValueError('negative byte count')\n"
        "    for unit, scale in (('GB', 1024 ** 3), ('MB', 1024 ** 2), ('KB', 1024)):\n"
        "        if count >= scale:\n"
        "            return f'{count / scale:.1f} {unit}'\n"
        "    return f'{count:.1f} B'\n",
        # Boundary uses > so exactly 1024 stays in bytes.
        "def human_size(count: int) -> str:\n"
        '    """Describe a byte count using the largest unit that keeps it readable."""\n'
        "    if count < 0:\n"
        "        raise ValueError('negative byte count')\n"
        "    for unit, scale in (('GB', 1024 ** 3), ('MB', 1024 ** 2), ('KB', 1024)):\n"
        "        if count > scale:\n"
        "            return f'{count / scale:.1f} {unit}'\n"
        "    return f'{count} B'\n",
        # No negative validation.
        "def human_size(count: int) -> str:\n"
        '    """Describe a byte count using the largest unit that keeps it readable."""\n'
        "    for unit, scale in (('GB', 1024 ** 3), ('MB', 1024 ** 2), ('KB', 1024)):\n"
        "        if count >= scale:\n"
        "            return f'{count / scale:.1f} {unit}'\n"
        "    return f'{count} B'\n",
    ),
    public_test=(
        "import unittest\n\nfrom display import sizes\n\n\n"
        "class PublicSizeCheck(unittest.TestCase):\n"
        "    def test_small_count_stays_in_bytes(self):\n"
        "        self.assertEqual(sizes.human_size(512), '512 B')\n\n"
        "    def test_kilobyte_scale(self):\n"
        "        self.assertEqual(sizes.human_size(2048), '2.0 KB')\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom display import sizes\n\n\n"
        "class HiddenSizeAcceptance(unittest.TestCase):\n"
        "    def test_below_one_kilobyte_uses_whole_bytes(self):\n"
        "        self.assertEqual(sizes.human_size(0), '0 B')\n"
        "        self.assertEqual(sizes.human_size(512), '512 B')\n"
        "        self.assertEqual(sizes.human_size(1023), '1023 B')\n\n"
        "    def test_step_is_1024_not_1000(self):\n"
        "        self.assertEqual(sizes.human_size(1024), '1.0 KB')\n"
        "        self.assertEqual(sizes.human_size(1048576), '1.0 MB')\n\n"
        "    def test_each_unit_is_selected_at_its_boundary(self):\n"
        "        self.assertEqual(sizes.human_size(2048), '2.0 KB')\n"
        "        self.assertEqual(sizes.human_size(5 * 1024 * 1024), '5.0 MB')\n"
        "        self.assertEqual(sizes.human_size(3 * 1024 ** 3), '3.0 GB')\n\n"
        "    def test_scaled_values_carry_one_decimal(self):\n"
        "        self.assertEqual(sizes.human_size(1536), '1.5 KB')\n\n"
        "    def test_gigabytes_are_the_largest_unit(self):\n"
        "        self.assertTrue(sizes.human_size(4096 * 1024 ** 3).endswith(' GB'))\n\n"
        "    def test_negative_count_raises_value_error(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            sizes.human_size(-1)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "display/sizes.py exposes human_size(count), which turns a byte count "
        "into a short readable string.\n\n"
        "Units step by 1024, not 1000. A count below 1024 is reported in whole "
        "bytes with the unit 'B' and no decimal point, so 512 is '512 B'. From "
        "1024 upwards the largest unit that keeps the number below 1024 is used, "
        "formatted with exactly one decimal place: 1024 is '1.0 KB', 1536 is "
        "'1.5 KB', and 1048576 is '1.0 MB'. The units are B, KB, MB and GB; GB "
        "is the largest and is used for everything above its boundary even when "
        "the number exceeds 1024. A negative count is meaningless and must raise "
        "ValueError."
    ),
    baseline_behavior=(
        "human_size always reports the raw count in bytes and never selects a "
        "larger unit, so a multi-megabyte count is printed as a long byte figure"
    ),
    target_behavior=(
        "human_size selects the largest 1024-based unit that keeps the value "
        "below 1024, printing bytes as whole numbers and scaled units with one "
        "decimal place, and raises ValueError for a negative count"
    ),
    success_criteria=(
        "a count below one kilobyte is reported in whole bytes",
        "the unit step is 1024 rather than 1000",
        "each unit is selected from its own boundary upwards",
        "scaled values are shown with exactly one decimal place",
        "gigabytes are used as the largest unit",
        "a negative count raises ValueError",
    ),
)

API_TASKS: tuple[ContractTask, ...] = (_TRUNCATE, _BYTESIZE)
