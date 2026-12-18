"""Payload-shape diagnostics: key names only, never values."""
import unittest

from src.adapters.base import payload_shape, stated_samples
from src.adapters.openai_compat import stated_metadata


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


class StatedSamplesTest(unittest.TestCase):
    def test_first_sample_per_key_truncated(self):
        rows = [{"context_window": "128k"}, {"context_window": 8192}]
        self.assertEqual(stated_samples(rows, ("context_window",)),
                         {"context_window": "'128k'"})


class ModalitiesDictTest(unittest.TestCase):
    """Kenari shape (sweep 50308549677): modalities {input, output}."""

    def test_vision_from_modalities_dict(self):
        raw = {"id": "m", "modalities": {"input": ["text", "image"],
                                         "output": ["text"]}}
        self.assertIs(stated_metadata(raw, "m")["supports_vision"], True)
        raw["modalities"]["input"] = ["text"]
        self.assertIs(stated_metadata(raw, "m")["supports_vision"], False)

    def test_function_call_boolean_is_tools(self):
        raw = {"id": "m", "function_call": True}
        self.assertIs(stated_metadata(raw, "m")["supports_tools"], True)


if __name__ == "__main__":
    unittest.main()
