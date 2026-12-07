import os
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import soundfile as sf

from cover import SR, load_dotenv, finish_vocals, plan_octaves, prepare_vocal_tracks, shift_partition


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


class OctavePlanTests(unittest.TestCase):
    @staticmethod
    def phrases(meds):
        return [(i * 100, i * 100 + 80, m, False) for i, m in enumerate(meds)]

    def test_verses_and_choruses_an_octave_apart_get_separate_shifts(self):
        # "What Makes You Beautiful": verses ~170-190 Hz, choruses ~330 Hz, user sings ~146 Hz.
        meds = [167, 172, 165, 334, 330, 340, 188, 185, 330, 335]
        self.assertEqual(plan_octaves(self.phrases(meds), 146, -12, 50),
                         [0, 0, 0, -12, -12, -12, 0, 0, -12, -12])

    def test_single_borderline_phrase_does_not_flip(self):
        meds = [330, 335, 250, 330, 340]   # one lower line inside a chorus
        self.assertEqual(plan_octaves(self.phrases(meds), 146, -12, 50), [-12] * 5)

    def test_short_blip_with_wild_pitch_does_not_switch(self):
        ph = [(0, 80, 385, True), (100, 105, 900, True), (120, 200, 380, True)]   # 0.1 s blip
        self.assertEqual(plan_octaves(ph, 166, -12, 50), [-12, -12, -12])

    def test_whole_song_in_range_is_unshifted(self):
        self.assertEqual(plan_octaves(self.phrases([150, 160, 140]), 146, 0, 50), [0, 0, 0])

    def test_partition_sums_to_one_and_switches_in_the_gap(self):
        fps, n_frames = 50, 300
        ph = [(0, 100, 170, False), (150, 300, 330, False)]
        masks = shift_partition(ph, [0, -12], n_frames, fps, n_frames * SR // fps, default=0)
        total = masks[0] + masks[-12]
        np.testing.assert_allclose(total, 1, atol=1e-9)
        self.assertEqual(masks[0][int(1.5 * SR)], 1)      # inside phrase 1
        self.assertEqual(masks[-12][int(3.5 * SR)], 1)    # inside phrase 2
        self.assertAlmostEqual(masks[0][int(2.5 * SR)], 0.5, places=2)   # gap midpoint

    def test_no_phrases_uses_default_shift(self):
        masks = shift_partition([], [], 10, 50, 1000, default=-12)
        self.assertEqual(list(masks), [-12])


class EngineSwitchTests(unittest.TestCase):
    def test_dotenv_sets_engine_without_overriding_real_environment(self):
        with tempfile.NamedTemporaryFile("w", suffix=".env", delete=False) as f:
            f.write("# comment\nVC_ENGINE='samoye'\n")
        with patch.dict("os.environ", {}, clear=True):
            load_dotenv(f.name)
            self.assertEqual(os.environ["VC_ENGINE"], "samoye")
        with patch.dict("os.environ", {"VC_ENGINE": "seedvc"}, clear=True):
            load_dotenv(f.name)
            self.assertEqual(os.environ["VC_ENGINE"], "seedvc")

    def test_missing_dotenv_is_ignored(self):
        with patch.dict("os.environ", {}, clear=True):
            load_dotenv("/nonexistent/.env")
            self.assertNotIn("VC_ENGINE", os.environ)


if __name__ == "__main__":
    unittest.main()
