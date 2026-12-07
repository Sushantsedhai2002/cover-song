import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf

from cover import SR, finish_vocals, prepare_vocal_tracks


class VocalSourceTests(unittest.TestCase):
    def test_lead_mode_keeps_existing_backing_options(self):
        for backing in ("drop", "keep", "convert"):
            stems = [{"vocals": "lead.wav", "instrumental": "backing.wav"},
                     {"noreverb": "dry_lead.wav"}, {"noreverb": "dry_backing.wav"}]
            with self.subTest(backing=backing), patch("cover.separate", side_effect=stems) as separate:
                tracks = prepare_vocal_tracks({"vocals": "full.wav"}, "/unused", "cpu",
                                              backing=backing)
                self.assertEqual(tracks["lead"], {"dry": "dry_lead.wav", "wet": "lead.wav"})
                if backing == "drop":
                    self.assertNotIn("backing", tracks)
                else:
                    self.assertEqual(tracks["backing"]["wet"], "backing.wav")
                    self.assertEqual(tracks["backing"].get("dry"),
                                     "dry_backing.wav" if backing == "convert" else None)
                self.assertEqual(separate.call_count, 3 if backing == "convert" else 2)

    def test_full_vocals_bypass_additional_separation(self):
        with patch("cover.separate") as separate:
            tracks = prepare_vocal_tracks({"vocals": "full.wav"}, "/unused", "cpu", "full")
        separate.assert_not_called()
        self.assertEqual(tracks, {"lead": {"dry": "full.wav", "wet": "full.wav"}})

    def test_full_vocals_cannot_duplicate_backing(self):
        for backing in ("keep", "convert"):
            with self.subTest(backing=backing), self.assertRaises(ValueError):
                prepare_vocal_tracks({"vocals": "full.wav"}, "/unused", "cpu", "full", backing)


class VocalBalanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = np.arange(10 * SR) / SR
        self.ref = np.tile(0.2 * np.sin(2 * np.pi * 233 * t), (2, 1))

    def render(self, dry, **kwargs):
        return finish_vocals(dry, self.ref, self.ref, self.tmp.name, **kwargs)

    def difference_db(self, actual, expected):
        return 10 * np.log10(np.mean(actual ** 2) / np.mean(expected ** 2))

    def test_reverb_does_not_reduce_matched_level(self):
        for amount in (0, 0.25, 0.75):
            with self.subTest(reverb=amount):
                result = self.render(self.ref * 0.7, reverb=amount)
                self.assertEqual(result.shape, self.ref.shape)
                self.assertLess(abs(self.difference_db(result[:, SR:-SR], self.ref[:, SR:-SR])), 0.2)

    def test_quiet_phrase_is_matched_after_reverb(self):
        dry = self.ref.copy()
        dry[:, 5 * SR:] *= 0.4
        result = self.render(dry)
        for section in (slice(SR, 3 * SR), slice(7 * SR, 9 * SR)):
            self.assertLess(abs(self.difference_db(result[:, section], self.ref[:, section])), 0.2)

    def test_global_mode_preserves_level_and_manual_gain(self):
        result = self.render(self.ref, level_match="global", vocal_gain_db=3)
        self.assertAlmostEqual(self.difference_db(result, self.ref), 3, places=4)

    def test_silent_conversion_stays_silent(self):
        result = self.render(np.zeros_like(self.ref))
        self.assertTrue(np.isfinite(result).all())
        self.assertEqual(np.max(np.abs(result)), 0)

    def test_intermediates_preserve_headroom(self):
        dry = self.ref * 10
        result = self.render(dry, level_match="global")
        saved, _ = sf.read(self.tmp.name + "/vocals_dry.wav")
        np.testing.assert_allclose(saved.T, dry, atol=1e-7)
        wet, _ = sf.read(self.tmp.name + "/vocals_reverb.wav")
        np.testing.assert_allclose(wet.T, result, atol=1e-7)
        self.assertGreater(np.max(np.abs(wet)), 1)


if __name__ == "__main__":
    unittest.main()
