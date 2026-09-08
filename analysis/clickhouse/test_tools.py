import unittest

from load import ClickHouse


class ClientScopeTests(unittest.TestCase):
    def test_only_owned_database_identifiers(self):
        for name in [
            "default",
            "system",
            "otel",
            "spraypoint_x; DROP DATABASE otel",
            "spraypoint_x.y",
            "spraypoint_x'",
            "spraypoint_",
            "spraypoint_../",
        ]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                ClickHouse(name)

    def test_valid_scoped_names(self):
        for name in ["spraypoint_small_v1", "spraypoint_research_2026"]:
            self.assertEqual(ClickHouse(name).database, name)


if __name__ == "__main__":
    unittest.main()
