"""Cross-module invariant and ordering tasks."""

from __future__ import annotations

from benchmarks.contract_suite.spec import ContractTask

_SLUG = ContractTask(
    task_id="slug-collapse-and-trim",
    difficulty="simple",
    behaviour_family="text-normalisation",
    module_path="naming/slugs.py",
    public_test_path="test_slugs_public.py",
    hidden_test_path="test_slugs_hidden.py",
    baseline=(
        "def slugify(title: str) -> str:\n"
        '    """Turn a human title into a lowercase hyphenated identifier."""\n'
        "    return title.lower().replace(' ', '-')\n"
    ),
    reference=(
        "def slugify(title: str) -> str:\n"
        '    """Turn a human title into a lowercase hyphenated identifier."""\n'
        "    kept = []\n"
        "    for character in title.lower():\n"
        "        if character.isalnum():\n"
        "            kept.append(character)\n"
        "        else:\n"
        "            kept.append('-')\n"
        "    pieces = [piece for piece in ''.join(kept).split('-') if piece]\n"
        "    return '-'.join(pieces)\n"
    ),
    alternates=(
        "def slugify(title: str) -> str:\n"
        '    """Turn a human title into a lowercase hyphenated identifier."""\n'
        "    words = []\n"
        "    current = ''\n"
        "    for character in title.lower():\n"
        "        if character.isalnum():\n"
        "            current += character\n"
        "        elif current:\n"
        "            words.append(current)\n"
        "            current = ''\n"
        "    if current:\n"
        "        words.append(current)\n"
        "    return '-'.join(words)\n",
        r"import re" "\n\n"
        r"_NON_WORD = re.compile(r'[^a-z0-9]+')" "\n\n\n"
        r"def slugify(title: str) -> str:" "\n"
        r'    """Turn a human title into a lowercase hyphenated identifier."""' "\n"
        r"    return _NON_WORD.sub('-', title.lower()).strip('-')" "\n",
    ),
    mutants=(
        # Runs of separators collapse into multiple hyphens.
        "def slugify(title: str) -> str:\n"
        '    """Turn a human title into a lowercase hyphenated identifier."""\n'
        "    return ''.join(\n"
        "        c if c.isalnum() else '-' for c in title.lower()\n"
        "    ).strip('-')\n",
        # Leading and trailing hyphens are kept.
        "def slugify(title: str) -> str:\n"
        '    """Turn a human title into a lowercase hyphenated identifier."""\n'
        "    kept = ''.join(c if c.isalnum() else '-' for c in title.lower())\n"
        "    pieces = [p for p in kept.split('-') if p]\n"
        "    return '-' + '-'.join(pieces) if kept.startswith('-') else '-'.join(pieces)\n",
        # Punctuation is dropped rather than becoming a separator.
        "def slugify(title: str) -> str:\n"
        '    """Turn a human title into a lowercase hyphenated identifier."""\n'
        "    kept = ''.join(\n"
        "        c if c.isalnum() else ('-' if c.isspace() else '') for c in title.lower()\n"
        "    )\n"
        "    return '-'.join(p for p in kept.split('-') if p)\n",
        # Letter case is not folded.
        "def slugify(title: str) -> str:\n"
        '    """Turn a human title into a lowercase hyphenated identifier."""\n'
        "    kept = ''.join(c if c.isalnum() else '-' for c in title)\n"
        "    return '-'.join(p for p in kept.split('-') if p)\n",
    ),
    public_test=(
        "import unittest\n\nfrom naming import slugs\n\n\n"
        "class PublicSlugCheck(unittest.TestCase):\n"
        "    def test_words_are_hyphenated(self):\n"
        "        self.assertEqual(slugs.slugify('Hello World'), 'hello-world')\n\n"
        "    def test_runs_of_spaces_collapse(self):\n"
        "        self.assertEqual(slugs.slugify('a   b'), 'a-b')\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    hidden_test=(
        "import unittest\n\nfrom naming import slugs\n\n\n"
        "class HiddenSlugAcceptance(unittest.TestCase):\n"
        "    def test_letter_case_is_folded(self):\n"
        "        self.assertEqual(slugs.slugify('HELLO'), 'hello')\n\n"
        "    def test_runs_of_separators_collapse_to_one_hyphen(self):\n"
        "        self.assertEqual(slugs.slugify('a   b'), 'a-b')\n"
        "        self.assertEqual(slugs.slugify('a---b'), 'a-b')\n"
        "        self.assertEqual(slugs.slugify('a, b'), 'a-b')\n\n"
        "    def test_punctuation_separates_rather_than_joining(self):\n"
        "        self.assertEqual(slugs.slugify('read/write'), 'read-write')\n"
        "        self.assertEqual(slugs.slugify(\"it's here\"), 'it-s-here')\n\n"
        "    def test_leading_and_trailing_separators_are_removed(self):\n"
        "        self.assertEqual(slugs.slugify('  spaced  '), 'spaced')\n"
        "        self.assertEqual(slugs.slugify('--edge--'), 'edge')\n\n"
        "    def test_digits_are_kept(self):\n"
        "        self.assertEqual(slugs.slugify('Chapter 12'), 'chapter-12')\n\n"
        "    def test_input_with_no_alphanumerics_yields_empty_string(self):\n"
        "        self.assertEqual(slugs.slugify('---'), '')\n"
        "        self.assertEqual(slugs.slugify(''), '')\n\n\n"
        'if __name__ == "__main__":\n    unittest.main()\n'
    ),
    statement=(
        "naming/slugs.py exposes slugify(title), which turns a human-written title "
        "into an identifier safe for use in a URL.\n\n"
        "Letters are folded to lower case and digits are kept. Every other "
        "character, whether whitespace or punctuation, acts as a separator and "
        "becomes a single hyphen; a run of separators collapses to one hyphen "
        "rather than several, so 'a   b' and 'a---b' both give 'a-b'. Punctuation "
        "separates the words around it rather than joining them, so 'read/write' "
        "gives 'read-write'. Hyphens never appear at the start or end of the "
        "result. A title with no letters or digits at all yields the empty string."
    ),
    baseline_behavior=(
        "slugify lower-cases the title and turns single spaces into hyphens, so "
        "punctuation survives untouched, runs of separators become runs of hyphens, "
        "and leading or trailing separators are left in place"
    ),
    target_behavior=(
        "slugify folds case, keeps alphanumerics, turns any run of other characters "
        "into a single hyphen, and never leaves a hyphen at either end"
    ),
    success_criteria=(
        "letters are folded to lower case",
        "a run of separators collapses to a single hyphen",
        "punctuation separates the surrounding words rather than being kept",
        "hyphens do not appear at the start or end of the result",
        "digits are preserved",
        "input with no letters or digits yields the empty string",
    ),
)

INVARIANT_TASKS: tuple[ContractTask, ...] = (_SLUG,)
