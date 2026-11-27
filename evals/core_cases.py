"""Injected synthetic faults in trusted fixture repositories. Not model accuracy."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from repofix.domain.models import Action, RepairPlan, Repository
from repofix.models.provider import ScriptedProvider


NUMERIC_HELPERS = '''def clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def average(values: list[float]) -> float:
    return sum(values) / len(values)


def pages(total: int, size: int) -> int:
    return (total + size - 1) // size


def discount(amount: float, percent: float) -> float:
    return round(amount * (1 - percent / 100), 2)


def parse_int(value: str) -> int:
    return int(value.strip(), 10)


def ratio(units: int) -> float:
    return units / 100
'''
NUMERIC_API = '''from numberkit.helpers import ratio


def percentage(units: int) -> float:
    return round(ratio(units), 2)
'''
TEXT_HELPERS = '''import re


def normalize(value: str) -> str:
    return re.sub(r"\\s+", "-", value.strip().lower())


def unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))


def has_prefix(value: str, prefix: str) -> bool:
    return value.casefold().startswith(prefix.casefold())


def tokens(value: str) -> list[str]:
    return value.split()
'''
TEXT_API = '''from textkit.helpers import normalize


def slug(value: str) -> str:
    return normalize(value)
'''
COLLECTION_HELPERS = '''def chunk(values: list, size: int) -> list[list]:
    return [values[i:i + size] for i in range(0, len(values), size)]


def flatten(values: list) -> list:
    result = []
    for item in values:
        if isinstance(item, list):
            result.extend(flatten(item))
        else:
            result.append(item)
    return result


def unique_by(items: list, key) -> list:
    seen, result = set(), []
    for item in items:
        marker = key(item)
        if marker not in seen:
            seen.add(marker)
            result.append(item)
    return result


def index_by(items: list, key) -> dict:
    return {key(item): item for item in items}


def sort_names(names: list[str]) -> list[str]:
    return sorted(names, key=lambda value: value.casefold())


def partition(values: list, predicate) -> tuple[list, list]:
    yes, no = [], []
    for item in values:
        (yes if predicate(item) else no).append(item)
    return yes, no


def merge_config(base: dict, override: dict) -> dict:
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = merge_config(result[key], value)
        else:
            result[key] = value
    return result
'''
COLLECTION_API = '''from collectionkit.helpers import chunk


def batches(values: list, size: int) -> list:
    return chunk(values, size)
'''
STRING_HELPERS = '''import re


def reverse_words(value: str) -> str:
    return " ".join(reversed(value.split()))


def is_palindrome(value: str) -> bool:
    cleaned = "".join(ch.casefold() for ch in value if ch.isalnum())
    return cleaned == cleaned[::-1]


def count_vowels(value: str) -> int:
    return sum(1 for ch in value.casefold() if ch in "aeiou")


def truncate(value: str, limit: int) -> str:
    return value if len(value) <= limit else value[:limit - 3] + "..."


def camel_to_snake(value: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", value).lower()


def common_prefix(values: list[str]) -> str:
    if not values:
        return ""
    shortest = min(values, key=len)
    for i, ch in enumerate(shortest):
        if any(value[i] != ch for value in values):
            return shortest[:i]
    return shortest


def word_count(value: str) -> int:
    return len(value.split())
'''
STRING_API = '''from stringkit.helpers import reverse_words


def backward(value: str) -> str:
    return reverse_words(value)
'''
ALGO_HELPERS = '''def binary_search(values: list[int], target: int) -> int:
    low, high = 0, len(values) - 1
    while low <= high:
        mid = (low + high) // 2
        if values[mid] == target:
            return mid
        if values[mid] < target:
            low = mid + 1
        else:
            high = mid - 1
    return -1


def fibonacci(n: int) -> int:
    a, b = 0, 1
    for _ in range(n):
        a, b = b, a + b
    return a


def gcd(a: int, b: int) -> int:
    while b:
        remainder = a % b
        a, b = b, remainder
    return abs(a)


def rotate(values: list, k: int) -> list:
    if not values:
        return []
    k %= len(values)
    return values[-k:] + values[:-k] if k else list(values)


def running_total(values: list[int]) -> list[int]:
    total, result = 0, []
    for value in values:
        total += value
        result.append(total)
    return result


def two_sum(values: list[int], target: int) -> tuple[int, int] | None:
    seen = {}
    for index, value in enumerate(values):
        if target - value in seen:
            return (seen[target - value], index)
        seen[value] = index
    return None


def is_even(value: int) -> bool:
    return value % 2 == 0
'''
ALGO_API = '''from algokit.helpers import binary_search


def find_index(values: list[int], target: int) -> int:
    return binary_search(values, target)
'''
FAMILY_FILES = {
    "numberkit": (NUMERIC_HELPERS, NUMERIC_API),
    "textkit": (TEXT_HELPERS, TEXT_API),
    "collectionkit": (COLLECTION_HELPERS, COLLECTION_API),
    "stringkit": (STRING_HELPERS, STRING_API),
    "algokit": (ALGO_HELPERS, ALGO_API),
}
FAMILY_REGRESSION = {
    "numberkit": "from numberkit.helpers import clamp\nassert clamp(0, -1, 1) == 0",
    "textkit": "from textkit.helpers import tokens\nassert tokens('a b') == ['a', 'b']",
    "collectionkit": "from collectionkit.helpers import partition\nassert partition([1, 2], lambda value: value > 1) == ([2], [1])",
    "stringkit": "from stringkit.helpers import word_count\nassert word_count('a  b c') == 3",
    "algokit": "from algokit.helpers import is_even\nassert is_even(4) and not is_even(3)",
}


@dataclass(frozen=True)
class Case:
    name: str
    family: str
    edits: tuple[tuple[str, str, str], ...]  # relative path, correct, defective
    public: str
    private: str
    issue: str


CASES = [
    Case("clamp", "numberkit", (("helpers.py", "max(low, min(high, value))", "min(low, max(high, value))"),),
         "from numberkit.helpers import clamp\nassert clamp(9, 1, 5) == 5", "from numberkit.helpers import clamp\nassert [clamp(x, -2, 3) for x in [-8, 0, 9]] == [-2, 0, 3]", "Clamp to the inclusive bounds"),
    Case("average", "numberkit", (("helpers.py", "sum(values) / len(values)", "sum(values) / (len(values) + 1)"),),
         "from numberkit.helpers import average\nassert average([2., 4.]) == 3.", "from numberkit.helpers import average\nassert average([-4., 4.]) == 0.\nassert average([7.]) == 7.", "Average must divide by the number of values"),
    Case("pages", "numberkit", (("helpers.py", "(total + size - 1) // size", "total // size"),),
         "from numberkit.helpers import pages\nassert pages(7, 3) == 3", "from numberkit.helpers import pages\nassert [pages(x, 3) for x in [0, 1, 3, 4]] == [0, 1, 1, 2]", "Count partial pages using integer arithmetic"),
    Case("discount", "numberkit", (("helpers.py", "1 - percent / 100", "percent / 100"),),
         "from numberkit.helpers import discount\nassert discount(100., 20.) == 80.", "from numberkit.helpers import discount\nassert discount(50., 0.) == 50.\nassert discount(50., 100.) == 0.", "Return final price after a percentage discount"),
    Case("decimal", "numberkit", (("helpers.py", "int(value.strip(), 10)", "int(value.strip(), 16)"),),
         "from numberkit.helpers import parse_int\nassert parse_int(' 12 ') == 12", "from numberkit.helpers import parse_int\nassert parse_int('-25') == -25\nassert parse_int('99') == 99", "Integer strings are decimal"),
    Case("cross_file", "numberkit", (("helpers.py", "units / 100", "units / 10"), ("api.py", "round(ratio(units), 2)", "round(ratio(units), 0)")),
         "from numberkit.api import percentage\nassert percentage(25) == .25", "from numberkit.api import percentage\nassert percentage(7) == .07\nassert percentage(150) == 1.5", "Convert integer percent units to a ratio rounded to two decimals; repair helper and caller"),
    Case("slug", "textkit", (("helpers.py", 'return re.sub(r"\\s+", "-", value.strip().lower())', 'return re.sub(r"\\s+", "-", value)'),),
         "from textkit.api import slug\nassert slug(' Hello World ') == 'hello-world'", "from textkit.api import slug\nassert slug(' A\\tB  C ') == 'a-b-c'\nassert slug('') == ''", "Normalize whitespace and case in slugs"),
    Case("stable_unique", "textkit", (("helpers.py", "list(dict.fromkeys(values))", "sorted(set(values))"),),
         "from textkit.helpers import unique\nassert unique(['b', 'a', 'b']) == ['b', 'a']", "from textkit.helpers import unique\nassert unique(['z', 'x', 'z', 'y']) == ['z', 'x', 'y']\nassert unique([]) == []", "Deduplication preserves first occurrence order"),
    Case("prefix", "textkit", (("helpers.py", "value.casefold().startswith(prefix.casefold())", "value.startswith(prefix)"),),
         "from textkit.helpers import has_prefix\nassert has_prefix('HELLO', 'he')", "from textkit.helpers import has_prefix\nassert has_prefix('Straße', 'STRASS')\nassert not has_prefix('abc', 'd')", "Prefix comparison is Unicode case insensitive"),
    Case("tokens", "textkit", (("helpers.py", "value.split()", 'value.split(" ")'),),
         "from textkit.helpers import tokens\nassert tokens('a  b') == ['a', 'b']", "from textkit.helpers import tokens\nassert tokens(' a\\tb\\nc ') == ['a', 'b', 'c']\nassert tokens('') == []", "Split all whitespace without empty tokens"),
    Case("import", "textkit", (("api.py", "import normalize", "import normalise"),),
         "from textkit.api import slug\nassert slug(' A ') == 'a'", "from textkit.api import slug\nassert slug('A B') == 'a-b'", "Repair internal symbol import after a rename"),
    Case("syntax", "textkit", (("api.py", "def slug(value: str) -> str:", "def slug(value: str) -> str"),),
         "from textkit.api import slug\nassert slug(' A ') == 'a'", "from textkit.api import slug\nassert slug('A B') == 'a-b'", "Repair source syntax error that prevents pytest collection"),
    Case("chunk", "collectionkit", (("helpers.py", "range(0, len(values), size)", "range(0, len(values), size + 1)"),),
         "from collectionkit.helpers import chunk\nassert chunk([1, 2, 3, 4, 5], 2) == [[1, 2], [3, 4], [5]]",
         "from collectionkit.helpers import chunk\nassert chunk([], 3) == []\nassert chunk([1], 3) == [[1]]\nassert chunk([1, 2, 3, 4], 2) == [[1, 2], [3, 4]]",
         "Split values into consecutive chunks of the requested size; the last chunk may be shorter"),
    Case("flatten", "collectionkit", (("helpers.py", "result.extend(flatten(item))", "result.extend(item)"),),
         "from collectionkit.helpers import flatten\nassert flatten([1, [2, [3]]]) == [1, 2, 3]",
         "from collectionkit.helpers import flatten\nassert flatten([]) == []\nassert flatten([[1], [2, [3, 4]]]) == [1, 2, 3, 4]",
         "Flatten arbitrarily nested lists into one list while preserving order"),
    Case("unique_by", "collectionkit", (("helpers.py", "seen.add(marker)", "pass"),),
         "from collectionkit.helpers import unique_by\nassert unique_by([3, 1, 3, 2, 1], lambda value: value) == [3, 1, 2]",
         "from collectionkit.helpers import unique_by\nassert unique_by([], lambda value: value) == []\nassert unique_by(['a', 'A'], lambda value: value.lower()) == ['a']",
         "Keep the first item for each key and preserve input order"),
    Case("index_by", "collectionkit", (("helpers.py", "{key(item): item for item in items}", "{key(item): item for item in reversed(items)}"),),
         "from collectionkit.helpers import index_by\nitems = [{'id': 1, 'v': 'a'}, {'id': 1, 'v': 'b'}]\nassert index_by(items, lambda item: item['id'])[1]['v'] == 'b'",
         "from collectionkit.helpers import index_by\nassert index_by([], lambda item: item['id']) == {}\nitems = [{'id': 1, 'v': 'a'}, {'id': 2, 'v': 'b'}]\nassert index_by(items, lambda item: item['id'])[2]['v'] == 'b'",
         "Build a mapping from key to item; when keys repeat, the last item wins"),
    Case("sort_names", "collectionkit", (("helpers.py", "sorted(names, key=lambda value: value.casefold())", "sorted(names, key=len)"),),
         "from collectionkit.helpers import sort_names\nassert sort_names(['bob', 'Alice', 'alice']) == ['Alice', 'alice', 'bob']",
         "from collectionkit.helpers import sort_names\nassert sort_names([]) == []\nassert sort_names(['Zoe', 'adam']) == ['adam', 'Zoe']",
         "Sort names case-insensitively, keeping the original order for equal keys"),
    Case("merge_config", "collectionkit", (("helpers.py", "    result = dict(base)\n    for key, value in override.items():\n        if isinstance(value, dict) and isinstance(result.get(key), dict):\n            result[key] = merge_config(result[key], value)\n        else:\n            result[key] = value\n    return result", "    return {**base, **override}"),),
         "from collectionkit.helpers import merge_config\nassert merge_config({'a': 1, 'n': {'x': 1, 'y': 2}}, {'n': {'y': 3}}) == {'a': 1, 'n': {'x': 1, 'y': 3}}",
         "from collectionkit.helpers import merge_config\nassert merge_config({}, {'a': 1}) == {'a': 1}\nassert merge_config({'n': {'x': 1}}, {'n': 5}) == {'n': 5}",
         "Deep-merge nested dictionaries; override wins on scalar conflicts and inputs stay unchanged"),
    Case("reverse_words", "stringkit", (("helpers.py", '" ".join(reversed(value.split()))', '" ".join(value.split())'),),
         "from stringkit.helpers import reverse_words\nassert reverse_words('a  b c') == 'c b a'",
         "from stringkit.helpers import reverse_words\nassert reverse_words('  one   two  ') == 'two one'\nassert reverse_words('') == ''",
         "Reverse word order and normalize whitespace"),
    Case("is_palindrome", "stringkit",
         (("helpers.py", '    cleaned = "".join(ch.casefold() for ch in value if ch.isalnum())\n    return cleaned == cleaned[::-1]',
           '    return value == value[::-1]'),),
         "from stringkit.helpers import is_palindrome\nassert is_palindrome('A man, a plan, a canal, Panama')",
         "from stringkit.helpers import is_palindrome\nassert is_palindrome('Noon')\nassert not is_palindrome('nope')\nassert is_palindrome('Was it a car or a cat I saw?')",
         "Compare phrases as case-insensitive alphanumeric palindromes"),
    Case("count_vowels", "stringkit",
         (("helpers.py", '    return sum(1 for ch in value.casefold() if ch in "aeiou")',
           '    return sum(1 for ch in value if ch in "aeiou")'),),
         "from stringkit.helpers import count_vowels\nassert count_vowels('AEIOU') == 5",
         "from stringkit.helpers import count_vowels\nassert count_vowels('Rhythm') == 0\nassert count_vowels('AeiOu') == 5\nassert count_vowels('') == 0",
         "Count vowels case-insensitively"),
    Case("truncate", "stringkit",
         (("helpers.py", '    return value if len(value) <= limit else value[:limit - 3] + "..."',
           '    return value if len(value) <= limit else value[:limit]'),),
         "from stringkit.helpers import truncate\nassert truncate('abcdefghij', 8) == 'abcde...'",
         "from stringkit.helpers import truncate\nassert truncate('short', 10) == 'short'\nassert truncate('abcdef', 5) == 'ab...'\nassert len(truncate('x' * 20, 7)) == 7",
         "Shorten long strings to a fixed width with an ellipsis"),
    Case("camel_to_snake", "stringkit",
         (("helpers.py", '    return re.sub(r"(?<!^)(?=[A-Z])", "_", value).lower()',
           '    return re.sub(r"(?<!^)(?=[A-Z])", "_", value)'),),
         "from stringkit.helpers import camel_to_snake\nassert camel_to_snake('HTTPServer') == 'h_t_t_p_server'",
         "from stringkit.helpers import camel_to_snake\nassert camel_to_snake('myVarName') == 'my_var_name'\nassert camel_to_snake('A') == 'a'\nassert camel_to_snake('') == ''",
         "Convert CamelCase identifiers to lower snake_case"),
    Case("common_prefix", "stringkit", (("helpers.py", "            return shortest[:i]", "            return shortest[:i + 1]"),),
         "from stringkit.helpers import common_prefix\nassert common_prefix(['flower', 'flow', 'flight']) == 'fl'",
         "from stringkit.helpers import common_prefix\nassert common_prefix(['abc', 'ab', 'a']) == 'a'\nassert common_prefix([]) == ''\nassert common_prefix(['x', 'x']) == 'x'",
         "Return the longest common prefix of all strings"),
    Case("binary_search", "algokit",
         (("helpers.py", "        if values[mid] == target:", "        if values[mid] == target + 1:"),),
         "from algokit.helpers import binary_search\nassert binary_search([1, 3, 5, 7], 5) == 2",
         "from algokit.helpers import binary_search\nassert binary_search([], 1) == -1\nassert binary_search([1, 3, 5], 3) == 1\nassert binary_search([1, 3, 5], 4) == -1",
         "Return the index of a target in a sorted list or -1"),
    Case("fibonacci", "algokit", (("helpers.py", "        a, b = b, a + b", "        a, b = b, a"),),
         "from algokit.helpers import fibonacci\nassert fibonacci(10) == 55",
         "from algokit.helpers import fibonacci\nassert fibonacci(0) == 0\nassert fibonacci(1) == 1\nassert fibonacci(7) == 13",
         "Compute the n-th Fibonacci number iteratively"),
    Case("gcd", "algokit", (("helpers.py", "    return abs(a)", "    return b"),),
         "from algokit.helpers import gcd\nassert gcd(12, 8) == 4",
         "from algokit.helpers import gcd\nassert gcd(7, 3) == 1\nassert gcd(0, 5) == 5\nassert gcd(100, 10) == 10",
         "Compute the greatest common divisor with Euclid's algorithm"),
    Case("rotate", "algokit",
         (("helpers.py", "    return values[-k:] + values[:-k] if k else list(values)",
           "    return values[:k] + values[k:] if k else list(values)"),),
         "from algokit.helpers import rotate\nassert rotate([1, 2, 3, 4, 5], 2) == [4, 5, 1, 2, 3]",
         "from algokit.helpers import rotate\nassert rotate([1, 2, 3], 0) == [1, 2, 3]\nassert rotate([1, 2, 3], 5) == [2, 3, 1]\nassert rotate([], 3) == []",
         "Rotate a list to the right by k positions"),
    Case("running_total", "algokit", (("helpers.py", "        total += value", "        total = value"),),
         "from algokit.helpers import running_total\nassert running_total([1, 2, 3]) == [1, 3, 6]",
         "from algokit.helpers import running_total\nassert running_total([]) == []\nassert running_total([5]) == [5]\nassert running_total([2, -2, 4]) == [2, 0, 4]",
         "Return prefix sums of the input numbers"),
    Case("two_sum", "algokit",
         (("helpers.py", "            return (seen[target - value], index)", "            return (index, seen[target - value])"),),
         "from algokit.helpers import two_sum\nassert two_sum([2, 7, 11, 15], 9) == (0, 1)",
         "from algokit.helpers import two_sum\nassert two_sum([1, 2, 3], 6) is None\nassert two_sum([3, 3], 6) == (0, 1)\nassert two_sum([], 0) is None",
         "Return the first index pair summing to target, or None"),
]


def _test(body: str) -> str:
    # Import inside the test makes import failures visible as regular test failures;
    # import/syntax cases also have a collection-time import below for exit-code-2 coverage.
    return "def test_contract():\n" + "\n".join("    " + line for line in body.splitlines()) + "\n"


def materialize(parent: Path, case: Case) -> tuple[Repository, ScriptedProvider]:
    root = parent / case.name
    package = root / "src" / case.family
    tests, private = root / "tests", parent / (case.name + "-private")
    package.mkdir(parents=True)
    tests.mkdir()
    private.mkdir()
    helper_source, api_source = FAMILY_FILES[case.family]
    source = {"helpers.py": helper_source, "api.py": api_source}
    for path, good, bad in case.edits:
        assert source[path].count(good) == 1
        source[path] = source[path].replace(good, bad, 1)
    for path, text in source.items():
        (package / path).write_text(text, encoding="utf-8", newline="")
    (package / "__init__.py").write_text("")
    # Explicit fixture policy avoids platform executable-bit rules on Windows bind mounts.
    # Agent edits cannot alter this configuration; F401 and source error rules remain enforced.
    (root / "pyproject.toml").write_text('[tool.ruff.lint]\nselect = ["E4", "E7", "E9", "F"]\n', encoding="utf-8")
    public = _test(case.public)
    if case.name in {"import", "syntax"}:
        public = "from textkit.api import slug\n\n" + public
    (tests / "test_target.py").write_text(public, encoding="utf-8")
    (tests / "test_regression.py").write_text("def test_stable_python_behavior():\n    assert sum([1, 2, 3]) == 6\n", encoding="utf-8")
    (private / "test_contract.py").write_text(_test(case.private), encoding="utf-8")
    # Real source regression independent of the targeted function (when import remains valid).
    if case.name not in {"import", "syntax"}:
        body = ("from numberkit.helpers import parse_int\nassert parse_int('1') == 1"
                if case.name == "clamp" else FAMILY_REGRESSION[case.family])
        (tests / "test_regression.py").write_text(_test(body), encoding="utf-8")
    paths = list(dict.fromkeys(f"src/{case.family}/{path}" for path, _, _ in case.edits))
    plan = RepairPlan(hypothesis=case.issue, evidence=["tests/test_target.py:1"], target_files=paths,
                      steps=["Inspect source", "Correct the defective behavior"], validation=["tests/test_target.py", "tests/test_regression.py"])
    actions = [Action(kind="update_plan", plan=plan), *[Action(kind="read_file", path=path) for path in paths]]
    actions += [Action(kind="replace_text", path=f"src/{case.family}/{path}", old=bad, new=good) for path, good, bad in case.edits]
    actions.append(Action(kind="finish"))
    repo = Repository(path=str(root.resolve()), snapshot=True, target_tests=["tests/test_target.py"],
                      regression_tests=["tests/test_regression.py"], hidden_tests=str(private.resolve()))
    return repo, ScriptedProvider(actions)
