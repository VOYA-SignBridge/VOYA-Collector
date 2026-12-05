"""Run with: python -m unittest processed.train_utils.test_hd_gcn_lite -v.

PyTorch tests need no converter. The real conversion test is skipped until
litert-torch has been installed in a compatible environment. Mock tests below
check exporter orchestration only; they do NOT establish TFLite compatibility.
"""

import copy
import csv
import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import torch
import torch.nn.functional as F

from .dataset_loader import NPZSignDataset
from .export_tflite import export_tflite
from .models import get_model_class
from .models.hd_gcn import HandGCNModel
from .models.hd_gcn_lite import HandGCNLiteModel
from .models.hd_gcn_lite_palm import palm_normals


class HandGCNLiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old_threads = torch.get_num_threads()
        torch.set_num_threads(1)
        torch.manual_seed(7)
        cls.original = HandGCNModel(
            126, 4, gcn_channels=8, temporal_channels=16, dropout=0
        )
        cls.lite = HandGCNLiteModel.from_config(126, 4, cls.original.get_config())
        cls.lite.load_state_dict(cls.original.state_dict(), strict=True)

    @classmethod
    def tearDownClass(cls):
        torch.set_num_threads(cls.old_threads)

    def test_original_weights_and_buffers_match_at_inference(self):
        original, lite = copy.deepcopy(self.original).eval(), copy.deepcopy(self.lite).eval()
        generator = torch.Generator().manual_seed(11)
        inputs = torch.randn(2, 60, 126, generator=generator)
        cases = [inputs, torch.zeros_like(inputs)]
        for start, end in ((0, 63), (63, 126)):
            missing_hand = inputs.clone()
            missing_hand[..., start:end] = 0
            cases.append(missing_hand)
        with torch.no_grad():
            for case in cases:
                torch.testing.assert_close(lite(case), original(case), atol=1e-5, rtol=1e-4)

    def test_training_gradients_and_batchnorm_match_original(self):
        original, lite = copy.deepcopy(self.original).train(), copy.deepcopy(self.lite).train()
        inputs = torch.randn(2, 6, 126)
        targets = torch.tensor([0, 3])
        for model in (original, lite):
            F.cross_entropy(model(inputs), targets).backward()
        for name, parameter in original.named_parameters():
            torch.testing.assert_close(
                dict(lite.named_parameters())[name].grad, parameter.grad,
                atol=1e-5, rtol=1e-4,
            )
        for name, buffer in original.named_buffers():
            torch.testing.assert_close(dict(lite.named_buffers())[name], buffer)

    def test_registry_config_roundtrip(self):
        cls = get_model_class("hdgcn_lite")
        rebuilt = cls.from_config(126, 4, self.lite.get_config())
        rebuilt.load_state_dict(self.lite.state_dict(), strict=True)
        self.assertEqual(rebuilt.get_config(), self.lite.get_config())

    def test_graph_can_be_captured_with_torch_export(self):
        model = copy.deepcopy(self.lite).eval()
        sample = torch.randn(1, 60, 126)
        exported = torch.export.export(model, (sample,)).module()
        with torch.no_grad():
            torch.testing.assert_close(exported(sample), model(sample))

    def test_30frame_variant_reads_existing_60frame_npz(self):
        sequence = np.broadcast_to(np.arange(60, dtype=np.float32)[:, None], (60, 126))
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            root = Path(directory)
            np.savez(root / "sample.npz", sequence=sequence)
            csv_path = root / "split.csv"
            with csv_path.open("w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["sample_id", "class_uid", "file_path"])
                writer.writerow(["sample", "class", "sample.npz"])

            def augment(clip):
                self.assertEqual(clip.shape, (60, 126))
                return clip + 100

            kwargs = dict(root=root, class_uid_to_target_idx={"class": 0}, feature_version="v1", to_tensor=True)
            full, _, _ = NPZSignDataset(csv_path, **kwargs)[0]
            short, _, _ = NPZSignDataset(csv_path, output_seq_len=30, **kwargs)[0]
            augmented, _, _ = NPZSignDataset(csv_path, output_seq_len=30, augment_fn=augment, **kwargs)[0]
        self.assertEqual(full.shape, (60, 126))
        self.assertEqual(short.shape, (30, 126))
        self.assertEqual(short[:, 0].tolist(), list(range(0, 30, 2)) + list(range(31, 60, 2)))
        torch.testing.assert_close(augmented, short + 100)

        cls = get_model_class("hdgcn_lite_30frames")
        model = cls.from_config(126, 4, self.lite.get_config()).eval()
        model.load_state_dict(self.lite.state_dict(), strict=True)
        self.assertEqual(model.get_config()["seq_len"], 30)
        sample = short.unsqueeze(0)
        traced = torch.export.export(model, (sample,)).module()
        with torch.no_grad():
            torch.testing.assert_close(traced(sample), self.lite.eval()(sample))
        with self.assertRaisesRegex(ValueError, "30"):
            model(full.unsqueeze(0))

    def test_unsupported_node_layout_is_rejected(self):
        with self.assertRaises(ValueError):
            HandGCNLiteModel(126, 4, num_nodes=21)

    def test_palm_directions_handle_mirrors_and_invalid_hands(self):
        hands = torch.zeros(1, 3, 2, 21, 3)
        hands[0, 0, 0, 5] = torch.tensor([1., 0., 1.])
        hands[0, 0, 0, 17] = torch.tensor([0., 1., 0.])
        hands[0, 1, 0, 5, 0] = 1.  # Missing pinky MCP after dropout.
        hands[0, 2, 0, 5, 0] = 1.
        hands[0, 2, 0, 17] = torch.tensor([2., 0.0001, 0.])  # Nearly parallel.
        directions = palm_normals(hands.flatten(start_dim=2))
        expected = torch.zeros_like(directions)
        expected[0, 0, 0] = torch.tensor([-1., 0., 1.]) / (2 ** 0.5)
        torch.testing.assert_close(directions, expected)

        reflection = torch.tensor([-1., 1., 1.])
        mirrored = (hands * reflection).flip(dims=(2,))
        torch.testing.assert_close(
            palm_normals(mirrored.flatten(start_dim=2)), directions.flip(dims=(2,)) * reflection
        )
        rotated = hands[:, :1] * torch.tensor([1., -1., -1.])
        rotated_directions = palm_normals(rotated.flatten(start_dim=2))
        torch.testing.assert_close(rotated_directions, directions[:, :1] * torch.tensor([1., -1., -1.]))

    def test_palm_branch_starts_at_baseline_then_learns_and_exports(self):
        baseline = copy.deepcopy(self.lite).eval()
        cls = get_model_class("hdgcn_lite_palm")
        model = cls.from_config(126, 4, baseline.get_config()).eval()
        load_result = model.load_state_dict(baseline.state_dict(), strict=False)
        self.assertEqual(load_result.missing_keys, ["palm_projection.weight"])
        self.assertFalse(load_result.unexpected_keys)
        sample = torch.randn(1, 60, 126, generator=torch.Generator().manual_seed(21))
        with torch.no_grad():
            torch.testing.assert_close(model(sample), baseline(sample))

        optimizer = torch.optim.SGD([model.palm_projection.weight], lr=0.1)
        F.cross_entropy(model(sample), torch.tensor([1])).backward()
        optimizer.step()
        self.assertTrue(torch.any(model.palm_projection.weight != 0))
        traced = torch.export.export(model, (sample,)).module()
        with torch.no_grad():
            self.assertFalse(torch.allclose(model(sample), baseline(sample)))
            torch.testing.assert_close(traced(sample), model(sample))

    def test_export_uses_memory_model_and_preserves_caller(self):
        model = copy.deepcopy(self.lite).train()
        model.attention.eval()  # Include mixed submodule modes in preservation check.
        before = {key: value.clone() for key, value in model.state_dict().items()}
        modes = {key: module.training for key, module in model.named_modules()}
        calls = []

        def convert(candidate, inputs):
            self.assertIsNot(candidate, model)
            self.assertFalse(any(module.training for module in candidate.modules()))
            self.assertEqual(tuple(inputs[0].shape), (1, 60, 126))
            calls.append(candidate)

            class FakeEdge:
                def __call__(self, value):
                    return candidate(value).detach().numpy()

                def export(self, path):
                    Path(path).write_bytes(b"\x00\x00\x00\x00TFL3test-only")

            return FakeEdge()

        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            path = Path(directory) / "hand.tflite"
            with patch(
                "processed.train_utils.export_tflite.require_litert_torch",
                return_value=SimpleNamespace(convert=convert, __version__="test-double"),
            ), patch("torch.save", side_effect=AssertionError("No .pt serialization")), patch(
                "torch.load", side_effect=AssertionError("No checkpoint reload")
            ):
                self.assertEqual(export_tflite(model, path, metadata={"idx_to_label": {0: "A"}}), path)
            manifest = json.loads(path.with_suffix(".metadata.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["training_contract"]["idx_to_label"], {"0": "A"})
            self.assertEqual(manifest["output"]["semantics"], "logits")
            self.assertEqual(manifest["verification"]["cases"], 5)
            self.assertFalse(list(Path(directory).glob("*.pt")))
        self.assertEqual(len(calls), 1)
        for key, value in model.state_dict().items():
            torch.testing.assert_close(value, before[key], rtol=0, atol=0)
        self.assertEqual(modes, {key: module.training for key, module in model.named_modules()})

    def test_parity_failure_does_not_replace_existing_artifact(self):
        class BadEdge:
            def __call__(self, value):
                return np.full((1, 4), np.nan)

            def export(self, path):
                raise AssertionError("Must not serialize before parity passes")

        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            path = Path(directory) / "hand.tflite"
            path.write_bytes(b"previous-artifact")
            with patch(
                "processed.train_utils.export_tflite.require_litert_torch",
                return_value=SimpleNamespace(convert=lambda *args: BadEdge()),
            ), self.assertRaisesRegex(RuntimeError, "Non-finite"):
                export_tflite(self.lite, path)
            self.assertEqual(path.read_bytes(), b"previous-artifact")
            self.assertFalse(path.with_suffix(".metadata.json").exists())

    def test_bare_state_dict_is_rejected(self):
        with self.assertRaises(TypeError):
            export_tflite(self.lite.state_dict(), "unused.tflite")

    @unittest.skipUnless(importlib.util.find_spec("litert_torch"), "LiteRT Torch environment not set up")
    def test_real_tflite_conversion_and_reload(self):
        import litert_torch

        for name, frames in (("hdgcn_lite", 60), ("hdgcn_lite_30frames", 30), ("hdgcn_lite_palm", 60)):
            with self.subTest(model_type=name), tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
                model = get_model_class(name).from_config(126, 4, self.lite.get_config()).eval()
                if name == "hdgcn_lite_palm":
                    with torch.no_grad():
                        model.palm_projection.weight.fill_(0.1)
                sample = torch.randn(1, frames, 126)
                path = export_tflite(model, Path(directory) / "hand.tflite")
                meta = json.loads(path.with_suffix(".metadata.json").read_text(encoding="utf-8"))
                self.assertEqual(meta["input"]["shape"], [1, frames, 126])
                restored = litert_torch.load(str(path))
                with torch.no_grad():
                    np.testing.assert_allclose(
                        restored(sample), model(sample).numpy(), atol=1e-5, rtol=1e-4
                    )


if __name__ == "__main__":
    unittest.main()
