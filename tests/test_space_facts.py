import datetime
import unittest

from cogs.space_facts import FACTS, fact_for_day, load_facts


class LoadFactsTests(unittest.TestCase):
    def test_facts_file_has_many_unique_entries(self):
        facts = load_facts()
        self.assertGreater(len(facts), 100)
        self.assertEqual(len(facts), len(set(facts)))

    def test_facts_are_nonempty_strings(self):
        for fact in FACTS:
            self.assertIsInstance(fact, str)
            self.assertTrue(fact.strip())


class FactForDayTests(unittest.TestCase):
    def test_deterministic_for_same_date(self):
        date = datetime.date(2026, 1, 1)
        self.assertEqual(fact_for_day(FACTS, date), fact_for_day(FACTS, date))

    def test_different_dates_within_a_cycle_do_not_repeat(self):
        # Pull one fact per day for a full cycle and confirm none repeat until
        # the cycle wraps around, i.e. the rotation covers every fact once.
        start = datetime.date(2026, 1, 1)
        seen = set()
        for offset in range(len(FACTS)):
            date = start + datetime.timedelta(days=offset)
            fact = fact_for_day(FACTS, date)
            self.assertNotIn(fact, seen)
            seen.add(fact)
        self.assertEqual(len(seen), len(FACTS))

    def test_cycle_wraps_around_after_full_rotation(self):
        start = datetime.date(2026, 1, 1)
        end = start + datetime.timedelta(days=len(FACTS))
        self.assertEqual(fact_for_day(FACTS, start), fact_for_day(FACTS, end))

    def test_different_seeds_can_give_different_orders(self):
        date = datetime.date(2026, 6, 1)
        # Not guaranteed for every date/list, but true for this fixed sample —
        # confirms the seed actually affects the rotation order.
        self.assertNotEqual(
            fact_for_day(FACTS, date, seed=1), fact_for_day(FACTS, date, seed=2)
        )

    def test_empty_facts_list_raises(self):
        with self.assertRaises(ValueError):
            fact_for_day([], datetime.date(2026, 1, 1))


if __name__ == "__main__":
    unittest.main()
