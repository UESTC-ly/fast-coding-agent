"""Error handling and diagnostic tasks."""

from __future__ import annotations

from benchmarks.contract_suite.spec import ContractTask

_RETRYABLE = ContractTask(
    task_id="fault-retryable-classification",
    difficulty="simple",
    behaviour_family="error-handling",
    module_path="faults/classify.py",
    public_test_path="test_classify_public.py",
    hidden_test_path="test_classify_hidden.py",
    baseline=(
        "def is_retryable(error: BaseException) -> bool:\n"
        '    """Report whether a failure is worth retrying."""\n'
        "    return isinstance(error, Exception)\n"
    ),
    reference=(
        "def is_retryable(error: BaseException) -> bool:\n"
        '    """Report whether a failure is worth retrying."""\n'
        "    return isinstance(error, (TimeoutError, ConnectionError))\n"
    ),
    alternates=(
        "_RETRYABLE = (TimeoutError, ConnectionError)\n\n\n"
        "def is_retryable(error: BaseException) -> bool:\n"
        '    """Report whether a failure is worth retrying."""\n'
        "    for candidate in _RETRYABLE:\n"
        "        if isinstance(error, candidate):\n"
        "            return True\n"
        "    return False\n",
        "def is_retryable(error: BaseException) -> bool:\n"
        '    """Report whether a failure is worth retrying."""\n'
        "    names = {cls.__name__ for cls in type(error).__mro__}\n"
        "    return bool(names & {'TimeoutError', 'ConnectionError'})\n",
    ),
    mutants=(
        # Exact type match, so subclasses are missed.
        "def is_retryable(error: BaseException) -> bool:\n"
        '    """Report whether a failure is worth retrying."""\n'
        "    return type(error) in (TimeoutError, ConnectionError)\n",
        # Treats programming errors as retryable too.
        "def is_retryable(error: BaseException) -> bool:\n"
        '    """Report whether a failure is worth retrying."""\n'
        "    return isinstance(\n"
        "        error, (TimeoutError, ConnectionError, ValueError, KeyError)\n"
        "    )\n",
        # Catches every BaseException, including interpreter shutdown signals.
        "def is_retryable(error: BaseException) -> bool:\n"
        '    """Report whether a failure is worth retrying."""\n'
        "    return isinstance(error, BaseException)\n",
        # Returns a truthy object rather than a bool.
        "def is_retryable(error: BaseException) -> bool:\n"
        '    """Report whether a failure is worth retrying."""\n'
        "    matches = [\n"
        "        cls\n"
        "        for cls in (TimeoutError, ConnectionError)\n"
        "        if isinstance(error, cls)\n"
        "    ]\n"
        "    return matches\n",
    ),
    public_test=(
        "import unittest\n\nfrom faults import classify\n\n\n"
        "class PublicClassifyCheck(unittest.TestCase):\n"
        "    def test_timeout_is_retryable(self):\n"
        "        self.assertIs(classify.is_retryable(TimeoutError()), True)\n\n"
        "    def test_value_error_is_not_retryable(self):\n"
        "        self.assertIs(classify.is_retryable(ValueError()), False)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom faults import classify\n\n\n"
        "class HiddenClassifyAcceptance(unittest.TestCase):\n"
        "    def test_transient_failures_are_retryable(self):\n"
        "        self.assertIs(classify.is_retryable(TimeoutError()), True)\n"
        "        self.assertIs(classify.is_retryable(ConnectionError()), True)\n\n"
        "    def test_subclasses_of_transient_failures_are_retryable(self):\n"
        "        self.assertIs(classify.is_retryable(ConnectionResetError()), True)\n"
        "        self.assertIs(classify.is_retryable(ConnectionRefusedError()), True)\n\n"
        "    def test_programming_errors_are_not_retryable(self):\n"
        "        for error in (ValueError(), TypeError(), KeyError('k')):\n"
        "            self.assertIs(classify.is_retryable(error), False, error)\n\n"
        "    def test_interpreter_signals_are_not_retryable(self):\n"
        "        self.assertIs(classify.is_retryable(KeyboardInterrupt()), False)\n"
        "        self.assertIs(classify.is_retryable(SystemExit()), False)\n\n"
        "    def test_result_is_a_bool(self):\n"
        "        self.assertIsInstance(classify.is_retryable(TimeoutError()), bool)\n"
        "        self.assertIsInstance(classify.is_retryable(ValueError()), bool)\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "faults/classify.py exposes is_retryable(error), which reports whether a "
        "caught failure is worth attempting again.\n\n"
        "Only transient transport failures are retryable: timeouts and connection "
        "failures, including any subclass of those such as a reset or refused "
        "connection. Programming errors such as a bad value, a wrong type or a "
        "missing key are not retryable, because repeating the call cannot change "
        "the outcome. Signals that mean the interpreter is shutting down, such as "
        "a keyboard interrupt or a request to exit, are never retryable. The "
        "result is always a bool."
    ),
    baseline_behavior=(
        "is_retryable reports every ordinary exception as retryable, so a bad "
        "value or a missing key is retried even though repeating the call cannot "
        "change the outcome"
    ),
    target_behavior=(
        "is_retryable reports only timeouts and connection failures, and their "
        "subclasses, as retryable, and reports programming errors and "
        "interpreter shutdown signals as not retryable"
    ),
    success_criteria=(
        "timeouts and connection failures are reported as retryable",
        "subclasses of those transport failures are also retryable",
        "bad values, wrong types and missing keys are not retryable",
        "interpreter shutdown signals are not retryable",
        "the return value is a bool",
    ),
)

_REDACT = ContractTask(
    task_id="diagnostic-redact-credentials",
    difficulty="medium",
    behaviour_family="error-handling",
    module_path="diagnostics/scrub.py",
    public_test_path="test_scrub_public.py",
    hidden_test_path="test_scrub_hidden.py",
    baseline=(
        "def redact(message: str) -> str:\n"
        '    """Hide credential values in a message before it is logged."""\n'
        "    index = message.find('token=')\n"
        "    if index == -1:\n"
        "        return message\n"
        "    return message[: index + len('token=')] + '[redacted]'\n"
    ),
    reference=(
        "_NAMES = ('token', 'key', 'secret', 'password')\n\n\n"
        "def _boundary_ok(message: str, start: int) -> bool:\n"
        "    return start == 0 or not message[start - 1].isalnum()\n\n\n"
        "def redact(message: str) -> str:\n"
        '    """Hide credential values in a message before it is logged."""\n'
        "    lowered = message.lower()\n"
        "    pieces = []\n"
        "    cursor = 0\n"
        "    while cursor < len(message):\n"
        "        best = None\n"
        "        for name in _NAMES:\n"
        "            probe = lowered.find(name + '=', cursor)\n"
        "            while probe != -1 and not _boundary_ok(message, probe):\n"
        "                probe = lowered.find(name + '=', probe + 1)\n"
        "            if probe != -1 and (best is None or probe < best[0]):\n"
        "                best = (probe, name)\n"
        "        if best is None:\n"
        "            pieces.append(message[cursor:])\n"
        "            break\n"
        "        start, name = best\n"
        "        value_at = start + len(name) + 1\n"
        "        end = value_at\n"
        "        while end < len(message) and not message[end].isspace():\n"
        "            end += 1\n"
        "        pieces.append(message[cursor:value_at])\n"
        "        pieces.append('[redacted]')\n"
        "        cursor = end\n"
        "    return ''.join(pieces)\n"
    ),
    alternates=(
        r"import re" "\n\n"
        r"_PATTERN = re.compile(" "\n"
        r"    r'(?<![A-Za-z0-9])(token|key|secret|password)=(\S*)'," "\n"
        r"    re.IGNORECASE," "\n"
        r")" "\n\n\n"
        r"def redact(message: str) -> str:" "\n"
        r'    """Hide credential values in a message before it is logged."""' "\n"
        r"    return _PATTERN.sub(lambda m: m.group(1) + '=[redacted]', message)" "\n",
        "_NAMES = ('token', 'key', 'secret', 'password')\n\n\n"
        "def redact(message: str) -> str:\n"
        '    """Hide credential values in a message before it is logged."""\n'
        "    out = []\n"
        "    position = 0\n"
        "    text_len = len(message)\n"
        "    while position < text_len:\n"
        "        matched = None\n"
        "        if position == 0 or not message[position - 1].isalnum():\n"
        "            tail = message[position:].lower()\n"
        "            for name in _NAMES:\n"
        "                if tail.startswith(name + '='):\n"
        "                    matched = name\n"
        "                    break\n"
        "        if matched is None:\n"
        "            out.append(message[position])\n"
        "            position += 1\n"
        "            continue\n"
        "        out.append(message[position : position + len(matched) + 1])\n"
        "        out.append('[redacted]')\n"
        "        position += len(matched) + 1\n"
        "        while position < text_len and not message[position].isspace():\n"
        "            position += 1\n"
        "    return ''.join(out)\n",
    ),
    mutants=(
        # Greedy: swallows the rest of the message after the first credential.
        "_NAMES = ('token', 'key', 'secret', 'password')\n\n\n"
        "def redact(message: str) -> str:\n"
        '    """Hide credential values in a message before it is logged."""\n'
        "    lowered = message.lower()\n"
        "    for name in _NAMES:\n"
        "        index = lowered.find(name + '=')\n"
        "        if index != -1:\n"
        "            return message[: index + len(name) + 1] + '[redacted]'\n"
        "    return message\n",
        # Only handles 'token', missing the other credential names.
        "def redact(message: str) -> str:\n"
        '    """Hide credential values in a message before it is logged."""\n'
        "    out = []\n"
        "    position = 0\n"
        "    while position < len(message):\n"
        "        if message[position:].lower().startswith('token=') and (\n"
        "            position == 0 or not message[position - 1].isalnum()\n"
        "        ):\n"
        "            out.append(message[position : position + 6])\n"
        "            out.append('[redacted]')\n"
        "            position += 6\n"
        "            while position < len(message) and not message[position].isspace():\n"
        "                position += 1\n"
        "            continue\n"
        "        out.append(message[position])\n"
        "        position += 1\n"
        "    return ''.join(out)\n",
        # Case-sensitive, so an uppercase credential name leaks.
        "_NAMES = ('token', 'key', 'secret', 'password')\n\n\n"
        "def redact(message: str) -> str:\n"
        '    """Hide credential values in a message before it is logged."""\n'
        "    out = []\n"
        "    position = 0\n"
        "    while position < len(message):\n"
        "        matched = None\n"
        "        if position == 0 or not message[position - 1].isalnum():\n"
        "            for name in _NAMES:\n"
        "                if message[position:].startswith(name + '='):\n"
        "                    matched = name\n"
        "                    break\n"
        "        if matched is None:\n"
        "            out.append(message[position])\n"
        "            position += 1\n"
        "            continue\n"
        "        out.append(message[position : position + len(matched) + 1])\n"
        "        out.append('[redacted]')\n"
        "        position += len(matched) + 1\n"
        "        while position < len(message) and not message[position].isspace():\n"
        "            position += 1\n"
        "    return ''.join(out)\n",
        # No boundary guard, so 'mytoken=' is treated as a credential.
        "_NAMES = ('token', 'key', 'secret', 'password')\n\n\n"
        "def redact(message: str) -> str:\n"
        '    """Hide credential values in a message before it is logged."""\n'
        "    out = []\n"
        "    position = 0\n"
        "    while position < len(message):\n"
        "        matched = None\n"
        "        tail = message[position:].lower()\n"
        "        for name in _NAMES:\n"
        "            if tail.startswith(name + '='):\n"
        "                matched = name\n"
        "                break\n"
        "        if matched is None:\n"
        "            out.append(message[position])\n"
        "            position += 1\n"
        "            continue\n"
        "        out.append(message[position : position + len(matched) + 1])\n"
        "        out.append('[redacted]')\n"
        "        position += len(matched) + 1\n"
        "        while position < len(message) and not message[position].isspace():\n"
        "            position += 1\n"
        "    return ''.join(out)\n",
    ),
    public_test=(
        "import unittest\n\nfrom diagnostics import scrub\n\n\n"
        "class PublicScrubCheck(unittest.TestCase):\n"
        "    def test_token_value_is_hidden(self):\n"
        "        self.assertEqual(\n"
        "            scrub.redact('using token=abc123'),\n"
        "            'using token=[redacted]',\n"
        "        )\n\n"
        "    def test_text_without_credentials_is_unchanged(self):\n"
        "        self.assertEqual(scrub.redact('plain message'), 'plain message')\n\n"
        "    def test_text_after_a_credential_is_kept(self):\n"
        "        self.assertEqual(\n"
        "            scrub.redact('token=abc then continue'),\n"
        "            'token=[redacted] then continue',\n"
        "        )\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom diagnostics import scrub\n\n\n"
        "class HiddenScrubAcceptance(unittest.TestCase):\n"
        "    def test_each_credential_name_is_redacted(self):\n"
        "        for name in ('token', 'key', 'secret', 'password'):\n"
        "            self.assertEqual(\n"
        "                scrub.redact(name + '=hunter2'),\n"
        "                name + '=[redacted]',\n"
        "                name,\n"
        "            )\n\n"
        "    def test_credential_names_are_matched_regardless_of_case(self):\n"
        "        self.assertEqual(scrub.redact('TOKEN=abc'), 'TOKEN=[redacted]')\n"
        "        self.assertEqual(scrub.redact('Secret=abc'), 'Secret=[redacted]')\n\n"
        "    def test_only_up_to_the_next_space_is_removed(self):\n"
        "        self.assertEqual(\n"
        "            scrub.redact('a token=abc b'), 'a token=[redacted] b'\n"
        "        )\n\n"
        "    def test_every_occurrence_is_redacted(self):\n"
        "        self.assertEqual(\n"
        "            scrub.redact('token=a key=b'),\n"
        "            'token=[redacted] key=[redacted]',\n"
        "        )\n\n"
        "    def test_empty_value_still_reports_redaction(self):\n"
        "        self.assertEqual(scrub.redact('token='), 'token=[redacted]')\n\n"
        "    def test_name_embedded_in_a_longer_word_is_left_alone(self):\n"
        "        self.assertEqual(scrub.redact('mytoken=abc'), 'mytoken=abc')\n\n"
        "    def test_text_without_credentials_is_unchanged(self):\n"
        "        self.assertEqual(scrub.redact('no secrets here'), 'no secrets here')\n"
        "        self.assertEqual(scrub.redact(''), '')\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "diagnostics/scrub.py exposes redact(message), which hides credential "
        "values in text before it is written to a log.\n\n"
        "The credential names are 'token', 'key', 'secret' and 'password'. "
        "Wherever one of those names is followed directly by '=', the value after "
        "the '=' is replaced with the literal text '[redacted]'. The name itself "
        "and the '=' are kept. A value ends at the next whitespace character, so "
        "only the credential is removed and the rest of the message survives. "
        "Names are recognised regardless of letter case, and every occurrence in "
        "the message is redacted, not just the first. A name that is part of a "
        "longer word, such as 'mytoken=', is not a credential and is left alone. "
        "An empty value is still reported as redacted. Text containing no "
        "credential is returned unchanged."
    ),
    baseline_behavior=(
        "redact handles only the lowercase token credential marker and replaces everything from "
        "there to the end of the message, so other credential names leak and any "
        "text following the credential is destroyed"
    ),
    target_behavior=(
        "redact replaces the value after every occurrence of token, key, secret "
        "or password, matched regardless of case and only at a word boundary, "
        "stopping at the next whitespace so the rest of the message survives"
    ),
    success_criteria=(
        "each of the four credential names has its value replaced",
        "credential names are recognised regardless of letter case",
        "redaction stops at the next whitespace rather than the end of the text",
        "every occurrence in the message is redacted, not only the first",
        "a credential written with an empty value is still reported as redacted",
        "a credential name embedded in a longer word is not redacted",
        "text containing no credential is returned unchanged",
    ),
)

ERROR_TASKS: tuple[ContractTask, ...] = (_RETRYABLE, _REDACT)
