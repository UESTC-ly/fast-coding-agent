"""Data validation and sanitisation tasks."""

from __future__ import annotations

from benchmarks.contract_suite.spec import ContractTask

_EMAIL = ContractTask(
    task_id="email-syntax-validate",
    difficulty="simple",
    behaviour_family="validation",
    module_path="validation/email.py",
    public_test_path="test_email_public.py",
    hidden_test_path="test_email_hidden.py",
    baseline=(
        "def is_valid_email(address: str) -> bool:\n"
        '    """Return True when address has a plausible email format."""\n'
        "    return '@' in address\n"
    ),
    reference=(
        "def is_valid_email(address: str) -> bool:\n"
        '    """Return True when address has a plausible email format."""\n'
        "    if not address or address != address.strip():\n"
        "        return False\n"
        "    if address.count('@') != 1:\n"
        "        return False\n"
        "    local, _, domain = address.partition('@')\n"
        "    if not local or not domain:\n"
        "        return False\n"
        "    if '.' not in domain:\n"
        "        return False\n"
        "    if domain.startswith('.') or domain.endswith('.'):\n"
        "        return False\n"
        "    return True\n"
    ),
    alternates=(
        "def is_valid_email(address: str) -> bool:\n"
        '    """Return True when address has a plausible email format."""\n'
        "    if not isinstance(address, str) or not address.strip():\n"
        "        return False\n"
        "    stripped = address.strip()\n"
        "    if stripped != address:\n"
        "        return False\n"
        "    if address.count('@') != 1:\n"
        "        return False\n"
        "    parts = stripped.split('@')\n"
        "    if len(parts) != 2 or not parts[0] or not parts[1]:\n"
        "        return False\n"
        "    domain_parts = parts[1].split('.')\n"
        "    return (\n"
        "        len(domain_parts) >= 2\n"
        "        and all(domain_parts)\n"
        "    )\n",
        "def is_valid_email(address: str) -> bool:\n"
        '    """Return True when address has a plausible email format."""\n'
        "    if not address:\n"
        "        return False\n"
        "    if address != address.strip():\n"
        "        return False\n"
        "    at_count = address.count('@')\n"
        "    if at_count != 1:\n"
        "        return False\n"
        "    local, _, domain = address.partition('@')\n"
        "    if not local:\n"
        "        return False\n"
        "    if not domain or domain.startswith('.') or domain.endswith('.'):\n"
        "        return False\n"
        "    last_dot = domain.rfind('.')\n"
        "    if last_dot <= 0 or last_dot == len(domain) - 1:\n"
        "        return False\n"
        "    return True\n",
    ),
    mutants=(
        # Accepts whitespace-padded address.
        "def is_valid_email(address: str) -> bool:\n"
        '    """Return True when address has a plausible email format."""\n'
        "    address = address.strip()\n"
        "    local, at, domain = address.partition('@')\n"
        "    return bool(at and local and '.' in domain)\n",
        # Accepts multiple @ signs.
        "def is_valid_email(address: str) -> bool:\n"
        '    """Return True when address has a plausible email format."""\n'
        "    if not address or address != address.strip():\n"
        "        return False\n"
        "    if '@' not in address:\n"
        "        return False\n"
        "    local = address.split('@')[0]\n"
        "    domain = address.split('@')[-1]\n"
        "    return bool(local and '.' in domain)\n",
        # Domain with leading dot accepted.
        "def is_valid_email(address: str) -> bool:\n"
        '    """Return True when address has a plausible email format."""\n'
        "    if not address or address != address.strip():\n"
        "        return False\n"
        "    local, at, domain = address.partition('@')\n"
        "    if not at or not local or not domain:\n"
        "        return False\n"
        "    return '.' in domain\n",
        # Empty local part accepted.
        "def is_valid_email(address: str) -> bool:\n"
        '    """Return True when address has a plausible email format."""\n'
        "    if not address or address != address.strip():\n"
        "        return False\n"
        "    _, at, domain = address.partition('@')\n"
        "    return bool(at and '.' in domain)\n",
    ),
    public_test=(
        "import unittest\n\nfrom validation import email\n\n\n"
        "class PublicEmailCheck(unittest.TestCase):\n"
        "    def test_typical_address_is_valid(self):\n"
        "        self.assertTrue(email.is_valid_email('user@example.com'))\n\n"
        "    def test_missing_at_is_invalid(self):\n"
        "        self.assertFalse(email.is_valid_email('notanemail'))\n\n"
        "    def test_multiple_at_signs_is_invalid(self):\n"
        "        self.assertFalse(email.is_valid_email('a@b@c.com'))\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom validation import email\n\n\n"
        "class HiddenEmailAcceptance(unittest.TestCase):\n"
        "    def test_valid_addresses_pass(self):\n"
        "        for addr in ('a@b.c', 'user@host.example.com', 'x.y@z.io'):\n"
        "            self.assertTrue(email.is_valid_email(addr), addr)\n\n"
        "    def test_missing_local_part_is_invalid(self):\n"
        "        self.assertFalse(email.is_valid_email('@example.com'))\n\n"
        "    def test_missing_domain_is_invalid(self):\n"
        "        self.assertFalse(email.is_valid_email('user@'))\n\n"
        "    def test_domain_without_dot_is_invalid(self):\n"
        "        self.assertFalse(email.is_valid_email('user@localhost'))\n\n"
        "    def test_domain_leading_or_trailing_dot_is_invalid(self):\n"
        "        self.assertFalse(email.is_valid_email('user@.example.com'))\n"
        "        self.assertFalse(email.is_valid_email('user@example.com.'))\n\n"
        "    def test_leading_trailing_whitespace_is_invalid(self):\n"
        "        self.assertFalse(email.is_valid_email(' user@example.com'))\n"
        "        self.assertFalse(email.is_valid_email('user@example.com '))\n\n"
        "    def test_empty_string_is_invalid(self):\n"
        "        self.assertFalse(email.is_valid_email(''))\n\n"
        "    def test_multiple_at_signs_is_invalid(self):\n"
        "        self.assertFalse(email.is_valid_email('a@b@c.com'))\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "validation/email.py exposes is_valid_email(address), which checks "
        "whether a string looks like a valid email address.\n\n"
        "The check is structural, not a network lookup. A valid address has "
        "exactly one '@', a non-empty local part before it, and a domain after "
        "it that contains at least one '.' with non-empty text on both sides. "
        "Leading or trailing whitespace makes an address invalid; stripping "
        "first is not acceptable. An empty string is invalid. Multiple '@' signs "
        "are invalid."
    ),
    baseline_behavior=(
        "is_valid_email returns True for any string that contains '@', so "
        "'@', 'a@b@c', and '@ ' all pass"
    ),
    target_behavior=(
        "is_valid_email returns True only for addresses with exactly one '@', "
        "a non-empty local part, a domain containing at least one '.' with "
        "non-empty text either side, and no surrounding whitespace"
    ),
    success_criteria=(
        "an address with exactly one '@' and a dotted domain passes",
        "an address without '@' fails",
        "an address with multiple '@' signs fails",
        "an address with an empty local part fails",
        "an address with a domain that has no dot fails",
        "a domain starting or ending with a dot fails",
        "leading or trailing whitespace in the address fails",
        "an empty string fails",
    ),
)

_RANGE_CHECK = ContractTask(
    task_id="numeric-range-check-exclusive",
    difficulty="simple",
    behaviour_family="validation",
    module_path="validation/bounds_check.py",
    public_test_path="test_bounds_check_public.py",
    hidden_test_path="test_bounds_check_hidden.py",
    baseline=(
        "def in_range(value, low, high, *, inclusive=True):\n"
        '    """Return True when value lies within [low, high]."""\n'
        "    return low <= value <= high\n"
    ),
    reference=(
        "def in_range(value, low, high, *, inclusive=True):\n"
        '    """Return True when value lies within [low, high]."""\n'
        "    if low > high:\n"
        "        raise ValueError('low must not exceed high')\n"
        "    if inclusive:\n"
        "        return low <= value <= high\n"
        "    return low < value < high\n"
    ),
    alternates=(
        "def in_range(value, low, high, *, inclusive=True):\n"
        '    """Return True when value lies within [low, high]."""\n'
        "    if low > high:\n"
        "        raise ValueError('inverted bounds')\n"
        "    lower_ok = value >= low if inclusive else value > low\n"
        "    upper_ok = value <= high if inclusive else value < high\n"
        "    return lower_ok and upper_ok\n",
        "def in_range(value, low, high, *, inclusive=True):\n"
        '    """Return True when value lies within [low, high]."""\n'
        "    if not low <= high:\n"
        "        raise ValueError('low must not exceed high')\n"
        "    if inclusive:\n"
        "        return not (value < low or value > high)\n"
        "    return not (value <= low or value >= high)\n",
    ),
    mutants=(
        # exclusive mode same as inclusive.
        "def in_range(value, low, high, *, inclusive=True):\n"
        '    """Return True when value lies within [low, high]."""\n'
        "    if low > high:\n"
        "        raise ValueError('inverted bounds')\n"
        "    return low <= value <= high\n",
        # no inverted-bounds check.
        "def in_range(value, low, high, *, inclusive=True):\n"
        '    """Return True when value lies within [low, high]."""\n'
        "    if inclusive:\n"
        "        return low <= value <= high\n"
        "    return low < value < high\n",
        # inverts the inclusive flag meaning.
        "def in_range(value, low, high, *, inclusive=True):\n"
        '    """Return True when value lies within [low, high]."""\n'
        "    if low > high:\n"
        "        raise ValueError('inverted bounds')\n"
        "    if not inclusive:\n"
        "        return low <= value <= high\n"
        "    return low < value < high\n",
    ),
    public_test=(
        "import unittest\n\nfrom validation import bounds_check\n\n\n"
        "class PublicBoundsCheck(unittest.TestCase):\n"
        "    def test_value_inside_inclusive_passes(self):\n"
        "        self.assertTrue(bounds_check.in_range(5, 1, 10))\n\n"
        "    def test_boundary_value_inclusive_passes(self):\n"
        "        self.assertTrue(bounds_check.in_range(1, 1, 10))\n\n"
        "    def test_boundary_value_exclusive_fails(self):\n"
        "        self.assertFalse(bounds_check.in_range(1, 1, 10, inclusive=False))\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom validation import bounds_check\n\n\n"
        "class HiddenBoundsAcceptance(unittest.TestCase):\n"
        "    def test_inclusive_includes_both_endpoints(self):\n"
        "        self.assertTrue(bounds_check.in_range(1, 1, 10))\n"
        "        self.assertTrue(bounds_check.in_range(10, 1, 10))\n\n"
        "    def test_exclusive_excludes_both_endpoints(self):\n"
        "        self.assertFalse(bounds_check.in_range(1, 1, 10, inclusive=False))\n"
        "        self.assertFalse(bounds_check.in_range(10, 1, 10, inclusive=False))\n\n"
        "    def test_exclusive_accepts_interior_values(self):\n"
        "        self.assertTrue(bounds_check.in_range(5, 1, 10, inclusive=False))\n\n"
        "    def test_value_outside_range_fails(self):\n"
        "        self.assertFalse(bounds_check.in_range(0, 1, 10))\n"
        "        self.assertFalse(bounds_check.in_range(11, 1, 10))\n\n"
        "    def test_inverted_bounds_raise_value_error(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            bounds_check.in_range(5, 10, 1)\n\n"
        "    def test_equal_bounds_allow_exact_match_inclusive(self):\n"
        "        self.assertTrue(bounds_check.in_range(5, 5, 5))\n\n"
        "    def test_equal_bounds_reject_any_value_exclusive(self):\n"
        "        self.assertFalse(bounds_check.in_range(5, 5, 5, inclusive=False))\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "validation/bounds_check.py exposes in_range(value, low, high, *, "
        "inclusive=True), which tests whether a value lies within a range.\n\n"
        "When inclusive is True (the default) both endpoints are part of the "
        "range, so a value equal to low or high returns True. When inclusive is "
        "False the endpoints are excluded, so a value equal to low or high returns "
        "False. A value strictly between low and high returns True in both modes. "
        "If low is greater than high the range is impossible and ValueError must "
        "be raised. Equal bounds are valid: when inclusive, the only passing value "
        "is the bound itself; when exclusive, no value can pass."
    ),
    baseline_behavior=(
        "in_range always uses inclusive semantics regardless of the inclusive "
        "flag, so exclusive=False does not exclude the endpoints, and inverted "
        "bounds are silently accepted"
    ),
    target_behavior=(
        "in_range excludes the endpoints when inclusive=False, raises ValueError "
        "for inverted bounds, and handles equal bounds correctly in both modes"
    ),
    success_criteria=(
        "inclusive mode accepts values equal to either endpoint",
        "exclusive mode rejects values equal to either endpoint",
        "exclusive mode accepts values strictly inside the range",
        "values outside the range are rejected in both modes",
        "inverted bounds raise ValueError",
        "equal bounds allow the exact match in inclusive mode",
        "equal bounds reject every value in exclusive mode",
    ),
)

_SCHEMA = ContractTask(
    task_id="schema-field-type-coerce",
    difficulty="medium",
    behaviour_family="validation",
    module_path="schema/coerce.py",
    public_test_path="test_coerce_public.py",
    hidden_test_path="test_coerce_hidden.py",
    baseline=(
        "def apply_schema(data: dict, schema: dict) -> dict:\n"
        '    """Coerce a raw data mapping to the types declared in schema."""\n'
        "    return dict(data)\n"
    ),
    reference=(
        "_CONVERTERS = {\n"
        "    'int': int,\n"
        "    'float': float,\n"
        "    'str': str,\n"
        "    'bool': lambda v: v if isinstance(v, bool) else str(v).lower() in ('1', 'true', 'yes', 'on'),\n"
        "}\n\n\n"
        "def apply_schema(data: dict, schema: dict) -> dict:\n"
        '    """Coerce a raw data mapping to the types declared in schema."""\n'
        "    result = {}\n"
        "    for key, type_name in schema.items():\n"
        "        if type_name not in _CONVERTERS:\n"
        "            raise ValueError(f'unknown type: {type_name}')\n"
        "        if key not in data:\n"
        "            raise KeyError(f'missing required field: {key}')\n"
        "        try:\n"
        "            result[key] = _CONVERTERS[type_name](data[key])\n"
        "        except (ValueError, TypeError) as exc:\n"
        "            raise ValueError(f'{key}: cannot coerce {data[key]!r} to {type_name}') from exc\n"
        "    return result\n"
    ),
    alternates=(
        "def apply_schema(data: dict, schema: dict) -> dict:\n"
        '    """Coerce a raw data mapping to the types declared in schema."""\n'
        "    _TYPES = {'int': int, 'float': float, 'str': str}\n\n"
        "    def to_bool(v):\n"
        "        if isinstance(v, bool):\n"
        "            return v\n"
        "        return str(v).strip().lower() in ('1', 'true', 'yes', 'on')\n\n"
        "    converters = {**_TYPES, 'bool': to_bool}\n"
        "    result = {}\n"
        "    for field, kind in schema.items():\n"
        "        if kind not in converters:\n"
        "            raise ValueError('unknown type: ' + kind)\n"
        "        if field not in data:\n"
        "            raise KeyError('missing field: ' + field)\n"
        "        raw = data[field]\n"
        "        try:\n"
        "            result[field] = converters[kind](raw)\n"
        "        except (ValueError, TypeError) as err:\n"
        "            raise ValueError(f'{field}: {err}') from err\n"
        "    return result\n",
        "def apply_schema(data: dict, schema: dict) -> dict:\n"
        '    """Coerce a raw data mapping to the types declared in schema."""\n'
        "    out = {}\n"
        "    for name, declared in schema.items():\n"
        "        if declared not in ('int', 'float', 'str', 'bool'):\n"
        "            raise ValueError(f'unknown type: {declared}')\n"
        "        if name not in data:\n"
        "            raise KeyError(name)\n"
        "        value = data[name]\n"
        "        try:\n"
        "            if declared == 'bool':\n"
        "                if isinstance(value, bool):\n"
        "                    out[name] = value\n"
        "                else:\n"
        "                    out[name] = str(value).lower() in ('1', 'true', 'yes', 'on')\n"
        "            elif declared == 'int':\n"
        "                out[name] = int(value)\n"
        "            elif declared == 'float':\n"
        "                out[name] = float(value)\n"
        "            else:\n"
        "                out[name] = str(value)\n"
        "        except (ValueError, TypeError) as err:\n"
        "            raise ValueError(f'{name}: cannot convert {value!r}') from err\n"
        "    return out\n",
    ),
    mutants=(
        # missing-field silently omitted instead of raising.
        "_CONVERTERS = {'int': int, 'float': float, 'str': str, 'bool': bool}\n\n\n"
        "def apply_schema(data: dict, schema: dict) -> dict:\n"
        '    """Coerce a raw data mapping to the types declared in schema."""\n'
        "    result = {}\n"
        "    for key, type_name in schema.items():\n"
        "        if type_name not in _CONVERTERS:\n"
        "            raise ValueError(f'unknown type: {type_name}')\n"
        "        if key not in data:\n"
        "            continue\n"
        "        try:\n"
        "            result[key] = _CONVERTERS[type_name](data[key])\n"
        "        except (ValueError, TypeError) as exc:\n"
        "            raise ValueError(f'{key}: coerce failed') from exc\n"
        "    return result\n",
        # uses raw bool(), so '0' → True.
        "_CONVERTERS = {'int': int, 'float': float, 'str': str, 'bool': bool}\n\n\n"
        "def apply_schema(data: dict, schema: dict) -> dict:\n"
        '    """Coerce a raw data mapping to the types declared in schema."""\n'
        "    result = {}\n"
        "    for key, type_name in schema.items():\n"
        "        if type_name not in _CONVERTERS:\n"
        "            raise ValueError(f'unknown type: {type_name}')\n"
        "        if key not in data:\n"
        "            raise KeyError(key)\n"
        "        try:\n"
        "            result[key] = _CONVERTERS[type_name](data[key])\n"
        "        except (ValueError, TypeError) as exc:\n"
        "            raise ValueError(f'{key}: coerce failed') from exc\n"
        "    return result\n",
        # coerce errors swallowed, field omitted silently.
        "_CONVERTERS = {\n"
        "    'int': int, 'float': float, 'str': str,\n"
        "    'bool': lambda v: v if isinstance(v, bool) else str(v).lower() in ('1', 'true', 'yes', 'on'),\n"
        "}\n\n\n"
        "def apply_schema(data: dict, schema: dict) -> dict:\n"
        '    """Coerce a raw data mapping to the types declared in schema."""\n'
        "    result = {}\n"
        "    for key, type_name in schema.items():\n"
        "        if type_name not in _CONVERTERS or key not in data:\n"
        "            continue\n"
        "        try:\n"
        "            result[key] = _CONVERTERS[type_name](data[key])\n"
        "        except (ValueError, TypeError):\n"
        "            pass\n"
        "    return result\n",
        # unknown type silently skipped.
        "def apply_schema(data: dict, schema: dict) -> dict:\n"
        '    """Coerce a raw data mapping to the types declared in schema."""\n'
        "    _CONVERTERS = {'int': int, 'float': float, 'str': str,\n"
        "                   'bool': lambda v: str(v).lower() in ('1','true','yes','on')}\n"
        "    result = {}\n"
        "    for key, type_name in schema.items():\n"
        "        if type_name not in _CONVERTERS:\n"
        "            continue\n"
        "        if key not in data:\n"
        "            raise KeyError(key)\n"
        "        try:\n"
        "            result[key] = _CONVERTERS[type_name](data[key])\n"
        "        except (ValueError, TypeError) as exc:\n"
        "            raise ValueError(key) from exc\n"
        "    return result\n",
    ),
    public_test=(
        "import unittest\n\nfrom schema import coerce\n\n\n"
        "class PublicCoerceCheck(unittest.TestCase):\n"
        "    def test_string_to_int(self):\n"
        "        self.assertEqual(\n"
        "            coerce.apply_schema({'n': '42'}, {'n': 'int'}), {'n': 42}\n"
        "        )\n\n"
        "    def test_missing_field_raises_key_error(self):\n"
        "        with self.assertRaises(KeyError):\n"
        "            coerce.apply_schema({}, {'n': 'int'})\n\n"
        "    def test_bool_string_coercion(self):\n"
        "        result = coerce.apply_schema({'flag': 'true'}, {'flag': 'bool'})\n"
        "        self.assertIs(result['flag'], True)\n"
        "        result2 = coerce.apply_schema({'flag': '0'}, {'flag': 'bool'})\n"
        "        self.assertIs(result2['flag'], False)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom schema import coerce\n\n\n"
        "class HiddenCoerceAcceptance(unittest.TestCase):\n"
        "    def test_each_declared_type_is_coerced(self):\n"
        "        data = {'a': '7', 'b': '1.5', 'c': 99, 'd': 'yes'}\n"
        "        result = coerce.apply_schema(\n"
        "            data, {'a': 'int', 'b': 'float', 'c': 'str', 'd': 'bool'}\n"
        "        )\n"
        "        self.assertIs(type(result['a']), int)\n"
        "        self.assertIs(type(result['b']), float)\n"
        "        self.assertIs(type(result['c']), str)\n"
        "        self.assertIsInstance(result['d'], bool)\n\n"
        "    def test_bool_true_tokens(self):\n"
        "        for token in ('1', 'true', 'yes', 'on', 'True', 'YES'):\n"
        "            r = coerce.apply_schema({'f': token}, {'f': 'bool'})\n"
        "            self.assertIs(r['f'], True, token)\n\n"
        "    def test_bool_false_tokens(self):\n"
        "        for token in ('0', 'false', 'no', 'off', ''):\n"
        "            r = coerce.apply_schema({'f': token}, {'f': 'bool'})\n"
        "            self.assertIs(r['f'], False, token)\n\n"
        "    def test_bool_native_true_preserved(self):\n"
        "        self.assertIs(\n"
        "            coerce.apply_schema({'f': True}, {'f': 'bool'})['f'], True\n"
        "        )\n\n"
        "    def test_missing_field_raises_key_error(self):\n"
        "        with self.assertRaises(KeyError):\n"
        "            coerce.apply_schema({'x': 1}, {'y': 'int'})\n\n"
        "    def test_unconvertible_value_raises_value_error(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            coerce.apply_schema({'n': 'abc'}, {'n': 'int'})\n\n"
        "    def test_unknown_schema_type_raises_value_error(self):\n"
        "        with self.assertRaises(ValueError):\n"
        "            coerce.apply_schema({'x': 1}, {'x': 'uuid'})\n\n"
        "    def test_extra_data_keys_are_ignored(self):\n"
        "        result = coerce.apply_schema({'a': '1', 'extra': 'x'}, {'a': 'int'})\n"
        "        self.assertNotIn('extra', result)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "schema/coerce.py exposes apply_schema(data, schema), which converts the "
        "values in a raw data mapping to the types the schema declares.\n\n"
        "The schema maps field names to type names. Supported types are 'int', "
        "'float', 'str' and 'bool'. For each field in the schema the corresponding "
        "value in data is converted to the declared type and placed in the result; "
        "extra keys in data that the schema does not mention are ignored. A field "
        "present in the schema but absent from data raises KeyError. A value that "
        "cannot be converted to the declared type raises ValueError. An unknown "
        "type name raises ValueError. Boolean coercion recognises the same truthy "
        "tokens as a configuration flag parser: '1', 'true', 'yes' and 'on' become "
        "True regardless of case, anything else becomes False; a native Python bool "
        "is kept as-is."
    ),
    baseline_behavior=(
        "apply_schema returns a copy of data without performing any conversions, "
        "so every field stays as its original type, missing fields and unknown "
        "types are never reported, and extra keys are included"
    ),
    target_behavior=(
        "apply_schema converts each schema field to its declared type, raises "
        "KeyError for a missing field, ValueError for an unconvertible value or "
        "unknown type, and excludes extra data keys from the result"
    ),
    success_criteria=(
        "each declared type coerces the input value correctly",
        "bool tokens 1/true/yes/on become True regardless of case",
        "other strings become False for bool coercion",
        "a native bool is kept unchanged",
        "a field in the schema but absent from data raises KeyError",
        "a value that cannot be converted raises ValueError",
        "an unknown type name raises ValueError",
        "extra keys in data that the schema does not mention are ignored",
    ),
)

VALIDATION_TASKS: tuple[ContractTask, ...] = (_EMAIL, _RANGE_CHECK, _SCHEMA)
