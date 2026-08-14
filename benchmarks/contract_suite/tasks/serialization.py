"""Serialization and wire-format tasks."""

from __future__ import annotations

from benchmarks.contract_suite.spec import ContractTask

_CSVFIELD = ContractTask(
    task_id="csv-field-quote-escape",
    difficulty="simple",
    behaviour_family="serialization",
    module_path="tabular/emit.py",
    public_test_path="test_emit_public.py",
    hidden_test_path="test_emit_hidden.py",
    baseline=(
        "def encode_field(value: str) -> str:\n"
        '    """Encode one comma-separated field, quoting it when required."""\n'
        "    if ',' in value:\n"
        '        return \'"\' + value + \'"\'\n'
        "    return value\n"
    ),
    reference=(
        "def encode_field(value: str) -> str:\n"
        '    """Encode one comma-separated field, quoting it when required."""\n'
        "    needs_quotes = any(ch in value for ch in (',', '\"', '\\n', '\\r'))\n"
        "    if not needs_quotes:\n"
        "        return value\n"
        "    escaped = value.replace('\"', '\"\"')\n"
        '    return \'"\' + escaped + \'"\'\n'
    ),
    alternates=(
        "_SPECIAL = ',\"\\n\\r'\n\n\n"
        "def encode_field(value: str) -> str:\n"
        '    """Encode one comma-separated field, quoting it when required."""\n'
        "    for character in value:\n"
        "        if character in _SPECIAL:\n"
        "            return '\"{}\"'.format(value.replace('\"', '\"\"'))\n"
        "    return value\n",
        "def encode_field(value: str) -> str:\n"
        '    """Encode one comma-separated field, quoting it when required."""\n'
        "    if not set(value) & set([',', '\"', chr(10), chr(13)]):\n"
        "        return value\n"
        "    doubled = '\"\"'.join(value.split('\"'))\n"
        "    return ''.join(('\"', doubled, '\"'))\n",
    ),
    mutants=(
        # Quotes are not doubled, so the field cannot be parsed back.
        "def encode_field(value: str) -> str:\n"
        '    """Encode one comma-separated field, quoting it when required."""\n'
        "    if any(ch in value for ch in (',', '\"', '\\n', '\\r')):\n"
        '        return \'"\' + value + \'"\'\n'
        "    return value\n",
        # Newlines do not trigger quoting.
        "def encode_field(value: str) -> str:\n"
        '    """Encode one comma-separated field, quoting it when required."""\n'
        "    if ',' in value or '\"' in value:\n"
        '        return \'"\' + value.replace(\'"\', \'""\') + \'"\'\n'
        "    return value\n",
        # A bare quote alone does not trigger quoting.
        "def encode_field(value: str) -> str:\n"
        '    """Encode one comma-separated field, quoting it when required."""\n'
        "    if ',' in value or '\\n' in value or '\\r' in value:\n"
        '        return \'"\' + value.replace(\'"\', \'""\') + \'"\'\n'
        "    return value\n",
        # Always quotes, even when the field is plain.
        "def encode_field(value: str) -> str:\n"
        '    """Encode one comma-separated field, quoting it when required."""\n'
        '    return \'"\' + value.replace(\'"\', \'""\') + \'"\'\n',
    ),
    public_test=(
        "import unittest\n\nfrom tabular import emit\n\n\n"
        "class PublicEmitCheck(unittest.TestCase):\n"
        "    def test_plain_field_is_unquoted(self):\n"
        "        self.assertEqual(emit.encode_field('plain'), 'plain')\n\n"
        "    def test_field_with_comma_is_quoted(self):\n"
        "        self.assertEqual(emit.encode_field('a,b'), '\"a,b\"')\n\n"
        "    def test_embedded_quote_is_doubled(self):\n"
        "        self.assertEqual(emit.encode_field('say \"hi\"'), '\"say \"\"hi\"\"\"')\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom tabular import emit\n\n\n"
        "class HiddenEmitAcceptance(unittest.TestCase):\n"
        "    def test_plain_text_is_returned_unchanged(self):\n"
        "        self.assertEqual(emit.encode_field('plain'), 'plain')\n"
        "        self.assertEqual(emit.encode_field(''), '')\n\n"
        "    def test_comma_forces_quoting(self):\n"
        "        self.assertEqual(emit.encode_field('a,b'), '\"a,b\"')\n\n"
        "    def test_quote_forces_quoting_and_is_doubled(self):\n"
        "        self.assertEqual(emit.encode_field('a\"b'), '\"a\"\"b\"')\n\n"
        "    def test_newline_forces_quoting(self):\n"
        "        self.assertEqual(emit.encode_field('a\\nb'), '\"a\\nb\"')\n"
        "        self.assertEqual(emit.encode_field('a\\rb'), '\"a\\rb\"')\n\n"
        "    def test_every_quote_is_doubled(self):\n"
        "        self.assertEqual(emit.encode_field('\"\"'), '\"\"\"\"\"\"')\n\n"
        "    def test_round_trip_through_the_csv_reader(self):\n"
        "        import csv\n"
        "        import io\n\n"
        "        # An empty field encodes to an empty line, which a reader treats\n"
        "        # as no row at all, so it is checked directly above instead.\n"
        "        for original in ('plain', 'a,b', 'a\"b', 'say \"hi\"', 'a\\nb'):\n"
        "            line = emit.encode_field(original)\n"
        "            parsed = next(csv.reader(io.StringIO(line)))\n"
        "            self.assertEqual(parsed, [original], original)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "tabular/emit.py exposes encode_field(value), which encodes one field of "
        "a comma-separated record.\n\n"
        "A field is wrapped in double quotes only when it contains a comma, a "
        "double quote, or a line break (either a newline or a carriage return); a "
        "plain field, including the empty string, is returned unchanged. When the "
        "field is quoted, every double quote inside it is written twice so a "
        "reader can tell it apart from the closing quote. The result must survive "
        "a round trip: parsing the encoded field with a standard "
        "comma-separated-values reader returns the original text."
    ),
    baseline_behavior=(
        "encode_field quotes only when a comma is present and never doubles an "
        "embedded quote, so a field containing a quote or a line break is emitted "
        "in a form a reader cannot parse back"
    ),
    target_behavior=(
        "encode_field quotes a field containing a comma, a quote or a line break, "
        "doubles every embedded quote, and leaves plain fields unchanged, so every "
        "field survives a round trip through a standard reader"
    ),
    success_criteria=(
        "a field with no special characters is returned unchanged",
        "a field containing a comma is wrapped in quotes",
        "a field containing a quote is wrapped and its quote is doubled",
        "a field containing a newline or carriage return is wrapped in quotes",
        "every embedded quote is doubled, not only the first",
        "the encoded field parses back to the original text",
    ),
)

_CODEC = ContractTask(
    task_id="codec-roundtrip-type-fidelity",
    difficulty="medium",
    behaviour_family="serialization",
    module_path="codec/scalars.py",
    public_test_path="test_scalars_public.py",
    hidden_test_path="test_scalars_hidden.py",
    baseline=(
        "def encode(value):\n"
        '    """Encode a scalar so decode() can restore it with its type."""\n'
        "    return str(value)\n\n\n"
        "def decode(text: str):\n"
        '    """Restore a scalar produced by encode()."""\n'
        "    return text\n"
    ),
    reference=(
        "def encode(value):\n"
        '    """Encode a scalar so decode() can restore it with its type."""\n'
        "    if value is None:\n"
        "        return 'n:'\n"
        "    if isinstance(value, bool):\n"
        "        return 'b:1' if value else 'b:0'\n"
        "    if isinstance(value, int):\n"
        "        return 'i:' + str(value)\n"
        "    if isinstance(value, float):\n"
        "        return 'f:' + repr(value)\n"
        "    if isinstance(value, str):\n"
        "        return 's:' + value\n"
        "    raise TypeError(f'unsupported type: {type(value).__name__}')\n\n\n"
        "def decode(text: str):\n"
        '    """Restore a scalar produced by encode()."""\n'
        "    if len(text) < 2 or text[1] != ':':\n"
        "        raise ValueError('malformed payload')\n"
        "    tag, body = text[0], text[2:]\n"
        "    if tag == 'n':\n"
        "        if body:\n"
        "            raise ValueError('malformed payload')\n"
        "        return None\n"
        "    if tag == 'b':\n"
        "        if body not in ('0', '1'):\n"
        "            raise ValueError('malformed payload')\n"
        "        return body == '1'\n"
        "    if tag == 'i':\n"
        "        return int(body)\n"
        "    if tag == 'f':\n"
        "        return float(body)\n"
        "    if tag == 's':\n"
        "        return body\n"
        "    raise ValueError('unknown tag')\n"
    ),
    alternates=(
        "_TAGS = {'n': None}\n\n\n"
        "def encode(value):\n"
        '    """Encode a scalar so decode() can restore it with its type."""\n'
        "    if value is None:\n"
        "        return 'n:'\n"
        "    if value is True:\n"
        "        return 'b:1'\n"
        "    if value is False:\n"
        "        return 'b:0'\n"
        "    kind = type(value)\n"
        "    if kind is int:\n"
        "        return 'i:%d' % value\n"
        "    if kind is float:\n"
        "        return 'f:%r' % value\n"
        "    if kind is str:\n"
        "        return 's:%s' % value\n"
        "    raise TypeError('unsupported type')\n\n\n"
        "def decode(text: str):\n"
        '    """Restore a scalar produced by encode()."""\n'
        "    head, separator, body = text.partition(':')\n"
        "    if not separator or len(head) != 1:\n"
        "        raise ValueError('malformed payload')\n"
        "    if head == 'n':\n"
        "        if body != '':\n"
        "            raise ValueError('malformed payload')\n"
        "        return None\n"
        "    if head == 'b':\n"
        "        if body == '1':\n"
        "            return True\n"
        "        if body == '0':\n"
        "            return False\n"
        "        raise ValueError('malformed payload')\n"
        "    if head == 'i':\n"
        "        return int(body)\n"
        "    if head == 'f':\n"
        "        return float(body)\n"
        "    if head == 's':\n"
        "        return body\n"
        "    raise ValueError('unknown tag')\n",
        "def _tag_of(value):\n"
        "    if value is None:\n"
        "        return 'n'\n"
        "    if isinstance(value, bool):\n"
        "        return 'b'\n"
        "    if isinstance(value, int):\n"
        "        return 'i'\n"
        "    if isinstance(value, float):\n"
        "        return 'f'\n"
        "    if isinstance(value, str):\n"
        "        return 's'\n"
        "    raise TypeError('unsupported type')\n\n\n"
        "def encode(value):\n"
        '    """Encode a scalar so decode() can restore it with its type."""\n'
        "    tag = _tag_of(value)\n"
        "    bodies = {\n"
        "        'n': lambda _: '',\n"
        "        'b': lambda v: '1' if v else '0',\n"
        "        'i': str,\n"
        "        'f': repr,\n"
        "        's': lambda v: v,\n"
        "    }\n"
        "    return tag + ':' + bodies[tag](value)\n\n\n"
        "def decode(text: str):\n"
        '    """Restore a scalar produced by encode()."""\n'
        "    if len(text) < 2 or text[1] != ':':\n"
        "        raise ValueError('malformed payload')\n"
        "    tag = text[0]\n"
        "    body = text[2:]\n"
        "    if tag == 'n' and body == '':\n"
        "        return None\n"
        "    if tag == 'b' and body in ('0', '1'):\n"
        "        return body == '1'\n"
        "    if tag == 'i':\n"
        "        return int(body)\n"
        "    if tag == 'f':\n"
        "        return float(body)\n"
        "    if tag == 's':\n"
        "        return body\n"
        "    raise ValueError('malformed payload')\n",
    ),
    mutants=(
        # bool is checked after int, so True round-trips as the integer 1.
        "def encode(value):\n"
        '    """Encode a scalar so decode() can restore it with its type."""\n'
        "    if value is None:\n"
        "        return 'n:'\n"
        "    if isinstance(value, int):\n"
        "        return 'i:' + str(int(value))\n"
        "    if isinstance(value, float):\n"
        "        return 'f:' + repr(value)\n"
        "    if isinstance(value, str):\n"
        "        return 's:' + value\n"
        "    raise TypeError('unsupported type')\n\n\n"
        "def decode(text: str):\n"
        '    """Restore a scalar produced by encode()."""\n'
        "    if len(text) < 2 or text[1] != ':':\n"
        "        raise ValueError('malformed payload')\n"
        "    tag, body = text[0], text[2:]\n"
        "    if tag == 'n':\n"
        "        return None\n"
        "    if tag == 'i':\n"
        "        return int(body)\n"
        "    if tag == 'f':\n"
        "        return float(body)\n"
        "    if tag == 's':\n"
        "        return body\n"
        "    raise ValueError('unknown tag')\n",
        # A string containing a colon loses everything before it.
        "def encode(value):\n"
        '    """Encode a scalar so decode() can restore it with its type."""\n'
        "    if value is None:\n"
        "        return 'n:'\n"
        "    if isinstance(value, bool):\n"
        "        return 'b:1' if value else 'b:0'\n"
        "    if isinstance(value, int):\n"
        "        return 'i:' + str(value)\n"
        "    if isinstance(value, float):\n"
        "        return 'f:' + repr(value)\n"
        "    if isinstance(value, str):\n"
        "        return 's:' + value\n"
        "    raise TypeError('unsupported type')\n\n\n"
        "def decode(text: str):\n"
        '    """Restore a scalar produced by encode()."""\n'
        "    parts = text.split(':')\n"
        "    tag, body = parts[0], parts[-1]\n"
        "    if tag == 'n':\n"
        "        return None\n"
        "    if tag == 'b':\n"
        "        return body == '1'\n"
        "    if tag == 'i':\n"
        "        return int(body)\n"
        "    if tag == 'f':\n"
        "        return float(body)\n"
        "    if tag == 's':\n"
        "        return body\n"
        "    raise ValueError('unknown tag')\n",
        # Unsupported types are silently coerced instead of rejected.
        "def encode(value):\n"
        '    """Encode a scalar so decode() can restore it with its type."""\n'
        "    if value is None:\n"
        "        return 'n:'\n"
        "    if isinstance(value, bool):\n"
        "        return 'b:1' if value else 'b:0'\n"
        "    if isinstance(value, int):\n"
        "        return 'i:' + str(value)\n"
        "    if isinstance(value, float):\n"
        "        return 'f:' + repr(value)\n"
        "    return 's:' + str(value)\n\n\n"
        "def decode(text: str):\n"
        '    """Restore a scalar produced by encode()."""\n'
        "    if len(text) < 2 or text[1] != ':':\n"
        "        raise ValueError('malformed payload')\n"
        "    tag, body = text[0], text[2:]\n"
        "    if tag == 'n':\n"
        "        return None\n"
        "    if tag == 'b':\n"
        "        return body == '1'\n"
        "    if tag == 'i':\n"
        "        return int(body)\n"
        "    if tag == 'f':\n"
        "        return float(body)\n"
        "    if tag == 's':\n"
        "        return body\n"
        "    raise ValueError('unknown tag')\n",
        # Malformed payloads are returned as-is rather than rejected.
        "def encode(value):\n"
        '    """Encode a scalar so decode() can restore it with its type."""\n'
        "    if value is None:\n"
        "        return 'n:'\n"
        "    if isinstance(value, bool):\n"
        "        return 'b:1' if value else 'b:0'\n"
        "    if isinstance(value, int):\n"
        "        return 'i:' + str(value)\n"
        "    if isinstance(value, float):\n"
        "        return 'f:' + repr(value)\n"
        "    if isinstance(value, str):\n"
        "        return 's:' + value\n"
        "    raise TypeError('unsupported type')\n\n\n"
        "def decode(text: str):\n"
        '    """Restore a scalar produced by encode()."""\n'
        "    if len(text) < 2 or text[1] != ':':\n"
        "        return text\n"
        "    tag, body = text[0], text[2:]\n"
        "    if tag == 'n':\n"
        "        return None\n"
        "    if tag == 'b':\n"
        "        return body == '1'\n"
        "    if tag == 'i':\n"
        "        return int(body)\n"
        "    if tag == 'f':\n"
        "        return float(body)\n"
        "    return body\n",
    ),
    public_test=(
        "import unittest\n\nfrom codec import scalars\n\n\n"
        "class PublicScalarCheck(unittest.TestCase):\n"
        "    def test_string_round_trips(self):\n"
        "        self.assertEqual(scalars.decode(scalars.encode('hello')), 'hello')\n\n"
        "    def test_integer_round_trips_as_an_integer(self):\n"
        "        restored = scalars.decode(scalars.encode(42))\n"
        "        self.assertEqual(restored, 42)\n"
        "        self.assertIsInstance(restored, int)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom codec import scalars\n\n\n"
        "class HiddenScalarAcceptance(unittest.TestCase):\n"
        "    def test_each_supported_type_round_trips_with_its_type(self):\n"
        "        for value in ('text', '', 42, 0, -7, 1.5, 0.0, True, False, None):\n"
        "            restored = scalars.decode(scalars.encode(value))\n"
        "            self.assertEqual(restored, value, repr(value))\n"
        "            self.assertIs(type(restored), type(value), repr(value))\n\n"
        "    def test_bool_is_not_confused_with_int(self):\n"
        "        self.assertIs(scalars.decode(scalars.encode(True)), True)\n"
        "        self.assertIs(scalars.decode(scalars.encode(False)), False)\n"
        "        self.assertIsInstance(scalars.decode(scalars.encode(1)), int)\n"
        "        self.assertNotIsInstance(scalars.decode(scalars.encode(1)), bool)\n\n"
        "    def test_string_containing_the_separator_round_trips(self):\n"
        "        for value in ('a:b', ':', 'i:9', 'n:'):\n"
        "            self.assertEqual(scalars.decode(scalars.encode(value)), value, value)\n\n"
        "    def test_unsupported_type_is_rejected_on_encode(self):\n"
        "        with self.assertRaises(TypeError):\n"
        "            scalars.encode([1, 2])\n"
        "        with self.assertRaises(TypeError):\n"
        "            scalars.encode({'a': 1})\n\n"
        "    def test_malformed_payload_is_rejected_on_decode(self):\n"
        "        for payload in ('', 'x', 'zz:1', 'i'):\n"
        "            with self.assertRaises(ValueError, msg=payload):\n"
        "                scalars.decode(payload)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "codec/scalars.py exposes encode(value) and decode(text), a pair that "
        "carries a single scalar across a text channel without losing its type.\n\n"
        "The supported values are None, bool, int, float and str. For every "
        "supported value, decode(encode(value)) must return a value equal to the "
        "original and of exactly the same type. In particular a bool must come "
        "back as a bool rather than as an int, and an int must not come back as a "
        "bool. A string is carried through unchanged even when it contains the "
        "encoding's own separator or looks like another encoded payload, so 'a:b' "
        "and 'i:9' both survive. Encoding any other type, such as a list or a "
        "mapping, must raise TypeError. Decoding text that was not produced by "
        "encode must raise ValueError rather than returning a guess."
    ),
    baseline_behavior=(
        "encode stringifies the value and decode returns the text unchanged, so "
        "every value comes back as a str and all type information is lost"
    ),
    target_behavior=(
        "encode tags the value with its type and decode restores both the value "
        "and its exact type, keeping bool distinct from int, carrying strings "
        "through verbatim, rejecting unsupported types with TypeError and "
        "malformed payloads with ValueError"
    ),
    success_criteria=(
        "every supported value round-trips to an equal value of the same type",
        "a bool round-trips as a bool and an int does not become a bool",
        "a string containing the separator round-trips unchanged",
        "encoding an unsupported type raises TypeError",
        "decoding a malformed payload raises ValueError",
    ),
)

SERIALIZATION_TASKS: tuple[ContractTask, ...] = (_CSVFIELD, _CODEC)
