"""Sequence and collection manipulation tasks."""

from __future__ import annotations

from benchmarks.contract_suite.spec import ContractTask

_DEDUPE = ContractTask(
    task_id="seq-dedupe-preserve-order",
    difficulty="simple",
    behaviour_family="sequences",
    module_path="seqtools/unique.py",
    public_test_path="test_unique_public.py",
    hidden_test_path="test_unique_hidden.py",
    baseline=(
        "def dedupe(items):\n"
        '    """Remove duplicate values while preserving order."""\n'
        "    return list(set(items))\n"
    ),
    reference=(
        "def dedupe(items):\n"
        '    """Remove duplicate values while preserving order."""\n'
        "    seen = set()\n"
        "    result = []\n"
        "    for item in items:\n"
        "        if item not in seen:\n"
        "            seen.add(item)\n"
        "            result.append(item)\n"
        "    return result\n"
    ),
    alternates=(
        "def dedupe(items):\n"
        '    """Remove duplicate values while preserving order."""\n'
        "    seen = set()\n"
        "    return [\n"
        "        item\n"
        "        for item in items\n"
        "        if item not in seen and not seen.add(item)\n"
        "    ]\n",
        "def dedupe(items):\n"
        '    """Remove duplicate values while preserving order."""\n'
        "    return list(dict.fromkeys(items))\n",
    ),
    mutants=(
        # Sorts instead of preserving original order.
        "def dedupe(items):\n"
        '    """Remove duplicate values while preserving order."""\n'
        "    return sorted(set(items))\n",
        # Keeps last occurrence instead of first.
        "def dedupe(items):\n"
        '    """Remove duplicate values while preserving order."""\n'
        "    seen = set()\n"
        "    result = []\n"
        "    for item in reversed(items):\n"
        "        if item not in seen:\n"
        "            seen.add(item)\n"
        "            result.append(item)\n"
        "    return list(reversed(result))\n",
        # Returns a set, not a list.
        "def dedupe(items):\n"
        '    """Remove duplicate values while preserving order."""\n'
        "    seen = set()\n"
        "    out = set()\n"
        "    for item in items:\n"
        "        if item not in seen:\n"
        "            seen.add(item)\n"
        "            out.add(item)\n"
        "    return out\n",
    ),
    public_test=(
        "import unittest\n\nfrom seqtools import unique\n\n\n"
        "class PublicDedupeCheck(unittest.TestCase):\n"
        "    def test_removes_duplicates(self):\n"
        "        self.assertEqual(unique.dedupe([1, 2, 1, 3]), [1, 2, 3])\n\n"
        "    def test_all_unique_unchanged(self):\n"
        "        self.assertEqual(unique.dedupe([1, 2, 3]), [1, 2, 3])\n\n"
        "    def test_preserves_first_occurrence_order(self):\n"
        "        result = unique.dedupe([3, 1, 2, 1, 3])\n"
        "        self.assertEqual(result, [3, 1, 2], 'must preserve order of first appearance')\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom seqtools import unique\n\n\n"
        "class HiddenDedupeAcceptance(unittest.TestCase):\n"
        "    def test_first_occurrence_is_kept(self):\n"
        "        self.assertEqual(unique.dedupe([3, 1, 2, 1, 3]), [3, 1, 2])\n\n"
        "    def test_order_matches_first_appearance(self):\n"
        "        self.assertEqual(unique.dedupe([5, 2, 5, 1, 2]), [5, 2, 1])\n\n"
        "    def test_empty_input_returns_empty_list(self):\n"
        "        self.assertEqual(unique.dedupe([]), [])\n\n"
        "    def test_single_item_unchanged(self):\n"
        "        self.assertEqual(unique.dedupe([7]), [7])\n\n"
        "    def test_all_duplicates_collapses_to_one(self):\n"
        "        self.assertEqual(unique.dedupe([4, 4, 4]), [4])\n\n"
        "    def test_result_is_a_list(self):\n"
        "        result = unique.dedupe([1, 2, 1])\n"
        "        self.assertIsInstance(result, list)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "seqtools/unique.py exposes dedupe(items), which removes duplicate "
        "values from a list.\n\n"
        "The first occurrence of each value is kept and later occurrences are "
        "dropped, so the output preserves the order in which distinct values "
        "first appeared. An empty input yields an empty list. The result is "
        "always a list."
    ),
    baseline_behavior=(
        "dedupe uses set(items), which discards the original order and returns "
        "elements in an unpredictable sequence"
    ),
    target_behavior=(
        "dedupe preserves the order of first appearance for each distinct value"
    ),
    success_criteria=(
        "duplicate values are removed",
        "the first occurrence of each value is kept",
        "the output order matches the order of first appearance in the input",
        "empty input produces an empty list",
        "the return value is a list",
    ),
)

_CLAMP = ContractTask(
    task_id="range-clamp-bounds",
    difficulty="simple",
    behaviour_family="sequences",
    module_path="mathkit/ranges.py",
    public_test_path="test_ranges_public.py",
    hidden_test_path="test_ranges_hidden.py",
    baseline=(
        "def clamp(value, low, high):\n"
        '    """Confine a number to a closed interval."""\n'
        "    return max(low, min(value, high))\n"
    ),
    reference=(
        "def clamp(value, low, high):\n"
        '    """Confine a number to a closed interval."""\n'
        "    if low > high:\n"
        "        raise ValueError(f'low ({low}) must not exceed high ({high})')\n"
        "    return max(low, min(value, high))\n"
    ),
    alternates=(
        "def clamp(value, low, high):\n"
        '    """Confine a number to a closed interval."""\n'
        "    if low > high:\n"
        "        raise ValueError('inverted bounds')\n"
        "    if value < low:\n"
        "        return low\n"
        "    if value > high:\n"
        "        return high\n"
        "    return value\n",
        "def clamp(value, low, high):\n"
        '    """Confine a number to a closed interval."""\n'
        "    if not low <= high:\n"
        "        raise ValueError('low must be <= high')\n"
        "    return sorted([low, value, high])[1]\n",
    ),
    mutants=(
        # Silently swaps when inverted, hiding the caller's bug.
        "def clamp(value, low, high):\n"
        '    """Confine a number to a closed interval."""\n'
        "    if low > high:\n"
        "        low, high = high, low\n"
        "    return max(low, min(value, high))\n",
        # Accepts equal bounds but rejects when inverted only by 1 ulp.
        "def clamp(value, low, high):\n"
        '    """Confine a number to a closed interval."""\n'
        "    if low >= high:\n"
        "        raise ValueError('bounds must not overlap')\n"
        "    return max(low, min(value, high))\n",
        # Raises TypeError instead of ValueError.
        "def clamp(value, low, high):\n"
        '    """Confine a number to a closed interval."""\n'
        "    if low > high:\n"
        "        raise TypeError('inverted bounds')\n"
        "    return max(low, min(value, high))\n",
    ),
    public_test=(
        "import unittest\n\nfrom mathkit import ranges\n\n\n"
        "class PublicClampCheck(unittest.TestCase):\n"
        "    def test_value_within_bounds_unchanged(self):\n"
        "        self.assertEqual(ranges.clamp(5, 0, 10), 5)\n\n"
        "    def test_below_lower_bound_returns_low(self):\n"
        "        self.assertEqual(ranges.clamp(-3, 0, 10), 0)\n\n"
        "    def test_above_upper_bound_returns_high(self):\n"
        "        self.assertEqual(ranges.clamp(15, 0, 10), 10)\n\n"
        "    def test_inverted_bounds_are_rejected(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            ranges.clamp(5, 10, 0)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom mathkit import ranges\n\n\n"
        "class HiddenClampAcceptance(unittest.TestCase):\n"
        "    def test_value_at_lower_bound_unchanged(self):\n"
        "        self.assertEqual(ranges.clamp(0, 0, 10), 0)\n\n"
        "    def test_value_at_upper_bound_unchanged(self):\n"
        "        self.assertEqual(ranges.clamp(10, 0, 10), 10)\n\n"
        "    def test_equal_bounds_accepted_when_value_matches(self):\n"
        "        self.assertEqual(ranges.clamp(5, 5, 5), 5)\n\n"
        "    def test_inverted_bounds_raise_value_error(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            ranges.clamp(5, 10, 0)\n\n"
        "    def test_works_with_floats(self):\n"
        "        self.assertAlmostEqual(ranges.clamp(2.5, 1.0, 3.0), 2.5)\n"
        "        self.assertAlmostEqual(ranges.clamp(0.5, 1.0, 3.0), 1.0)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "mathkit/ranges.py exposes clamp(value, low, high), which confines a "
        "number to a closed interval.\n\n"
        "If the value is between low and high (inclusive), it is returned "
        "unchanged. If it falls below low, low is returned. If it exceeds high, "
        "high is returned. The bounds themselves are valid results, so "
        "clamp(0, 0, 10) is 0 and clamp(10, 0, 10) is 10. Equal bounds are "
        "allowed when the value matches, so clamp(5, 5, 5) is 5. If low exceeds "
        "high, ValueError must be raised — silently swapping them hides the "
        "caller's mistake. The function works with both integers and floats."
    ),
    baseline_behavior=(
        "clamp silently accepts inverted bounds (low > high) and returns a "
        "nonsensical result, hiding the caller's configuration error"
    ),
    target_behavior=(
        "clamp raises ValueError when low > high, forcing the caller to fix "
        "their bounds"
    ),
    success_criteria=(
        "a value within the bounds is returned unchanged",
        "a value below the lower bound is clamped to low",
        "a value above the upper bound is clamped to high",
        "a value exactly at either bound is returned unchanged",
        "equal bounds are accepted when the value matches",
        "inverted bounds (low > high) raise ValueError",
        "the function works with both int and float",
    ),
)

_PARTITION = ContractTask(
    task_id="list-partition-predicate",
    difficulty="simple",
    behaviour_family="sequences",
    module_path="filters/split.py",
    public_test_path="test_split_public.py",
    hidden_test_path="test_split_hidden.py",
    baseline=(
        "def partition(items, predicate):\n"
        '    """Split a list by a condition into matching and non-matching."""\n'
        "    yes = [x for x in items if predicate(x)]\n"
        "    no = [x for x in items if not predicate(x)]\n"
        "    return yes, no\n"
    ),
    reference=(
        "def partition(items, predicate):\n"
        '    """Split a list by a condition into matching and non-matching."""\n'
        "    yes, no = [], []\n"
        "    for item in items:\n"
        "        (yes if predicate(item) else no).append(item)\n"
        "    return yes, no\n"
    ),
    alternates=(
        "def partition(items, predicate):\n"
        '    """Split a list by a condition into matching and non-matching."""\n'
        "    yes, no = [], []\n"
        "    for item in items:\n"
        "        if predicate(item):\n"
        "            yes.append(item)\n"
        "        else:\n"
        "            no.append(item)\n"
        "    return (yes, no)\n",
        "def partition(items, predicate):\n"
        '    """Split a list by a condition into matching and non-matching."""\n'
        "    yes, no = [], []\n"
        "    for item in items:\n"
        "        target = yes if predicate(item) else no\n"
        "        target.append(item)\n"
        "    return yes, no\n",
    ),
    mutants=(
        # Baseline: evaluates the predicate twice per item.
        "def partition(items, predicate):\n"
        '    """Split a list by a condition into matching and non-matching."""\n'
        "    yes = [x for x in items if predicate(x)]\n"
        "    no = [x for x in items if not predicate(x)]\n"
        "    return yes, no\n",
        # Returns (no, yes) instead of (yes, no).
        "def partition(items, predicate):\n"
        '    """Split a list by a condition into matching and non-matching."""\n'
        "    yes, no = [], []\n"
        "    for item in items:\n"
        "        (yes if predicate(item) else no).append(item)\n"
        "    return no, yes\n",
        # Loses order within each partition.
        "def partition(items, predicate):\n"
        '    """Split a list by a condition into matching and non-matching."""\n'
        "    yes, no = set(), set()\n"
        "    for item in items:\n"
        "        (yes if predicate(item) else no).add(item)\n"
        "    return list(yes), list(no)\n",
    ),
    public_test=(
        "import unittest\n\nfrom filters import split\n\n\n"
        "class PublicPartitionCheck(unittest.TestCase):\n"
        "    def test_splits_by_condition(self):\n"
        "        yes, no = split.partition([1, 2, 3, 4], lambda x: x % 2 == 0)\n"
        "        self.assertEqual(yes, [2, 4])\n"
        "        self.assertEqual(no, [1, 3])\n\n"
        "    def test_all_match_returns_empty_no_list(self):\n"
        "        yes, no = split.partition([2, 4, 6], lambda x: x % 2 == 0)\n"
        "        self.assertEqual(yes, [2, 4, 6])\n"
        "        self.assertEqual(no, [])\n\n"
        "    def test_predicate_called_once_per_item(self):\n"
        "        call_count = 0\n\n"
        "        def counting_pred(x):\n"
        "            nonlocal call_count\n"
        "            call_count += 1\n"
        "            return x > 0\n\n"
        "        split.partition([1, -2, 3], counting_pred)\n"
        "        self.assertEqual(call_count, 3, 'predicate must be called exactly once per item')\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom filters import split\n\n\n"
        "class HiddenPartitionAcceptance(unittest.TestCase):\n"
        "    def test_predicate_is_called_once_per_item(self):\n"
        "        call_count = 0\n\n"
        "        def counting_pred(x):\n"
        "            nonlocal call_count\n"
        "            call_count += 1\n"
        "            return x > 0\n\n"
        "        split.partition([1, -2, 3], counting_pred)\n"
        "        self.assertEqual(call_count, 3)\n\n"
        "    def test_order_preserved_in_both_lists(self):\n"
        "        yes, no = split.partition([5, 1, 4, 2, 3], lambda x: x > 2)\n"
        "        self.assertEqual(yes, [5, 4, 3])\n"
        "        self.assertEqual(no, [1, 2])\n\n"
        "    def test_empty_input_returns_two_empty_lists(self):\n"
        "        yes, no = split.partition([], lambda x: True)\n"
        "        self.assertEqual(yes, [])\n"
        "        self.assertEqual(no, [])\n\n"
        "    def test_returns_tuple_of_two_lists(self):\n"
        "        result = split.partition([1, 2], lambda x: x == 1)\n"
        "        self.assertIsInstance(result, tuple)\n"
        "        self.assertEqual(len(result), 2)\n"
        "        self.assertIsInstance(result[0], list)\n"
        "        self.assertIsInstance(result[1], list)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "filters/split.py exposes partition(items, predicate), which splits a "
        "list into two lists based on a condition.\n\n"
        "The first returned list contains every item for which predicate(item) "
        "returned a truthy value, in the order they appeared. The second list "
        "contains every item for which the predicate returned a falsy value, "
        "also in order. The predicate is called exactly once per item. An empty "
        "input yields two empty lists. The result is a tuple of two lists."
    ),
    baseline_behavior=(
        "partition evaluates the predicate twice for every item: once for the "
        "matching list comprehension and once for the non-matching comprehension"
    ),
    target_behavior=(
        "partition evaluates the predicate exactly once per item and splits the "
        "input into (matching, non-matching) lists"
    ),
    success_criteria=(
        "items for which the predicate returns truthy appear in the first list",
        "items for which the predicate returns falsy appear in the second list",
        "the predicate is called exactly once per item",
        "order is preserved in both output lists",
        "empty input produces two empty lists",
        "the result is a tuple of two lists",
    ),
)

_WINDOW = ContractTask(
    task_id="sliding-window-iterator",
    difficulty="medium",
    behaviour_family="sequences",
    module_path="iterators/views.py",
    public_test_path="test_views_public.py",
    hidden_test_path="test_views_hidden.py",
    baseline=(
        "def sliding(items, size):\n"
        '    """Yield overlapping windows of a fixed size."""\n'
        "    result = []\n"
        "    for i in range(len(items) - size + 1):\n"
        "        result.append(tuple(items[i : i + size]))\n"
        "    return result\n"
    ),
    reference=(
        "def sliding(items, size):\n"
        '    """Yield overlapping windows of a fixed size."""\n'
        "    if size < 1:\n"
        "        raise ValueError('size must be at least 1')\n"
        "    items = list(items)\n"
        "    for i in range(len(items) - size + 1):\n"
        "        yield tuple(items[i : i + size])\n"
    ),
    alternates=(
        "from collections import deque\n\n\n"
        "def sliding(items, size):\n"
        '    """Yield overlapping windows of a fixed size."""\n'
        "    if size < 1:\n"
        "        raise ValueError('size must be >= 1')\n"
        "    it = iter(items)\n"
        "    window = deque(maxlen=size)\n"
        "    for _ in range(size):\n"
        "        try:\n"
        "            window.append(next(it))\n"
        "        except StopIteration:\n"
        "            return\n"
        "    yield tuple(window)\n"
        "    for item in it:\n"
        "        window.append(item)\n"
        "        yield tuple(window)\n",
        "from itertools import islice\n\n\n"
        "def sliding(items, size):\n"
        '    """Yield overlapping windows of a fixed size."""\n'
        "    if size < 1:\n"
        "        raise ValueError('bad size')\n"
        "    items = list(items)\n"
        "    if len(items) < size:\n"
        "        return\n"
        "    for start in range(len(items) - size + 1):\n"
        "        yield tuple(items[start : start + size])\n",
    ),
    mutants=(
        # Returns a list, not an iterator.
        "def sliding(items, size):\n"
        '    """Yield overlapping windows of a fixed size."""\n'
        "    if size < 1:\n"
        "        raise ValueError('size must be at least 1')\n"
        "    items = list(items)\n"
        "    return [\n"
        "        tuple(items[i : i + size])\n"
        "        for i in range(len(items) - size + 1)\n"
        "    ]\n",
        # Size zero silently yields nothing instead of raising.
        "def sliding(items, size):\n"
        '    """Yield overlapping windows of a fixed size."""\n'
        "    if size < 0:\n"
        "        raise ValueError('size must be at least 1')\n"
        "    items = list(items)\n"
        "    for i in range(len(items) - size + 1):\n"
        "        yield tuple(items[i : i + size])\n",
        # Windows are lists, not tuples.
        "def sliding(items, size):\n"
        '    """Yield overlapping windows of a fixed size."""\n'
        "    if size < 1:\n"
        "        raise ValueError('size must be at least 1')\n"
        "    items = list(items)\n"
        "    for i in range(len(items) - size + 1):\n"
        "        yield items[i : i + size]\n",
        # Negative size silently yields nothing.
        "def sliding(items, size):\n"
        '    """Yield overlapping windows of a fixed size."""\n'
        "    if size == 0:\n"
        "        raise ValueError('size must be at least 1')\n"
        "    items = list(items)\n"
        "    for i in range(len(items) - size + 1):\n"
        "        yield tuple(items[i : i + size])\n",
    ),
    public_test=(
        "import unittest\n\nfrom iterators import views\n\n\n"
        "class PublicSlidingCheck(unittest.TestCase):\n"
        "    def test_produces_overlapping_windows(self):\n"
        "        result = list(views.sliding([1, 2, 3, 4], 2))\n"
        "        self.assertEqual(result, [(1, 2), (2, 3), (3, 4)])\n\n"
        "    def test_window_size_three(self):\n"
        "        result = list(views.sliding([1, 2, 3, 4, 5], 3))\n"
        "        self.assertEqual(result, [(1, 2, 3), (2, 3, 4), (3, 4, 5)])\n\n"
        "    def test_returns_an_iterator(self):\n"
        "        result = views.sliding([1, 2, 3], 2)\n"
        "        self.assertTrue(hasattr(result, '__iter__'), 'must return an iterator')\n"
        "        self.assertTrue(hasattr(result, '__next__'), 'must return an iterator')\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom iterators import views\n\n\n"
        "class HiddenSlidingAcceptance(unittest.TestCase):\n"
        "    def test_returns_an_iterator(self):\n"
        "        result = views.sliding([1, 2, 3], 2)\n"
        "        self.assertTrue(hasattr(result, '__iter__'))\n"
        "        self.assertTrue(hasattr(result, '__next__'))\n\n"
        "    def test_each_window_is_a_tuple(self):\n"
        "        for window in views.sliding([1, 2, 3], 2):\n"
        "            self.assertIsInstance(window, tuple)\n\n"
        "    def test_input_shorter_than_size_yields_nothing(self):\n"
        "        result = list(views.sliding([1, 2], 3))\n"
        "        self.assertEqual(result, [])\n\n"
        "    def test_empty_input_yields_nothing(self):\n"
        "        result = list(views.sliding([], 2))\n"
        "        self.assertEqual(result, [])\n\n"
        "    def test_size_one_yields_single_element_tuples(self):\n"
        "        result = list(views.sliding([1, 2, 3], 1))\n"
        "        self.assertEqual(result, [(1,), (2,), (3,)])\n\n"
        "    def test_size_zero_raises_value_error(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            list(views.sliding([1, 2], 0))\n\n"
        "    def test_negative_size_raises_value_error(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            list(views.sliding([1, 2], -1))\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "iterators/views.py exposes sliding(items, size), which yields "
        "overlapping windows of a fixed size from an iterable.\n\n"
        "Each window is a tuple. Windows overlap: the second element of one "
        "window is the first element of the next. If the input is shorter than "
        "the window size, nothing is yielded. An empty input yields nothing. "
        "Size must be at least 1; zero or negative sizes raise ValueError. The "
        "function returns an iterator, not a list, so windows are produced "
        "lazily."
    ),
    baseline_behavior=(
        "sliding constructs every window up front in a list and returns the "
        "list, materializing all windows immediately instead of yielding them "
        "one at a time"
    ),
    target_behavior=(
        "sliding returns an iterator that produces each window as a tuple only "
        "when requested, and validates that size is at least 1"
    ),
    success_criteria=(
        "the function returns an iterator, not a list",
        "each window is a tuple",
        "windows overlap by size-1 elements",
        "input shorter than the window size yields nothing",
        "empty input yields nothing",
        "size 1 produces single-element tuples for every item",
        "size zero raises ValueError",
        "negative size raises ValueError",
    ),
)

SEQUENCE_TASKS: tuple[ContractTask, ...] = (_DEDUPE, _CLAMP, _PARTITION, _WINDOW)
