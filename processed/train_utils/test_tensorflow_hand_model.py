"""Run in the TensorFlow environment: python -m unittest processed.train_utils.test_tensorflow_hand_model."""

from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import tensorflow as tf

from .models.tensorflow_hand_model import HandGeometry, MobileConfig, build_model
from .train_tcn import _load_tensorflow_clips, build_tensorflow_dataset, export_tensorflow_model, verify_tensorflow_export


class TensorFlowHandModelTests(unittest.TestCase):
    def test_loader_falls_back_to_local_npz_for_drive_view_key(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            path = root / "vn" / "hoa-de" / "class_cat-ky" / "sample.npz"
            path.parent.mkdir(parents=True)
            clip = np.ones((60, 126), dtype=np.float32)
            np.savez(path, sequence=clip)
            row = {"sample_uid": "sample", "class_uid": "cut", "language": "vn",
                   "dialect": "hoa-de", "folder_name": "class_cat-ky", "file": "sample.npz",
                   "storage_key": "features/vn/hoa-de/class_cat-ky/view"}
            x, y = _load_tensorflow_clips([row], root, {"cut": 0})
            np.testing.assert_array_equal(x[0], clip)
            np.testing.assert_array_equal(y, [0])

    def test_palm_sign_and_missing_hand(self):
        clip = np.zeros((1, 60, 2, 21, 3), np.float32)
        clip[:, :, 0, 5] = (1, 0, 1)
        clip[:, :, 0, 17] = (0, 1, 0)
        geometry = HandGeometry(palm=True)
        original = geometry(clip.reshape(1, 60, 126)).numpy()
        np.testing.assert_allclose(original[0, 0, 126:129], np.array([-1, 0, 1]) / np.sqrt(2), atol=1e-6)
        np.testing.assert_array_equal(original[..., 129:132], 0)
        mirrored = geometry((clip[:, :, ::-1] * [-1, 1, 1]).reshape(1, 60, 126)).numpy()
        np.testing.assert_allclose(mirrored[0, 0, 129:132], np.array([1, 0, 1]) / np.sqrt(2), atol=1e-6)

    def test_planar_finger_shape_uses_xy_and_keeps_absent_hand_zero(self):
        clip = np.zeros((1, 60, 2, 21, 3), np.float32)
        clip[..., 0, 4, :] = (0.5, 0.25, 4.0)
        clip[..., 0, 8, :] = (0.25, 0.75, -4.0)
        geometry = HandGeometry(finger_shape="xy")
        result = geometry(clip.reshape(1, 60, 126)).numpy()
        np.testing.assert_allclose(result[..., 126], 0.25**2 + 0.5**2, atol=1e-6)
        np.testing.assert_array_equal(result[..., 136:146], 0)

    def test_all_features_train_and_convert_with_builtin_tflite(self):
        tf.keras.utils.set_random_seed(11)
        x = np.random.default_rng(3).normal(size=(4, 60, 126)).astype(np.float32)
        x[..., 63:] = 0
        y = np.array([0, 1, 2, 0], dtype=np.int32)
        model = build_model(3, MobileConfig(width=8, palm=True, bones=True, attention=True))
        model.compile(optimizer="adam", loss=tf.keras.losses.SparseCategoricalCrossentropy(from_logits=True),
                      jit_compile=False)
        batch, targets = next(iter(build_tensorflow_dataset((x, y), 4, seed=3, augment=True)))
        np.testing.assert_array_equal(batch[..., 63:], 0)
        self.assertTrue(np.isfinite(model.train_on_batch(batch, targets)))
        labels = {i: {"label_original": str(i)} for i in range(3)}
        with tempfile.TemporaryDirectory(prefix="voya-tf-test-") as directory:
            out = Path(directory)
            model.save(out / "model.keras")
            reloaded = tf.keras.models.load_model(out / "model.keras", compile=False)
            np.testing.assert_allclose(model(x).numpy(), reloaded(x).numpy(), atol=1e-6)
            with patch.dict(sys.modules, {"ai_edge_litert": None, "ai_edge_litert.interpreter": None}):
                _, exports = export_tensorflow_model(reloaded, out, (x, y), labels)
            self.assertLess(exports["float16"]["bytes"], exports["float32"]["bytes"])
            for kind, export in exports.items():
                checked = verify_tensorflow_export(
                    (out / export["artifact"]).read_bytes(), kind, (x, y), labels, reloaded(x).numpy(),
                )
                self.assertEqual(checked["prediction_agreement_vs_keras"], 1)
