"""CLI behaviour and backward-compatibility tasks."""

from __future__ import annotations

from benchmarks.contract_suite.spec import ContractTask

_FLAGS = ContractTask(
    task_id="cli-flag-terminator-and-values",
    difficulty="medium",
    behaviour_family="cli-behaviour",
    module_path="entrypoint/flags.py",
    public_test_path="test_flags_public.py",
    hidden_test_path="test_flags_hidden.py",
    baseline=(
        "def parse_args(argv):\n"
        '    """Split command line arguments into options and positionals."""\n'
        "    options = {}\n"
        "    positionals = []\n"
        "    for item in argv:\n"
        "        if item.startswith('--'):\n"
        "            name, _, value = item[2:].partition('=')\n"
        "            options[name] = value\n"
        "        else:\n"
        "            positionals.append(item)\n"
        "    return options, positionals\n"
    ),
    reference=(
        "def parse_args(argv):\n"
        '    """Split command line arguments into options and positionals."""\n'
        "    options = {}\n"
        "    positionals = []\n"
        "    items = list(argv)\n"
        "    index = 0\n"
        "    while index < len(items):\n"
        "        item = items[index]\n"
        "        if item == '--':\n"
        "            positionals.extend(items[index + 1 :])\n"
        "            break\n"
        "        if item.startswith('--') and len(item) > 2:\n"
        "            name, separator, value = item[2:].partition('=')\n"
        "            if separator:\n"
        "                options[name] = value\n"
        "            elif index + 1 < len(items) and not items[index + 1].startswith('-'):\n"
        "                options[name] = items[index + 1]\n"
        "                index += 1\n"
        "            else:\n"
        "                options[name] = True\n"
        "        else:\n"
        "            positionals.append(item)\n"
        "        index += 1\n"
        "    return options, positionals\n"
    ),
    alternates=(
        "def parse_args(argv):\n"
        '    """Split command line arguments into options and positionals."""\n'
        "    options = {}\n"
        "    positionals = []\n"
        "    pending = list(argv)\n"
        "    while pending:\n"
        "        item = pending.pop(0)\n"
        "        if item == '--':\n"
        "            positionals.extend(pending)\n"
        "            pending = []\n"
        "            continue\n"
        "        if not item.startswith('--') or item == '--':\n"
        "            positionals.append(item)\n"
        "            continue\n"
        "        body = item[2:]\n"
        "        if not body:\n"
        "            positionals.append(item)\n"
        "            continue\n"
        "        if '=' in body:\n"
        "            name, _, value = body.partition('=')\n"
        "            options[name] = value\n"
        "            continue\n"
        "        if pending and not pending[0].startswith('-'):\n"
        "            options[body] = pending.pop(0)\n"
        "        else:\n"
        "            options[body] = True\n"
        "    return options, positionals\n",
        "def _is_option(token):\n"
        "    return token.startswith('--') and len(token) > 2\n\n\n"
        "def parse_args(argv):\n"
        '    """Split command line arguments into options and positionals."""\n'
        "    tokens = list(argv)\n"
        "    options = {}\n"
        "    positionals = []\n"
        "    cursor = 0\n"
        "    total = len(tokens)\n"
        "    while cursor < total:\n"
        "        token = tokens[cursor]\n"
        "        if token == '--':\n"
        "            for remaining in tokens[cursor + 1 :]:\n"
        "                positionals.append(remaining)\n"
        "            return options, positionals\n"
        "        if not _is_option(token):\n"
        "            positionals.append(token)\n"
        "            cursor += 1\n"
        "            continue\n"
        "        body = token[2:]\n"
        "        equals = body.find('=')\n"
        "        if equals >= 0:\n"
        "            options[body[:equals]] = body[equals + 1 :]\n"
        "            cursor += 1\n"
        "            continue\n"
        "        following = tokens[cursor + 1] if cursor + 1 < total else None\n"
        "        if following is not None and not following.startswith('-'):\n"
        "            options[body] = following\n"
        "            cursor += 2\n"
        "        else:\n"
        "            options[body] = True\n"
        "            cursor += 1\n"
        "    return options, positionals\n",
    ),
    mutants=(
        # No terminator handling: options after '--' are still parsed.
        "def parse_args(argv):\n"
        '    """Split command line arguments into options and positionals."""\n'
        "    options = {}\n"
        "    positionals = []\n"
        "    items = list(argv)\n"
        "    index = 0\n"
        "    while index < len(items):\n"
        "        item = items[index]\n"
        "        if item.startswith('--') and len(item) > 2:\n"
        "            name, separator, value = item[2:].partition('=')\n"
        "            if separator:\n"
        "                options[name] = value\n"
        "            elif index + 1 < len(items) and not items[index + 1].startswith('-'):\n"
        "                options[name] = items[index + 1]\n"
        "                index += 1\n"
        "            else:\n"
        "                options[name] = True\n"
        "        else:\n"
        "            positionals.append(item)\n"
        "        index += 1\n"
        "    return options, positionals\n",
        # A bare flag becomes the empty string rather than True.
        "def parse_args(argv):\n"
        '    """Split command line arguments into options and positionals."""\n'
        "    options = {}\n"
        "    positionals = []\n"
        "    items = list(argv)\n"
        "    index = 0\n"
        "    while index < len(items):\n"
        "        item = items[index]\n"
        "        if item == '--':\n"
        "            positionals.extend(items[index + 1 :])\n"
        "            break\n"
        "        if item.startswith('--') and len(item) > 2:\n"
        "            name, separator, value = item[2:].partition('=')\n"
        "            if separator:\n"
        "                options[name] = value\n"
        "            elif index + 1 < len(items) and not items[index + 1].startswith('-'):\n"
        "                options[name] = items[index + 1]\n"
        "                index += 1\n"
        "            else:\n"
        "                options[name] = ''\n"
        "        else:\n"
        "            positionals.append(item)\n"
        "        index += 1\n"
        "    return options, positionals\n",
        # A following option is swallowed as the previous flag's value.
        "def parse_args(argv):\n"
        '    """Split command line arguments into options and positionals."""\n'
        "    options = {}\n"
        "    positionals = []\n"
        "    items = list(argv)\n"
        "    index = 0\n"
        "    while index < len(items):\n"
        "        item = items[index]\n"
        "        if item == '--':\n"
        "            positionals.extend(items[index + 1 :])\n"
        "            break\n"
        "        if item.startswith('--') and len(item) > 2:\n"
        "            name, separator, value = item[2:].partition('=')\n"
        "            if separator:\n"
        "                options[name] = value\n"
        "            elif index + 1 < len(items):\n"
        "                options[name] = items[index + 1]\n"
        "                index += 1\n"
        "            else:\n"
        "                options[name] = True\n"
        "        else:\n"
        "            positionals.append(item)\n"
        "        index += 1\n"
        "    return options, positionals\n",
        # An explicitly empty value is turned into True.
        "def parse_args(argv):\n"
        '    """Split command line arguments into options and positionals."""\n'
        "    options = {}\n"
        "    positionals = []\n"
        "    items = list(argv)\n"
        "    index = 0\n"
        "    while index < len(items):\n"
        "        item = items[index]\n"
        "        if item == '--':\n"
        "            positionals.extend(items[index + 1 :])\n"
        "            break\n"
        "        if item.startswith('--') and len(item) > 2:\n"
        "            name, _, value = item[2:].partition('=')\n"
        "            if value:\n"
        "                options[name] = value\n"
        "            elif index + 1 < len(items) and not items[index + 1].startswith('-'):\n"
        "                options[name] = items[index + 1]\n"
        "                index += 1\n"
        "            else:\n"
        "                options[name] = True\n"
        "        else:\n"
        "            positionals.append(item)\n"
        "        index += 1\n"
        "    return options, positionals\n",
    ),
    public_test=(
        "import unittest\n\nfrom entrypoint import flags\n\n\n"
        "class PublicFlagsCheck(unittest.TestCase):\n"
        "    def test_inline_value(self):\n"
        "        options, positionals = flags.parse_args(['--name=value'])\n"
        "        self.assertEqual(options, {'name': 'value'})\n"
        "        self.assertEqual(positionals, [])\n\n"
        "    def test_positional_argument(self):\n"
        "        options, positionals = flags.parse_args(['file.txt'])\n"
        "        self.assertEqual(options, {})\n"
        "        self.assertEqual(positionals, ['file.txt'])\n\n"
        "    def test_bare_flag_is_true(self):\n"
        "        options, _ = flags.parse_args(['--verbose'])\n"
        "        self.assertIs(options.get('verbose'), True)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom entrypoint import flags\n\n\n"
        "class HiddenFlagsAcceptance(unittest.TestCase):\n"
        "    def test_bare_flag_is_true(self):\n"
        "        options, positionals = flags.parse_args(['--verbose'])\n"
        "        self.assertIs(options['verbose'], True)\n"
        "        self.assertEqual(positionals, [])\n\n"
        "    def test_separate_value_is_consumed(self):\n"
        "        options, positionals = flags.parse_args(['--out', 'file.txt'])\n"
        "        self.assertEqual(options, {'out': 'file.txt'})\n"
        "        self.assertEqual(positionals, [])\n\n"
        "    def test_inline_empty_value_stays_empty(self):\n"
        "        options, _ = flags.parse_args(['--name='])\n"
        "        self.assertEqual(options['name'], '')\n\n"
        "    def test_flag_followed_by_another_flag_is_true(self):\n"
        "        options, _ = flags.parse_args(['--verbose', '--debug'])\n"
        "        self.assertIs(options['verbose'], True)\n"
        "        self.assertIs(options['debug'], True)\n\n"
        "    def test_terminator_sends_everything_after_it_to_positionals(self):\n"
        "        options, positionals = flags.parse_args(\n"
        "            ['--out', 'a.txt', '--', '--not-a-flag', 'b.txt']\n"
        "        )\n"
        "        self.assertEqual(options, {'out': 'a.txt'})\n"
        "        self.assertEqual(positionals, ['--not-a-flag', 'b.txt'])\n\n"
        "    def test_terminator_alone_yields_no_positionals(self):\n"
        "        options, positionals = flags.parse_args(['--'])\n"
        "        self.assertEqual(options, {})\n"
        "        self.assertEqual(positionals, [])\n\n"
        "    def test_empty_argument_list(self):\n"
        "        self.assertEqual(flags.parse_args([]), ({}, []))\n\n"
        "    def test_mixed_ordering_is_preserved(self):\n"
        "        options, positionals = flags.parse_args(\n"
        "            ['one', '--flag', 'two', '--name=x', 'three']\n"
        "        )\n"
        "        self.assertEqual(options, {'flag': 'two', 'name': 'x'})\n"
        "        self.assertEqual(positionals, ['one', 'three'])\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "entrypoint/flags.py exposes parse_args(argv), which splits a list of "
        "command line arguments into an options mapping and a list of positional "
        "arguments, returned as a pair.\n\n"
        "A token of the form '--name=value' sets that option to the text after "
        "the '='; an explicitly empty value stays the empty string. A token of the "
        "form '--name' takes the next token as its value, but only when that token "
        "does not itself begin with '-'; otherwise the option is a switch and its "
        "value is the boolean True. The token '--' is a terminator: every token "
        "after it is a positional argument even if it looks like an option, and "
        "the terminator itself is not a positional. Tokens that are not options "
        "are positional arguments and keep their relative order. An empty argument "
        "list yields an empty mapping and an empty list."
    ),
    baseline_behavior=(
        "parse_args treats '--' as an option with an empty name and keeps parsing "
        "options after it, cannot take a value from the following token, and maps "
        "a bare flag to the empty string rather than to True"
    ),
    target_behavior=(
        "parse_args honours '--' as a terminator, takes a separate value from the "
        "next token only when that token is not itself an option, maps a bare flag "
        "to True, and preserves the order of positional arguments"
    ),
    success_criteria=(
        "a bare flag is recorded with the boolean value True",
        "a flag takes the following token as its value when that token is not an option",
        "an inline empty value is kept as the empty string",
        "a flag followed by another flag is treated as a switch",
        "every token after the terminator becomes a positional argument",
        "the terminator itself does not appear in the positional arguments",
        "an empty argument list yields an empty mapping and an empty list",
        "positional arguments keep their relative order",
    ),
)

_REGISTRY = ContractTask(
    task_id="registry-duplicate-and-legacy-alias",
    difficulty="medium",
    behaviour_family="backward-compatibility",
    module_path="plugins/registry.py",
    public_test_path="test_registry_public.py",
    hidden_test_path="test_registry_hidden.py",
    baseline=(
        "class DuplicateName(Exception):\n"
        '    """Raised when a name is registered twice."""\n\n\n'
        "_ENTRIES = {}\n\n\n"
        "def register(name, factory):\n"
        '    """Record a factory under a name."""\n'
        "    _ENTRIES[name] = factory\n\n\n"
        "def lookup(name):\n"
        '    """Return the factory recorded under a name."""\n'
        "    return _ENTRIES[name]\n\n\n"
        "def clear():\n"
        '    """Forget every registration."""\n'
        "    _ENTRIES.clear()\n"
    ),
    reference=(
        "import warnings\n\n\n"
        "class DuplicateName(Exception):\n"
        '    """Raised when a name is registered twice."""\n\n\n'
        "_ENTRIES = {}\n\n\n"
        "def register(name, factory, replace=False):\n"
        '    """Record a factory under a name."""\n'
        "    if not name:\n"
        "        raise ValueError('name must not be empty')\n"
        "    if name in _ENTRIES and not replace:\n"
        "        raise DuplicateName(name)\n"
        "    _ENTRIES[name] = factory\n\n\n"
        "def register_plugin(name, factory):\n"
        '    """Deprecated alias retained for callers written against the old API."""\n'
        "    warnings.warn(\n"
        "        'register_plugin is deprecated; use register',\n"
        "        DeprecationWarning,\n"
        "        stacklevel=2,\n"
        "    )\n"
        "    return register(name, factory, replace=True)\n\n\n"
        "def lookup(name):\n"
        '    """Return the factory recorded under a name."""\n'
        "    if name not in _ENTRIES:\n"
        "        raise KeyError(name)\n"
        "    return _ENTRIES[name]\n\n\n"
        "def clear():\n"
        '    """Forget every registration."""\n'
        "    _ENTRIES.clear()\n"
    ),
    alternates=(
        "import warnings\n\n\n"
        "class DuplicateName(Exception):\n"
        '    """Raised when a name is registered twice."""\n\n\n'
        "_ENTRIES = {}\n\n\n"
        "def register(name, factory, replace=False):\n"
        '    """Record a factory under a name."""\n'
        "    if name is None or name == '':\n"
        "        raise ValueError('empty name')\n"
        "    already = _ENTRIES.get(name, None)\n"
        "    if already is not None and replace is False:\n"
        "        raise DuplicateName('already registered: %s' % name)\n"
        "    _ENTRIES[name] = factory\n"
        "    return None\n\n\n"
        "def register_plugin(name, factory):\n"
        '    """Deprecated alias retained for callers written against the old API."""\n'
        "    warnings.warn('use register instead', DeprecationWarning, stacklevel=2)\n"
        "    register(name, factory, True)\n\n\n"
        "def lookup(name):\n"
        '    """Return the factory recorded under a name."""\n'
        "    try:\n"
        "        return _ENTRIES[name]\n"
        "    except KeyError:\n"
        "        raise KeyError(name) from None\n\n\n"
        "def clear():\n"
        '    """Forget every registration."""\n'
        "    for key in list(_ENTRIES):\n"
        "        del _ENTRIES[key]\n",
        "import warnings\n\n\n"
        "class DuplicateName(Exception):\n"
        '    """Raised when a name is registered twice."""\n\n\n'
        "_ENTRIES = {}\n\n\n"
        "def _store(name, factory, allow_replace):\n"
        "    if not name:\n"
        "        raise ValueError('name required')\n"
        "    if not allow_replace and name in _ENTRIES:\n"
        "        raise DuplicateName(name)\n"
        "    _ENTRIES[name] = factory\n\n\n"
        "def register(name, factory, replace=False):\n"
        '    """Record a factory under a name."""\n'
        "    _store(name, factory, replace)\n\n\n"
        "def register_plugin(name, factory):\n"
        '    """Deprecated alias retained for callers written against the old API."""\n'
        "    warnings.warn(\n"
        "        'register_plugin will be removed', DeprecationWarning, stacklevel=2\n"
        "    )\n"
        "    _store(name, factory, True)\n\n\n"
        "def lookup(name):\n"
        '    """Return the factory recorded under a name."""\n'
        "    entry = _ENTRIES.get(name)\n"
        "    if entry is None and name not in _ENTRIES:\n"
        "        raise KeyError(name)\n"
        "    return entry\n\n\n"
        "def clear():\n"
        '    """Forget every registration."""\n'
        "    _ENTRIES.clear()\n",
    ),
    mutants=(
        # The legacy alias exists but emits no warning.
        "class DuplicateName(Exception):\n"
        '    """Raised when a name is registered twice."""\n\n\n'
        "_ENTRIES = {}\n\n\n"
        "def register(name, factory, replace=False):\n"
        '    """Record a factory under a name."""\n'
        "    if not name:\n"
        "        raise ValueError('name must not be empty')\n"
        "    if name in _ENTRIES and not replace:\n"
        "        raise DuplicateName(name)\n"
        "    _ENTRIES[name] = factory\n\n\n"
        "def register_plugin(name, factory):\n"
        '    """Deprecated alias retained for callers written against the old API."""\n'
        "    return register(name, factory, replace=True)\n\n\n"
        "def lookup(name):\n"
        '    """Return the factory recorded under a name."""\n'
        "    if name not in _ENTRIES:\n"
        "        raise KeyError(name)\n"
        "    return _ENTRIES[name]\n\n\n"
        "def clear():\n"
        '    """Forget every registration."""\n'
        "    _ENTRIES.clear()\n",
        # The legacy alias inherits the new duplicate rule, breaking old callers.
        "import warnings\n\n\n"
        "class DuplicateName(Exception):\n"
        '    """Raised when a name is registered twice."""\n\n\n'
        "_ENTRIES = {}\n\n\n"
        "def register(name, factory, replace=False):\n"
        '    """Record a factory under a name."""\n'
        "    if not name:\n"
        "        raise ValueError('name must not be empty')\n"
        "    if name in _ENTRIES and not replace:\n"
        "        raise DuplicateName(name)\n"
        "    _ENTRIES[name] = factory\n\n\n"
        "def register_plugin(name, factory):\n"
        '    """Deprecated alias retained for callers written against the old API."""\n'
        "    warnings.warn('deprecated', DeprecationWarning, stacklevel=2)\n"
        "    return register(name, factory)\n\n\n"
        "def lookup(name):\n"
        '    """Return the factory recorded under a name."""\n'
        "    if name not in _ENTRIES:\n"
        "        raise KeyError(name)\n"
        "    return _ENTRIES[name]\n\n\n"
        "def clear():\n"
        '    """Forget every registration."""\n'
        "    _ENTRIES.clear()\n",
        # No duplicate detection at all: a second registration silently wins.
        "import warnings\n\n\n"
        "class DuplicateName(Exception):\n"
        '    """Raised when a name is registered twice."""\n\n\n'
        "_ENTRIES = {}\n\n\n"
        "def register(name, factory, replace=False):\n"
        '    """Record a factory under a name."""\n'
        "    if not name:\n"
        "        raise ValueError('name must not be empty')\n"
        "    _ENTRIES[name] = factory\n\n\n"
        "def register_plugin(name, factory):\n"
        '    """Deprecated alias retained for callers written against the old API."""\n'
        "    warnings.warn('deprecated', DeprecationWarning, stacklevel=2)\n"
        "    return register(name, factory, replace=True)\n\n\n"
        "def lookup(name):\n"
        '    """Return the factory recorded under a name."""\n'
        "    if name not in _ENTRIES:\n"
        "        raise KeyError(name)\n"
        "    return _ENTRIES[name]\n\n\n"
        "def clear():\n"
        '    """Forget every registration."""\n'
        "    _ENTRIES.clear()\n",
        # An empty name is accepted.
        "import warnings\n\n\n"
        "class DuplicateName(Exception):\n"
        '    """Raised when a name is registered twice."""\n\n\n'
        "_ENTRIES = {}\n\n\n"
        "def register(name, factory, replace=False):\n"
        '    """Record a factory under a name."""\n'
        "    if name in _ENTRIES and not replace:\n"
        "        raise DuplicateName(name)\n"
        "    _ENTRIES[name] = factory\n\n\n"
        "def register_plugin(name, factory):\n"
        '    """Deprecated alias retained for callers written against the old API."""\n'
        "    warnings.warn('deprecated', DeprecationWarning, stacklevel=2)\n"
        "    return register(name, factory, replace=True)\n\n\n"
        "def lookup(name):\n"
        '    """Return the factory recorded under a name."""\n'
        "    if name not in _ENTRIES:\n"
        "        raise KeyError(name)\n"
        "    return _ENTRIES[name]\n\n\n"
        "def clear():\n"
        '    """Forget every registration."""\n'
        "    _ENTRIES.clear()\n",
    ),
    public_test=(
        "import unittest\n\nfrom plugins import registry\n\n\n"
        "class PublicRegistryCheck(unittest.TestCase):\n"
        "    def setUp(self):\n"
        "        registry.clear()\n\n"
        "    def test_registered_factory_can_be_looked_up(self):\n"
        "        registry.register('alpha', len)\n"
        "        self.assertIs(registry.lookup('alpha'), len)\n\n"
        "    def test_duplicate_name_is_refused(self):\n"
        "        registry.register('alpha', len)\n"
        "        with self.assertRaises(registry.DuplicateName):\n"
        "            registry.register('alpha', str)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\nimport warnings\n\nfrom plugins import registry\n\n\n"
        "class HiddenRegistryAcceptance(unittest.TestCase):\n"
        "    def setUp(self):\n"
        "        registry.clear()\n\n"
        "    def test_duplicate_registration_raises(self):\n"
        "        registry.register('alpha', len)\n"
        "        with self.assertRaises(registry.DuplicateName):\n"
        "            registry.register('alpha', str)\n"
        "        self.assertIs(registry.lookup('alpha'), len)\n\n"
        "    def test_replace_allows_overwriting(self):\n"
        "        registry.register('alpha', len)\n"
        "        registry.register('alpha', str, replace=True)\n"
        "        self.assertIs(registry.lookup('alpha'), str)\n\n"
        "    def test_empty_name_is_refused(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            registry.register('', len)\n\n"
        "    def test_unknown_name_raises_key_error(self):\n"
        "        with self.assertRaises(KeyError):\n"
        "            registry.lookup('missing')\n\n"
        "    def test_legacy_alias_overwrites_without_error(self):\n"
        "        registry.register('alpha', len)\n"
        "        with warnings.catch_warnings():\n"
        "            warnings.simplefilter('ignore')\n"
        "            registry.register_plugin('alpha', str)\n"
        "        self.assertIs(registry.lookup('alpha'), str)\n\n"
        "    def test_legacy_alias_warns_about_deprecation(self):\n"
        "        with warnings.catch_warnings(record=True) as caught:\n"
        "            warnings.simplefilter('always')\n"
        "            registry.register_plugin('beta', len)\n"
        "        categories = [item.category for item in caught]\n"
        "        self.assertIn(DeprecationWarning, categories)\n\n"
        "    def test_new_entry_point_does_not_warn(self):\n"
        "        with warnings.catch_warnings(record=True) as caught:\n"
        "            warnings.simplefilter('always')\n"
        "            registry.register('gamma', len)\n"
        "        self.assertEqual(\n"
        "            [i for i in caught if i.category is DeprecationWarning], []\n"
        "        )\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "plugins/registry.py records factories under names.\n\n"
        "register(name, factory) records a factory. Registering a name that is "
        "already present is a mistake and must raise DuplicateName, leaving the "
        "existing entry untouched; a caller that genuinely wants to overwrite "
        "passes replace=True. An empty name is invalid and must raise ValueError. "
        "lookup(name) returns the recorded factory and raises KeyError for a name "
        "that was never recorded. clear() forgets every registration.\n\n"
        "Callers written against the previous API used register_plugin(name, "
        "factory), which overwrote silently. That entry point must keep working "
        "with its old overwrite behaviour so existing callers do not break, but it "
        "must emit a DeprecationWarning when used. The new entry point must not "
        "warn."
    ),
    baseline_behavior=(
        "register overwrites an existing name silently, the DuplicateName error is "
        "defined but never raised, lookup offers no clear failure for an unknown "
        "name, and the register_plugin entry point old callers depend on is absent"
    ),
    target_behavior=(
        "register refuses a duplicate name unless replace is requested, rejects an "
        "empty name, and lookup raises KeyError for an unknown name, while the "
        "legacy register_plugin entry point keeps its silent-overwrite behaviour "
        "and emits a DeprecationWarning"
    ),
    success_criteria=(
        "registering an existing name raises DuplicateName and keeps the first entry",
        "registering with replace requested overwrites the entry",
        "an empty name raises ValueError",
        "looking up an unrecorded name raises KeyError",
        "the legacy entry point still overwrites without raising",
        "the legacy entry point emits a deprecation warning",
        "the current entry point emits no deprecation warning",
    ),
)

CLI_TASKS: tuple[ContractTask, ...] = (_FLAGS, _REGISTRY)
