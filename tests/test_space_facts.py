import random
import re
import unittest

from cogs.space_facts import BANKS, TEMPLATES, generate_fact


def _template_pattern(template: str) -> re.Pattern:
    """Turn a `{placeholder}` template into a regex that matches any filled-in fact."""
    parts = re.split(r"(\{\w+\})", template)
    pattern = "".join(
        r".+?" if re.fullmatch(r"\{\w+\}", part) else re.escape(part)
        for part in parts
    )
    return re.compile(f"^{pattern}$")


class GenerateFactTests(unittest.TestCase):
    def test_deterministic_with_seeded_rng(self):
        rng1 = random.Random(42)
        rng2 = random.Random(42)
        self.assertEqual(generate_fact(rng1), generate_fact(rng2))

    def test_no_leftover_placeholders(self):
        rng = random.Random(1)
        for _ in range(200):
            fact = generate_fact(rng)
            self.assertNotIn("{", fact)
            self.assertNotIn("}", fact)

    def test_every_template_is_reachable(self):
        # A big enough sample should exercise every template at least once.
        patterns = [_template_pattern(template) for template, _keys in TEMPLATES]
        rng = random.Random(7)
        seen = set()
        for _ in range(2000):
            fact = generate_fact(rng)
            matches = [i for i, pattern in enumerate(patterns) if pattern.match(fact)]
            self.assertEqual(len(matches), 1, f"fact matched {len(matches)} templates: {fact!r}")
            seen.add(matches[0])
        self.assertEqual(len(seen), len(TEMPLATES))

    def test_all_bank_keys_used_by_some_template(self):
        used_keys = {key for _template, keys in TEMPLATES for key in keys}
        self.assertEqual(used_keys, set(BANKS.keys()))


if __name__ == "__main__":
    unittest.main()
