"""File path manipulation and validation tasks."""

from __future__ import annotations

from benchmarks.contract_suite.spec import ContractTask

_NORMALIZE = ContractTask(
    task_id="path-normalize-separators",
    difficulty="simple",
    behaviour_family="filesystem",
    module_path="pathkit/normalize.py",
    public_test_path="test_normalize_public.py",
    hidden_test_path="test_normalize_hidden.py",
    baseline=(
        "def normalize_path(path: str) -> str:\n"
        '    """Normalize a file path by resolving . and .. components."""\n'
        "    return path.replace('//', '/')\n"
    ),
    reference=(
        "def normalize_path(path: str) -> str:\n"
        '    """Normalize a file path by resolving . and .. components."""\n'
        "    if not path:\n"
        "        return '.'\n"
        "    is_absolute = path.startswith('/')\n"
        "    parts = path.split('/')\n"
        "    stack = []\n"
        "    for part in parts:\n"
        "        if part == '..':\n"
        "            if stack and stack[-1] != '..':\n"
        "                stack.pop()\n"
        "            elif not is_absolute:  # leading .. only kept for relative paths\n"
        "                stack.append('..')\n"
        "            # else: absolute path, at root — silently drop the ..\n"
        "        elif part and part != '.':\n"
        "            stack.append(part)\n"
        "    result = '/'.join(stack)\n"
        "    if is_absolute:\n"
        "        return '/' + result if result else '/'\n"
        "    return result if result else '.'\n"
    ),
    alternates=(
        # Iterative with explicit root tracking.
        "def normalize_path(path: str) -> str:\n"
        '    """Normalize a file path by resolving . and .. components."""\n'
        "    if not path:\n"
        "        return '.'\n"
        "    absolute = path.startswith('/')\n"
        "    segments = [s for s in path.split('/') if s and s != '.']\n"
        "    resolved = []\n"
        "    for seg in segments:\n"
        "        if seg == '..':\n"
        "            if resolved and resolved[-1] != '..':\n"
        "                resolved.pop()\n"
        "            elif not absolute:\n"
        "                resolved.append('..')\n"
        "        else:\n"
        "            resolved.append(seg)\n"
        "    if absolute:\n"
        "        return '/' + '/'.join(resolved)\n"
        "    return '/'.join(resolved) if resolved else '.'\n",
        # Two-pass: filter then resolve.
        "def normalize_path(path: str) -> str:\n"
        '    """Normalize a file path by resolving . and .. components."""\n'
        "    if not path:\n"
        "        return '.'\n"
        "    is_abs = path.startswith('/')\n"
        "    cleaned = [p for p in path.split('/') if p and p != '.']\n"
        "    stack = []\n"
        "    for item in cleaned:\n"
        "        if item == '..':\n"
        "            if stack and stack[-1] != '..':\n"
        "                stack.pop()\n"
        "            elif not is_abs:\n"
        "                stack.append('..')\n"
        "        else:\n"
        "            stack.append(item)\n"
        "    joined = '/'.join(stack)\n"
        "    if is_abs:\n"
        "        return '/' + joined if joined else '/'\n"
        "    return joined if joined else '.'\n",
    ),
    mutants=(
        # Does not resolve .. at all.
        "def normalize_path(path: str) -> str:\n"
        '    """Normalize a file path by resolving . and .. components."""\n'
        "    if not path:\n"
        "        return '.'\n"
        "    parts = [p for p in path.split('/') if p and p != '.']\n"
        "    if path.startswith('/'):\n"
        "        return '/' + '/'.join(parts)\n"
        "    return '/'.join(parts) if parts else '.'\n",
        # .. at the root of an absolute path removes the root.
        "def normalize_path(path: str) -> str:\n"
        '    """Normalize a file path by resolving . and .. components."""\n'
        "    if not path:\n"
        "        return '.'\n"
        "    parts = path.split('/')\n"
        "    stack = []\n"
        "    for part in parts:\n"
        "        if part == '..' and stack:\n"
        "            stack.pop()\n"
        "        elif part and part != '.':\n"
        "            stack.append(part)\n"
        "    result = '/'.join(stack)\n"
        "    if path.startswith('/'):\n"
        "        return '/' + result if result else '/'\n"
        "    return result if result else '.'\n",
        # Empty path returns empty string instead of '.'.
        "def normalize_path(path: str) -> str:\n"
        '    """Normalize a file path by resolving . and .. components."""\n'
        "    if not path:\n"
        "        return ''\n"
        "    is_absolute = path.startswith('/')\n"
        "    parts = path.split('/')\n"
        "    stack = []\n"
        "    for part in parts:\n"
        "        if part == '..' and stack and stack[-1] != '..':\n"
        "            stack.pop()\n"
        "        elif part == '..' and not stack and not is_absolute:\n"
        "            stack.append('..')\n"
        "        elif part and part != '.':\n"
        "            stack.append(part)\n"
        "    result = '/'.join(stack)\n"
        "    if is_absolute:\n"
        "        return '/' + result if result else '/'\n"
        "    return result\n",
    ),
    public_test=(
        "import unittest\n\nfrom pathkit import normalize\n\n\n"
        "class PublicNormalizeCheck(unittest.TestCase):\n"
        "    def test_removes_single_dot_components(self):\n"
        "        self.assertEqual(normalize.normalize_path('a/./b'), 'a/b')\n\n"
        "    def test_resolves_double_dot_in_middle(self):\n"
        "        self.assertEqual(normalize.normalize_path('a/b/../c'), 'a/c')\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom pathkit import normalize\n\n\n"
        "class HiddenNormalizeAcceptance(unittest.TestCase):\n"
        "    def test_single_dots_are_removed(self):\n"
        "        self.assertEqual(normalize.normalize_path('./a/./b'), 'a/b')\n"
        "        self.assertEqual(normalize.normalize_path('a/.'), 'a')\n\n"
        "    def test_double_dot_removes_preceding_segment(self):\n"
        "        self.assertEqual(normalize.normalize_path('a/b/../c'), 'a/c')\n"
        "        self.assertEqual(normalize.normalize_path('a/b/c/..'), 'a/b')\n\n"
        "    def test_leading_double_dots_are_kept_for_relative_paths(self):\n"
        "        self.assertEqual(normalize.normalize_path('../a'), '../a')\n"
        "        self.assertEqual(normalize.normalize_path('../../a/b'), '../../a/b')\n\n"
        "    def test_double_dot_at_root_of_absolute_path_is_ignored(self):\n"
        "        self.assertEqual(normalize.normalize_path('/../a'), '/a')\n"
        "        self.assertEqual(normalize.normalize_path('/../../a'), '/a')\n\n"
        "    def test_absolute_path_is_preserved(self):\n"
        "        self.assertEqual(normalize.normalize_path('/a/b'), '/a/b')\n\n"
        "    def test_empty_path_returns_dot(self):\n"
        "        self.assertEqual(normalize.normalize_path(''), '.')\n\n"
        "    def test_path_that_resolves_to_nothing_returns_dot(self):\n"
        "        self.assertEqual(normalize.normalize_path('.'), '.')\n"
        "        self.assertEqual(normalize.normalize_path('./././.'), '.')\n\n"
        "    def test_absolute_root_is_preserved(self):\n"
        "        self.assertEqual(normalize.normalize_path('/'), '/')\n"
        "        self.assertEqual(normalize.normalize_path('/.'), '/')\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "pathkit/normalize.py exposes normalize_path(path), which normalizes a "
        "file path by resolving '.' and '..' components.\n\n"
        "A '.' component is removed from the path. A '..' component removes the "
        "preceding segment unless doing so would move above the root of an "
        "absolute path, in which case the '..' is ignored. Leading '..' segments "
        "in a relative path are kept, allowing the caller to express 'up from "
        "here'. An empty path or a path that resolves to nothing returns '.', "
        "representing the current directory. Absolute paths retain their leading "
        "slash, and the root '/' is never removed."
    ),
    baseline_behavior=(
        "normalize_path only collapses duplicate slashes and ignores '.' and '..'"
    ),
    target_behavior=(
        "normalize_path resolves '.' and '..' according to filesystem semantics, "
        "preserving absolute/relative distinction and never moving above the root"
    ),
    success_criteria=(
        "single dots are removed",
        "double dots remove the preceding segment",
        "leading double dots are kept for relative paths",
        "double dots at the root of an absolute path are ignored",
        "absolute paths retain their leading slash",
        "empty input returns '.'",
        "a path that resolves to nothing returns '.'",
        "the absolute root '/' is preserved",
    ),
)

_SAFE = ContractTask(
    task_id="path-safe-join-traversal",
    difficulty="medium",
    behaviour_family="filesystem",
    module_path="pathkit/safe_join.py",
    public_test_path="test_safe_join_public.py",
    hidden_test_path="test_safe_join_hidden.py",
    baseline=(
        "def safe_join(base: str, *parts: str) -> str:\n"
        '    """Join path components, rejecting attempts to escape base."""\n'
        "    return '/'.join([base] + list(parts))\n"
    ),
    reference=(
        "import os\n\n\n"
        "def safe_join(base: str, *parts: str) -> str:\n"
        '    """Join path components, rejecting attempts to escape base."""\n'
        "    if not base:\n"
        "        raise ValueError('base must not be empty')\n"
        "    candidate = os.path.join(base, *parts)\n"
        "    candidate = os.path.normpath(candidate)\n"
        "    base_norm = os.path.normpath(base) + os.sep\n"
        "    # Exact match or proper prefix with separator boundary.\n"
        "    if candidate == os.path.normpath(base):\n"
        "        return candidate\n"
        "    if not candidate.startswith(base_norm):\n"
        "        raise ValueError('path escapes base directory')\n"
        "    return candidate\n"
    ),
    alternates=(
        # Manual .. resolution instead of os.path.normpath.
        "import os\n\n\n"
        "def _normalize(path: str) -> str:\n"
        "    is_absolute = path.startswith(os.sep)\n"
        "    parts = path.split(os.sep)\n"
        "    stack = []\n"
        "    for p in parts:\n"
        "        if p == '..' and stack:\n"
        "            stack.pop()\n"
        "        elif p and p != '.':\n"
        "            stack.append(p)\n"
        "    result = os.sep.join(stack) if stack else '.'\n"
        "    return os.sep + result if is_absolute and result != '.' else result\n\n\n"
        "def safe_join(base: str, *parts: str) -> str:\n"
        '    """Join path components, rejecting attempts to escape base."""\n'
        "    if not base:\n"
        "        raise ValueError('base must not be empty')\n"
        "    candidate = _normalize(os.path.join(base, *parts))\n"
        "    base_norm = _normalize(base)\n"
        "    if candidate == base_norm:\n"
        "        return candidate\n"
        "    if not candidate.startswith(base_norm + os.sep):\n"
        "        raise ValueError('path escapes base directory')\n"
        "    return candidate\n",
        # Using os.path.realpath for normalization.
        "import os\n\n\n"
        "def safe_join(base: str, *parts: str) -> str:\n"
        '    """Join path components, rejecting attempts to escape base."""\n'
        "    if not base:\n"
        "        raise ValueError('base must not be empty')\n"
        "    joined = os.path.join(base, *parts)\n"
        "    candidate = os.path.normpath(joined)\n"
        "    base_abs = os.path.normpath(base)\n"
        "    # Check for exact match or proper subdirectory.\n"
        "    if candidate == base_abs:\n"
        "        return candidate\n"
        "    prefix_with_sep = base_abs + os.sep\n"
        "    if not candidate.startswith(prefix_with_sep):\n"
        "        raise ValueError('path escapes base directory')\n"
        "    return candidate\n",
    ),
    mutants=(
        # Allows escaping via .. in parts.
        "import os\n\n\n"
        "def safe_join(base: str, *parts: str) -> str:\n"
        '    """Join path components, rejecting attempts to escape base."""\n'
        "    if not base:\n"
        "        raise ValueError('base must not be empty')\n"
        "    return os.path.join(base, *parts)\n",
        # Rejects the base itself as a valid result.
        "import os\n\n\n"
        "def safe_join(base: str, *parts: str) -> str:\n"
        '    """Join path components, rejecting attempts to escape base."""\n'
        "    if not base:\n"
        "        raise ValueError('base must not be empty')\n"
        "    candidate = os.path.normpath(os.path.join(base, *parts))\n"
        "    base_norm = os.path.normpath(base) + os.sep\n"
        "    if not candidate.startswith(base_norm):\n"
        "        raise ValueError('path escapes base directory')\n"
        "    return candidate\n",
        # Prefix check without separator allows sibling escape.
        "import os\n\n\n"
        "def safe_join(base: str, *parts: str) -> str:\n"
        '    """Join path components, rejecting attempts to escape base."""\n'
        "    if not base:\n"
        "        raise ValueError('base must not be empty')\n"
        "    candidate = os.path.normpath(os.path.join(base, *parts))\n"
        "    base_norm = os.path.normpath(base)\n"
        "    if candidate == base_norm:\n"
        "        return candidate\n"
        "    if not candidate.startswith(base_norm):\n"
        "        raise ValueError('path escapes base directory')\n"
        "    return candidate\n",
    ),
    public_test=(
        "import unittest\n\nfrom pathkit import safe_join\n\n\n"
        "class PublicSafeJoinCheck(unittest.TestCase):\n"
        "    def test_normal_subpath_is_joined(self):\n"
        "        result = safe_join.safe_join('/data', 'subdir', 'file.txt')\n"
        "        self.assertTrue(result.startswith('/data'))\n\n"
        "    def test_traversal_attempt_raises_value_error(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            safe_join.safe_join('/data', '..', 'etc', 'passwd')\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import os\n"
        "import unittest\n\nfrom pathkit import safe_join\n\n\n"
        "class HiddenSafeJoinAcceptance(unittest.TestCase):\n"
        "    def test_normal_join_succeeds(self):\n"
        "        result = safe_join.safe_join('/data', 'subdir', 'file.txt')\n"
        "        expected = os.path.normpath('/data/subdir/file.txt')\n"
        "        self.assertEqual(result, expected)\n\n"
        "    def test_simple_traversal_is_rejected(self):\n"
        "        with self.assertRaises(ValueError) as ctx:\n"
        "            safe_join.safe_join('/data', '..', 'etc')\n"
        "        self.assertIn('escape', str(ctx.exception).lower())\n\n"
        "    def test_nested_traversal_is_rejected(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            safe_join.safe_join('/data/uploads', '../../etc')\n\n"
        "    def test_sibling_directory_is_rejected(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            safe_join.safe_join('/data', '../data_sibling', 'file')\n\n"
        "    def test_prefix_name_collision_is_rejected(self):\n"
        "        # /data vs /data_other: prefix match but not a subdirectory.\n"
        "        with self.assertRaises(ValueError):\n"
        "            safe_join.safe_join('/data', '../data_other', 'file')\n\n"
        "    def test_joining_nothing_returns_base(self):\n"
        "        result = safe_join.safe_join('/data')\n"
        "        self.assertEqual(result, os.path.normpath('/data'))\n\n"
        "    def test_relative_base_is_allowed(self):\n"
        "        result = safe_join.safe_join('data', 'sub', 'file.txt')\n"
        "        self.assertEqual(result, os.path.normpath('data/sub/file.txt'))\n\n"
        "    def test_relative_traversal_is_rejected(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            safe_join.safe_join('data', '..', 'other')\n\n"
        "    def test_empty_base_raises_value_error(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            safe_join.safe_join('', 'file')\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "pathkit/safe_join.py exposes safe_join(base, *parts), which joins path "
        "components while preventing directory traversal attacks.\n\n"
        "The function joins base and any number of parts into a normalized path. "
        "If the result would escape the base directory—via '..' components or "
        "any other means—a ValueError is raised with a message mentioning "
        "'escape'. A sibling directory or a directory whose name merely starts "
        "with the base name is considered an escape. Joining zero parts returns "
        "the normalized base itself. Both absolute and relative base paths are "
        "supported. An empty base is invalid and must raise ValueError."
    ),
    baseline_behavior=(
        "safe_join concatenates paths with '/' without normalizing or validating, "
        "allowing '..' to escape the base"
    ),
    target_behavior=(
        "safe_join normalizes the result and raises ValueError when any attempt "
        "to escape the base directory is detected"
    ),
    success_criteria=(
        "normal subpaths are joined correctly",
        "simple traversal attempts with '..' are rejected",
        "nested traversal via multiple '..' is rejected",
        "attempts to reach sibling directories are rejected",
        "directories with names that are prefixes of the base are rejected",
        "joining zero parts returns the base itself",
        "relative base paths are supported",
        "relative traversal attempts are rejected",
        "an empty base raises ValueError",
    ),
)

FILESYSTEM_TASKS: tuple[ContractTask, ...] = (_NORMALIZE, _SAFE)
