from __future__ import annotations

import unittest

from backend.envelope import EnvelopeValidationError, validate_envelope


class EnvelopeValidationTests(unittest.TestCase):
    def test_valid_envelope_passes(self) -> None:
        envelope = {
            "status": "PASS",
            "messages_for_user": [],
            "artifacts": [
                {
                    "type": "summary",
                    "ref": "stub://artifact/abc",
                    "version": "v1",
                    "quality": "stub",
                }
            ],
            "context_delta": {
                "decisions": [],
                "adrs": [],
                "open_questions": [],
                "facts": [],
                "assumptions": [],
            },
            "metrics": {"latency_ms": 1},
        }
        validate_envelope(envelope)

    def test_missing_quality_fails(self) -> None:
        envelope = {
            "status": "PASS",
            "artifacts": [{"type": "summary", "ref": "x", "version": "v1"}],
            "context_delta": {},
        }
        with self.assertRaises(EnvelopeValidationError):
            validate_envelope(envelope)


if __name__ == "__main__":
    unittest.main()

