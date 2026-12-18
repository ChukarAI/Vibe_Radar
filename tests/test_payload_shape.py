"""Payload-shape diagnostics: key names only, never values."""
import unittest

from src.adapters.base import payload_shape


class PayloadShapeTest(unittest.TestCase):
    def test_keys_nested_and_property_ids(self):
        rows = [
            {"id": "m1", "context_length": 8192,
             "architecture": {"modality": "text+image"},
             "properties": [{"property_id": "context_window",
                             "value": "131072"}]},
            {"id": "m2", "capabilities": {"vision": True}},
        ]
        self.assertEqual(payload_shape(rows), [
            "architecture", "architecture.modality", "capabilities",
            "capabilities.vision", "context_length", "id", "properties",
            "properties:context_window",
        ])

    def test_values_never_leak(self):
        rows = [{"id": "m", "api_key": "sk-secret-value",
                 "nested": {"token": "also-secret"}}]
        shape = ",".join(payload_shape(rows))
        self.assertNotIn("sk-secret-value", shape)
        self.assertNotIn("also-secret", shape)

    def test_junk_rows_ignored(self):
        self.assertEqual(payload_shape([None, "x", 3, {}]), [])
        self.assertEqual(payload_shape(None), [])


if __name__ == "__main__":
    unittest.main()
